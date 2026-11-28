"""Bounded F3 matching on source-ordered sessions of retained events."""

from collections import Counter
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from .f3_v2_tokens import Token


Session = tuple[Token, ...]
Sessions = tuple[Session, ...]
# A single optional item may be required at one base position.
Pattern = tuple[tuple[str, ...], int, str]
Successors = list[tuple[int, ...]]

MIN_LENGTH = 2
MAX_LENGTH = 4
MIN_ACCOUNTS = 10
SUPPORT_PERCENT = 5
VOCABULARY_LIMIT = 100
CATEGORY_LIMITS = {"round_only": 60, "mixed_event": 30, "financial_only": 10}
_LENGTHS = range(MIN_LENGTH, MAX_LENGTH + 1)
_NS_PER_SECOND = 1_000_000_000


@dataclass(frozen=True, slots=True)
class Discovery:
    """Observed candidate support sets for one discovery job."""

    account_keys: tuple[str, ...]
    eligible_mask: int
    masks: dict[Pattern, int]
    diagnostics: dict[str, int]


@dataclass(frozen=True, slots=True)
class Score:
    presence: int | None
    count: int | None
    frequency: float | None
    session_support: float | None
    structural_starts: int
    evaluable_starts: int
    unresolved_starts: int
    eligible_sessions: int
    evaluable_sessions: int
    matched_sessions: int


def pattern_category(pattern: Pattern) -> str:
    bases, _, _ = pattern
    rounds = sum(base.startswith("ROUND_") for base in bases)
    if rounds == len(bases):
        return "round_only"
    return "mixed_event" if rounds else "financial_only"


