"""Discovery isolation and frozen pattern scoring for common activity sessions."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from hashlib import sha256

from .common_split import _quotas
from .f3_v2_mining import (
    MAX_LENGTH,
    MIN_LENGTH,
    Pattern,
    Score,
    Sessions,
    _diagnostics,
    _gap_ns,
    _increment_bits,
    _Node,
    _start_counts,
    _successors,
    _walk_matches,
)


SPLIT_VERSION = "f3-session-discovery-application-v1"
_ITEM_FAMILIES = {
    "STAKE_INCREASE": "STAKE",
    "STAKE_DECREASE": "STAKE",
    "STAKE_STABLE": "STAKE",
    "WIN_SIGNIFICANT": "WIN",
    "PACE_FASTER": "PACE",
    "PACE_SLOWER": "PACE",
    "PACE_STEADY": "PACE",
    "PACE_TIE": "PACE_TIE",
    "GAME_SWITCH": "GAME",
}


def split_accounts(accounts) -> dict[str, str]:
    """Assign a fifth of the Training pilot to application within package and size strata."""
    strata: dict[str, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
    keys = set()
    for account in accounts:
        if account.key in keys:
            raise ValueError("Duplicate account in the F3 Training roster")
        keys.add(account.key)
        package, band = account.stratum
        strata[package][band].append(account.key)
    if not keys:
        raise ValueError("F3 requires a nonempty Training roster")

    application_target = (len(keys) + 2) // 5
    package_sizes = {package: sum(map(len, bands.values())) for package, bands in strata.items()}
    package_quotas = _quotas(package_sizes, application_target)
    application = set()
    for package, bands in sorted(strata.items()):
        band_quotas = _quotas({band: len(members) for band, members in bands.items()},
                              package_quotas[package])
        for band, members in sorted(bands.items()):
            ranked = sorted(members, key=lambda key: (
                sha256(f"{SPLIT_VERSION}:{key}".encode("utf-8")).digest(), key,
            ))
            application.update(ranked[:band_quotas[band]])
    return {key: "application" if key in application else "discovery" for key in sorted(keys)}


def discovery_accounts(accounts, assignments: Mapping[str, str]) -> frozenset[str]:
    """Reject any assignment that differs from the deterministic Training partition."""
    if assignments != split_accounts(accounts):
        raise ValueError("F3 internal split differs from the frozen Training roster assignments")
    return frozenset(key for key, partition in assignments.items() if partition == "discovery")


def _vocabulary_tree(patterns: Sequence[Pattern], extended: bool) -> _Node:
    """Compile the v2 grammar with the session-specific uncertainty domains."""
    root = _Node()
    if len(set(patterns)) != len(patterns):
        raise ValueError("F3 score expects distinct frozen patterns")
    for index, (bases, offset, item) in enumerate(patterns):
        if not MIN_LENGTH <= len(bases) <= MAX_LENGTH:
            raise ValueError("F3 patterns must contain two to four base items")
        node = root
        for base in bases:
            child = node.children.get(base)
            if child is None:
                child = node.children[base] = _Node()
            node = child
        bit = 1 << index
        if offset == -1 and item == "":
            node.base_pattern = bit
        elif extended and 0 <= offset < len(bases) and item in _ITEM_FAMILIES:
            node.item_patterns.append((bit, offset, item, _ITEM_FAMILIES[item]))
        else:
            raise ValueError("Invalid optional requirement for the F3 scoring mode")
    return root


def score_session(
    segments: Sessions, patterns: Sequence[Pattern], *, max_skips: int, max_seconds: int | None,
    extended: bool,
) -> tuple[tuple[Score, ...], dict[str, int]]:
    """Score frozen motifs within the conservative segments of one accepted session.

    The v2 hop graph and trie matcher identify possible paths, including unknown
    items. An alternative confirmed path takes priority at the same start.
    """
    gap_ns = _gap_ns(max_skips, max_seconds)
    root = _vocabulary_tree(patterns, extended)
    diagnostics = _diagnostics()
    structural_segments: Counter[int] = Counter()
    matched = [0] * len(patterns)
    unresolved = [0] * len(patterns)
    matched_segments = [0] * len(patterns)
    unresolved_segments = [0] * len(patterns)

    for fragment in segments:
        successors, longest = _successors(fragment, max_skips, gap_ns, diagnostics)
        starts = _start_counts(longest, diagnostics)
        structural_segments.update(length for length, count in starts.items() if count)
        fragment_hits = fragment_unknown = 0
        for position, token in enumerate(fragment):
            child = root.children.get(token.base)
            if child is None or longest[position] < MIN_LENGTH:
                continue
            hits, unknown, paths = _walk_matches(fragment, successors, [position], child)
            unknown &= ~hits
            _increment_bits(matched, hits)
            _increment_bits(unresolved, unknown)
            fragment_hits |= hits
            fragment_unknown |= unknown
            diagnostics["position_paths_examined"] += paths
        _increment_bits(matched_segments, fragment_hits)
        _increment_bits(unresolved_segments, fragment_unknown & ~fragment_hits)

    results = []
    for index, (bases, _, _) in enumerate(patterns):
        length = len(bases)
        structural = diagnostics[f"structural_starts_{length}"]
        count = matched[index]
        unknown = unresolved[index]
        evaluable = structural - unknown
        eligible_segments = structural_segments[length]
        evaluable_segments = eligible_segments - unresolved_segments[index]
        results.append(Score(
            presence=1 if count else (0 if structural and not unknown else None),
            count=count if evaluable else None,
            frequency=count / evaluable if evaluable else None,
            session_support=matched_segments[index] / evaluable_segments if evaluable_segments else None,
            structural_starts=structural,
            evaluable_starts=evaluable,
            unresolved_starts=unknown,
            eligible_sessions=eligible_segments,
            evaluable_sessions=evaluable_segments,
            matched_sessions=matched_segments[index],
        ))
    return tuple(results), diagnostics