def support_floor(eligible_accounts: int) -> int:
    """The larger of ten accounts and the ceiling of five percent."""
    return max(MIN_ACCOUNTS, (SUPPORT_PERCENT * eligible_accounts + 99) // 100)


def _gap_ns(max_skips: int, max_seconds: int | None) -> int | None:
    if type(max_skips) is not int or not 0 <= max_skips <= 2:
        raise ValueError("F3 supports zero to two skipped retained events")
    if max_seconds is not None and (type(max_seconds) is not int or max_seconds < 0):
        raise ValueError("Elapsed gap must be a nonnegative whole number of seconds")
    return max_seconds * _NS_PER_SECOND if max_seconds is not None else None


def _diagnostics() -> dict[str, int]:
    return {
        "position_paths_examined": 0,
        "admitted_edges": 0,
        "time_pruned_edges": 0,
        "intervening_source_rows_sum": 0,
        "intervening_source_rows_max": 0,
        "elapsed_gap_ns_sum": 0,
        "elapsed_gap_ns_max": 0,
        **{f"structural_starts_{length}": 0 for length in _LENGTHS},
    }


def _successors(
    session: Session, max_skips: int, gap_ns: int | None, diagnostics: dict[str, int],
) -> tuple[Successors, list[int]]:
    """Build legal hops and the longest structurally possible path at each start."""
    successors: Successors = [()] * len(session)
    longest = [1] * len(session)
    edges = time_pruned = total_rows = max_rows = total_ns = max_ns = 0
    for left in range(len(session) - 2, -1, -1):
        left_token = session[left]
        reachable = []
        for right in range(left + 1, min(len(session), left + max_skips + 2)):
            next_token = session[right]
            skipped_rows = next_token.source_position - left_token.source_position - 1
            elapsed_ns = next_token.timestamp_ns - left_token.timestamp_ns
            if skipped_rows < 0 or elapsed_ns < 0:
                raise ValueError("Retained tokens must preserve source and timestamp order")
            if gap_ns is not None and elapsed_ns > gap_ns:
                time_pruned += 1
                continue
            reachable.append(right)
            edges += 1
            total_rows += skipped_rows
            max_rows = max(max_rows, skipped_rows)
            total_ns += elapsed_ns
            max_ns = max(max_ns, elapsed_ns)
        if reachable:
            successors[left] = tuple(reachable)
            longest[left] = min(MAX_LENGTH, 1 + max(longest[right] for right in reachable))
    diagnostics["admitted_edges"] += edges
    diagnostics["time_pruned_edges"] += time_pruned
    diagnostics["intervening_source_rows_sum"] += total_rows
    diagnostics["intervening_source_rows_max"] = max(diagnostics["intervening_source_rows_max"], max_rows)
    diagnostics["elapsed_gap_ns_sum"] += total_ns
    diagnostics["elapsed_gap_ns_max"] = max(diagnostics["elapsed_gap_ns_max"], max_ns)
    return successors, longest


def _paths(successors: Successors) -> Iterator[tuple[int, ...]]:
    """Enumerate every legal length-two to length-four path within one session."""
    for first, seconds in enumerate(successors):
        for second in seconds:
            yield first, second
            for third in successors[second]:
                yield first, second, third
                for fourth in successors[third]:
                    yield first, second, third, fourth


def _start_counts(longest: list[int], diagnostics: dict[str, int]) -> dict[int, int]:
    lengths = Counter(longest)
    counts = {length: sum(lengths[n] for n in range(length, MAX_LENGTH + 1)) for length in _LENGTHS}
    for length, count in counts.items():
        diagnostics[f"structural_starts_{length}"] += count
    return counts


def _account_candidates(
    sessions: Sessions, max_skips: int, max_gap_ns: int | None, extended: bool, diagnostics: dict[str, int],
) -> Iterator[Pattern]:
    items = sorted({item for session in sessions for token in session for item in token.items}) if extended else []
    item_bits = {item: 1 << index for index, item in enumerate(items)}
    width = len(items)
    # Each base tuple keeps a bitset of available optional items at each
    # offset. Unioning embeddings here preserves one support vote per account.
    flags: dict[tuple[str, ...], int] = {}
    examined = 0
    for session in sessions:
        successors, longest = _successors(session, max_skips, max_gap_ns, diagnostics)
        _start_counts(longest, diagnostics)
        bases = [token.base for token in session]
        if items:
            modifiers = [sum(item_bits[item] for item in token.items) for token in session]
            for path in _paths(successors):
                base = tuple(bases[position] for position in path)
                mask = 0
                for offset, position in enumerate(path):
                    mask |= modifiers[position] << (width * offset)
                flags[base] = flags.get(base, 0) | mask
                examined += 1
        else:
            for path in _paths(successors):
                flags[tuple(bases[position] for position in path)] = 0
                examined += 1
    diagnostics["position_paths_examined"] += examined
    for base, mask in flags.items():
        yield base, -1, ""
        while mask:
            bit = mask & -mask
            offset, index = divmod(bit.bit_length() - 1, width)
            yield base, offset, items[index]
            mask ^= bit


def discover_v2(
    accounts: Mapping[str, Sessions], *, max_skips: int, max_seconds: int | None, extended: bool,
) -> Discovery:
    """Collect account support before applying the floor, cap, or portfolio."""
    gap_ns = _gap_ns(max_skips, max_seconds)
    masks: dict[Pattern, int] = {}
    account_keys = tuple(sorted(accounts))
    eligible_mask = 0
    diagnostics = _diagnostics()
    for index, key in enumerate(account_keys):
        account_bit = 1 << index
        for pattern in _account_candidates(accounts[key], max_skips, gap_ns, extended, diagnostics):
            eligible_mask |= account_bit
            masks[pattern] = masks.get(pattern, 0) | account_bit
    return Discovery(account_keys, eligible_mask, masks, diagnostics)


def select_v2(
    discovery: Discovery, *, subset: Collection[str] | None = None, portfolio: bool = False,
) -> tuple[Pattern, ...]:
    """Rank a job's frozen support sets, optionally on a discovery subsample."""
    active = discovery.eligible_mask
    if subset is not None:
        indices = {key: 1 << index for index, key in enumerate(discovery.account_keys)}
        if any(key not in indices for key in subset):
            raise ValueError("Selection subset must be part of the discovery accounts")
        active &= sum(indices[key] for key in set(subset))

    floor = support_floor(active.bit_count())
    ranked = sorted(
        (-support, pattern)
        for pattern, mask in discovery.masks.items()
        if (support := (mask & active).bit_count()) >= floor
    )
    ordered = tuple(pattern for _, pattern in ranked)
    if not portfolio:
        return ordered[:VOCABULARY_LIMIT]

    remaining = CATEGORY_LIMITS.copy()
    chosen = set()
    for pattern in ordered:
        category = pattern_category(pattern)
        if remaining[category]:
            chosen.add(pattern)
            remaining[category] -= 1
    for pattern in ordered:
        if len(chosen) >= VOCABULARY_LIMIT:
            break
        chosen.add(pattern)
    return tuple(pattern for pattern in ordered if pattern in chosen)


@dataclass(slots=True)
class _Node:
    children: dict[str, "_Node"] = field(default_factory=dict)
    base_pattern: int = 0
    item_patterns: list[tuple[int, int, str, str]] = field(default_factory=list)


def _vocabulary_tree(patterns: Sequence[Pattern], extended: bool) -> _Node:
    root = _Node()
    if len(set(patterns)) != len(patterns):
        raise ValueError("F3 score expects distinct frozen patterns")
    for index, (bases, offset, item) in enumerate(patterns):
        if len(bases) not in _LENGTHS:
            raise ValueError("F3 patterns must contain two to four base items")
        node = root
        for base in bases:
            child = node.children.get(base)
            if child is None:
                child = node.children[base] = _Node()
            node = child
        bit = 1 << index
        if offset == -1 and not item:
            node.base_pattern = bit
        elif extended and 0 <= offset < len(bases) and item:
            family = item.partition("_")[0]
            if family not in ("STAKE", "WIN", "PACE"):
                raise ValueError("Unknown F3 optional-item family")
            node.item_patterns.append((bit, offset, item, family))
        else:
            raise ValueError("Invalid optional requirement for the F3 scoring mode")
    return root


def _walk_matches(
    session: Session, successors: Successors, path: list[int], node: _Node,
) -> tuple[int, int, int]:
    """Find confirmed and unresolved pattern bits for paths from one start."""
    confirmed, unresolved = node.base_pattern, 0
    examined = int(len(path) >= MIN_LENGTH)
    for bit, offset, item, family in node.item_patterns:
        token = session[path[offset]]
        if item in token.items:
            confirmed |= bit
        elif family in token.unknown:
            unresolved |= bit
    if node.children:
        for next_position in successors[path[-1]]:
            child = node.children.get(session[next_position].base)
            if child is not None:
                path.append(next_position)
                hits, unknown, visited = _walk_matches(session, successors, path, child)
                path.pop()
                confirmed |= hits
                unresolved |= unknown
                examined += visited
    return confirmed, unresolved, examined


def _increment_bits(counts: list[int], mask: int) -> None:
    while mask:
        bit = mask & -mask
        counts[bit.bit_length() - 1] += 1
        mask ^= bit


def score_v2(
    sessions: Sessions, patterns: Sequence[Pattern], *, max_skips: int, max_seconds: int | None, extended: bool,
) -> tuple[tuple[Score, ...], dict[str, int]]:
    """Score a fixed vocabulary using confirmed or unresolved distinct starts."""
    max_gap_ns = _gap_ns(max_skips, max_seconds)
    root = _vocabulary_tree(patterns, extended)
    diagnostics = _diagnostics()
    structural_sessions: Counter[int] = Counter()
    matched, unresolved = [0] * len(patterns), [0] * len(patterns)
    matched_sessions, unresolved_sessions = [0] * len(patterns), [0] * len(patterns)
    visited_paths = 0
    for session in sessions:
        successors, longest = _successors(session, max_skips, max_gap_ns, diagnostics)
        starts = _start_counts(longest, diagnostics)
        structural_sessions.update(length for length, count in starts.items() if count)
        session_hits, session_unknown = 0, 0
        for position, token in enumerate(session):
            child = root.children.get(token.base)
            if child is None or longest[position] < MIN_LENGTH:
                continue
            hits, unknown, visited = _walk_matches(session, successors, [position], child)
            unknown &= ~hits
            _increment_bits(matched, hits)
            _increment_bits(unresolved, unknown)
            session_hits |= hits
            session_unknown |= unknown
            visited_paths += visited
        _increment_bits(matched_sessions, session_hits)
        _increment_bits(unresolved_sessions, session_unknown & ~session_hits)
    diagnostics["position_paths_examined"] = visited_paths

    scores = []
    for index, (bases, _, _) in enumerate(patterns):
        length = len(bases)
        structural = diagnostics[f"structural_starts_{length}"]
        evaluable = structural - unresolved[index]
        eligible_sessions = structural_sessions[length]
        evaluable_sessions = eligible_sessions - unresolved_sessions[index]
        count = matched[index]
        scores.append(Score(
            presence=1 if count else (0 if structural and not unresolved[index] else None),
            count=count if evaluable else None,
            frequency=count / evaluable if evaluable else None,
            session_support=matched_sessions[index] / evaluable_sessions if evaluable_sessions else None,
            structural_starts=structural,
            evaluable_starts=evaluable,
            unresolved_starts=unresolved[index],
            eligible_sessions=eligible_sessions,
            evaluable_sessions=evaluable_sessions,
            matched_sessions=matched_sessions[index],
        ))
    return tuple(scores), diagnostics
