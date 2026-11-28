"""Account-local F3 token evidence, exact Training discovery and frozen scoring."""

from collections import Counter
from dataclasses import dataclass
from gzip import GzipFile, open as gzip_open
from hashlib import file_digest, sha256
import json
from pathlib import Path
import resource
from time import monotonic, process_time

from .scope import TrainingFitScope
from ..features import f3_session_matrices as matrices
from ..features.f3_session_mining import score_session
from ..features.f3_session_tokens import SessionTokens, tokenize_account
from ..features.f3_v2_mining import Discovery, discover_v2, select_v2, support_floor
from ..features.f3_v2_pilot import _pattern_fields, _stability, _stability_subsets
from ..features.f3_v2_tokens import Token
from ..features.f4_session_fit import _checkpoint


@dataclass(frozen=True, slots=True)
class Policy:
    tokens: str
    matching: str
    portfolio: bool

    @property
    def options(self):
        bounded = self.matching == "bounded-gap"
        return {"extended": self.tokens != "base", "max_skips": 2 if bounded else 0,
                "max_seconds": 1800 if bounded else None}


POLICIES = {
    "F3-A1": Policy("base", "contiguous", False),
    "F3-A2": Policy("base", "contiguous", True),
    "F3-A4": Policy("base", "bounded-gap", True),
    "F3-B2": Policy("primary", "contiguous", True),
    "F3-B4": Policy("primary", "bounded-gap", True),
    "F3-B2-S": Policy("sensitivity", "contiguous", True),
    "F3-B4-S": Policy("sensitivity", "bounded-gap", True),
}

PILOT_FREEZE_SHA256 = "2653a04021c9f48666026a8e6a118827d9afcbd6910e4ba24af5d1b086696eb7"


def _json(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def _patterns(vocabulary):
    return tuple((tuple(row["tokens"]), -1 if row["modifier_position"] is None else row["modifier_position"],
                  row["modifier"] or "") for row in vocabulary)


@dataclass(frozen=True, slots=True)
class FrozenVocabulary:
    """Pinned ordered vocabulary and scoring policy with an explicit evidence lifetime."""

    variant: str
    _ordered: bytes
    source_sha256: str
    lifetime: str

    @property
    def vocabulary(self):
        return json.loads(self._ordered)

    @property
    def sha256(self):
        return sha256(self._ordered).hexdigest()

    @property
    def policy(self):
        return POLICIES[self.variant]

    @classmethod
    def bind(cls, variant, vocabulary, source_sha256, lifetime):
        policy = POLICIES[variant]
        if lifetime not in {"pilot", "temporary_profile", "training"}:
            raise ValueError("Unknown F3 freeze lifetime")
        if (not isinstance(source_sha256, str) or len(source_sha256) != 64
                or any(character not in "0123456789abcdef" for character in source_sha256)):
            raise ValueError("F3 vocabulary requires an authenticated source digest")
        matrices.table_specs(vocabulary)
        score_session((), _patterns(vocabulary), **policy.options)
        return cls(variant, _json(vocabulary), source_sha256, lifetime)


def read_pilot_freeze(path, expected_sha256=PILOT_FREEZE_SHA256):
    """Open the pinned pilot vocabularies for compatibility scoring."""
    raw = Path(path).read_bytes()
    if expected_sha256 != PILOT_FREEZE_SHA256 or sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("F3 pilot vocabulary freeze digest differs")
    vocabularies = json.loads(raw)["vocabularies"]
    return {variant: FrozenVocabulary.bind(variant, vocabularies[variant], expected_sha256, "pilot")
            for variant in POLICIES}


def read_freeze(path, expected_sha256, variant, *, fit_scope):
    """Open a scoped discovery checkpoint for read-only application."""
    if not isinstance(fit_scope, TrainingFitScope):
        raise PermissionError("F3 application requires the vocabulary's TrainingFitScope binding")
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("F3 vocabulary checkpoint digest differs")
    payload = json.loads(raw)["payload"]
    lifetime = "temporary_profile" if fit_scope.temporary else "training"
    source = payload["source"]
    policy = POLICIES[variant]
    if (source["fit_scope_sha256"] != fit_scope.sha256 or source["lifetime"] != lifetime
            or source["job"] != [policy.tokens, policy.matching] or source["matching"] != policy.options):
        raise ValueError("F3 vocabulary binding differs from its fit scope or scoring policy")
    return FrozenVocabulary.bind(variant, payload["vocabularies"][variant], expected_sha256, lifetime)


def prepare_account(view, tables, fx):
    return tokenize_account(view, tables["sessions"], tables["gaming_blocks"], fx.rates.get(view.currency))


def _wire_token(token):
    return token.base, token.timestamp_ns, token.source_position, token.items, token.unknown


def _sensitivity_edits(observation):
    for i, (primary, sensitivity) in enumerate(zip(observation.primary, observation.sensitivity, strict=True)):
        for j, (left, right) in enumerate(zip(primary, sensitivity, strict=True)):
            if _wire_token(left)[:3] != _wire_token(right)[:3]:
                raise ValueError("F3 sensitivity tokens changed retained positions or base tokens")
            if left != right:
                yield [i, j, right.items, right.unknown]


def write_tokens(path, tokens):
    """Record exact source ordering and only the primary-to-sensitivity token edits."""
    with Path(path).open("xb") as raw, GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as stream:
        for session, observation in tokens.items():
            primary = [[_wire_token(token) for token in fragment] for fragment in observation.primary]
            edits = list(_sensitivity_edits(observation))
            stream.write(_json((session, primary, edits, observation.diagnostics)) + b"\n")


def read_tokens(path):
    tokens = {}
    with gzip_open(path, "rb") as stream:
        for line in stream:
            session, segments, edits, diagnostics = json.loads(line)
            if session in tokens:
                raise ValueError("Duplicate F3 session in account token checkpoint")
            primary = tuple(tuple(Token(base, ns, pos, tuple(items), tuple(unknown))
                                  for base, ns, pos, items, unknown in fragment) for fragment in segments)
            sensitivity = [list(fragment) for fragment in primary]
            edited = set()
            for i, j, items, unknown in edits:
                if (i, j) in edited or i < 0 or j < 0:
                    raise ValueError("Invalid F3 sensitivity edit")
                edited.add((i, j))
                original = primary[i][j]
                sensitivity[i][j] = Token(original.base, original.timestamp_ns, original.source_position,
                                          tuple(items), tuple(unknown))
            tokens[session] = SessionTokens(primary, tuple(map(tuple, sensitivity)), diagnostics)
    return tokens


def _fragments(tokens, policy):
    return tokens.sensitivity if policy.tokens == "sensitivity" else tokens.primary


def _add_diagnostics(total, updates):
    for field, value in updates.items():
        total[field] = max(total[field], value) if field.endswith("_max") else total[field] + value


def score(common, tokens, frozen):
    """Apply a frozen vocabulary to the complete ordered common session and link keys."""
    vocabulary = frozen.vocabulary
    patterns = _patterns(vocabulary)
    scores, diagnostics = {}, Counter()
    start = monotonic(), process_time()
    for session, evidence in tokens.items():
        scores[session], coverage = score_session(_fragments(evidence, frozen.policy), patterns, **frozen.policy.options)
        _add_diagnostics(diagnostics, coverage)
    specs, tables = matrices.build_matrices(common, vocabulary, scores, {
        session: evidence.diagnostics for session, evidence in tokens.items()
    })
    diagnostics.update(wall_seconds=monotonic() - start[0], cpu_seconds=process_time() - start[1])
    return specs, tables, dict(diagnostics)


@dataclass(frozen=True, slots=True)
class DiscoveryAccount:
    key: str
    stratum: tuple[str, int]


def accumulate(account_keys, load_tokens, policy, guard=None):
    """Combine compact exact support masks while keeping only one account's tokens resident."""
    masks, diagnostics, per_account = {}, Counter(), {}
    eligible = 0
    ordered = tuple(sorted(account_keys))
    if len(set(ordered)) != len(ordered):
        raise ValueError("F3 discovery must count each authorized account once")
    for index, key in enumerate(ordered):
        if guard is not None:
            guard()
        account = load_tokens(key)
        fragments = tuple(fragment for session in account.values() for fragment in _fragments(session, policy))
        local = discover_v2({key: fragments}, **policy.options)
        per_account[key] = local.diagnostics
        _add_diagnostics(diagnostics, local.diagnostics)
        if local.eligible_mask:
            bit = 1 << index
            eligible |= bit
            for pattern in local.masks:
                masks[pattern] = masks.get(pattern, 0) | bit
    return Discovery(ordered, eligible, masks, dict(diagnostics)), per_account


def _vocabulary(evidence, selected):
    denominator = evidence.eligible_mask.bit_count()
    return [{**_pattern_fields(pattern), "id": f"p{ordinal:03d}",
             "support_accounts": evidence.masks[pattern].bit_count(), "eligible_discovery_accounts": denominator,
             "support_fraction": evidence.masks[pattern].bit_count() / denominator}
            for ordinal, pattern in enumerate(selected, 1)]


def _check_job(started, guard, wall_seconds, rss_bytes):
    if monotonic() - started > wall_seconds:
        raise RuntimeError("F3 discovery exceeded its wall-time limit")
    if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024 > rss_bytes:
        raise RuntimeError("F3 discovery exceeded its peak RSS limit")
    if guard is not None:
        guard()


def discover(accounts, load_tokens, *, fit_scope, output, binding, guard=None, wall_seconds=600, rss_bytes=2 * 1024**3):
    """Discover the approved portfolio from exactly the explicitly bound fit roster.

    Each completed token-policy/matching job persists exact account support and
    structural-start evidence so interrupted runs only repeat the unfinished job.
    """
    roster = tuple(DiscoveryAccount(key, tuple(stratum)) for key, stratum in accounts)
    keys = tuple(account.key for account in roster)
    if (not isinstance(fit_scope, TrainingFitScope) or keys != fit_scope.ordered_accounts
            or not keys or len(set(keys)) != len(keys)):
        raise PermissionError("F3 discovery needs the exact ordered scope of an authenticated Training roster")
    output = Path(output)
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    subsets = _stability_subsets(roster)
    variants, reports = {}, {}
    lifetime = "temporary_profile" if fit_scope.temporary else "training"
    jobs = dict.fromkeys((policy.tokens, policy.matching) for policy in POLICIES.values())
    for tokens, matching in jobs:
        grouped = {variant: policy for variant, policy in POLICIES.items()
                   if (policy.tokens, policy.matching) == (tokens, matching)}
        policy = next(iter(grouped.values()))
        context = {"inputs": binding, "fit_scope_sha256": fit_scope.sha256,
                   "roster": [(account.key, account.stratum) for account in roster],
                   "stability_subsets": [sorted(subset) for subset in subsets],
                   "job": [tokens, matching], "matching": policy.options,
                   "limits": {"wall_seconds": wall_seconds, "rss_bytes": rss_bytes},
                   "lifetime": lifetime}
        path = output / f"{tokens}-{matching}.json"
        reused = path.exists()

        def compute():
            started, cpu = monotonic(), process_time()

            def within_budget():
                _check_job(started, guard, wall_seconds, rss_bytes)

            evidence, opportunities = accumulate(keys, load_tokens, policy, within_budget)
            portfolios, stability = {}, {}
            for variant, method in grouped.items():
                selected = select_v2(evidence, portfolio=method.portfolio)
                portfolios[variant] = _vocabulary(evidence, selected)
                stability[variant] = _stability(evidence, selected, subsets, method.portfolio)
            eligible = evidence.eligible_mask.bit_count()
            within_budget()
            return {"source": context, "ordered_account_keys": evidence.account_keys,
                    "eligible_account_mask": hex(evidence.eligible_mask), "eligible_accounts": eligible,
                    "support_floor": support_floor(eligible), "structural_opportunities": opportunities,
                    "diagnostics": evidence.diagnostics, "stability": stability, "vocabularies": portfolios,
                    "candidate_support": [[*pattern, hex(mask)] for pattern, mask in sorted(evidence.masks.items())],
                    "wall_seconds": monotonic() - started, "cpu_seconds": process_time() - cpu,
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}

        payload = _checkpoint(path, context, compute)
        with path.open("rb") as stream:
            source_sha = file_digest(stream, "sha256").hexdigest()
        for variant, vocabulary in payload["vocabularies"].items():
            variants[variant] = FrozenVocabulary.bind(variant, vocabulary, source_sha, lifetime)
        reports[path.stem] = {name: payload[name] for name in (
            "eligible_accounts", "support_floor", "diagnostics", "stability", "wall_seconds", "cpu_seconds",
            "peak_rss_bytes",
        )} | {"candidates": len(payload["candidate_support"]), "bytes": path.stat().st_size, "reused": reused,
              "sha256": source_sha}
    return variants, reports


def sensitivity_pair(primary, sensitivity, tokens, *, equal_scoring=None):
    """Classify exact structure separately from evidence limited to observed scoring."""
    if (primary.variant, sensitivity.variant) not in {("F3-B2", "F3-B2-S"), ("F3-B4", "F3-B4-S")}:
        raise ValueError("F3 sensitivity comparison requires an approved paired representation")
    patterns = _patterns(primary.vocabulary)
    same_patterns = patterns == _patterns(sensitivity.vocabulary)
    # Only cross-game directional stake flags can change between the two policies.
    structural = same_patterns and all(modifier not in {"STAKE_INCREASE", "STAKE_DECREASE"}
                                       for _, _, modifier in patterns)
    changed_tokens = retained_tokens = 0
    modifier_changes = Counter()
    opportunity_changes = Counter()
    present, unavailable = (Counter(), Counter()), (Counter(), Counter())
    for session in tokens.values():
        for left, right in zip(session.primary, session.sensitivity, strict=True):
            for a, b in zip(left, right, strict=True):
                if (a.base, a.timestamp_ns, a.source_position) != (b.base, b.timestamp_ns, b.source_position):
                    raise ValueError("F3 sensitivity tokens changed retained positions or base tokens")
                retained_tokens += 1
                for index, token in enumerate((a, b)):
                    present[index].update(token.items)
                    unavailable[index].update(token.unknown)
                if a != b:
                    changed_tokens += 1
                    modifier_changes.update(set(b.items) - set(a.items))
                    opportunity_changes.update(set(b.unknown) ^ set(a.unknown))
    if not same_patterns:
        classification = "distinct_learned_vocabularies"
    elif structural:
        classification = "exact_structural_scoring_equivalence"
    elif equal_scoring is True:
        classification = "empirical_equality_within_profile"
    elif equal_scoring is False or changed_tokens:
        classification = "identical_motifs_with_potentially_different_scoring"
    else:
        classification = "inconclusive_equivalence"
    return {"classification": classification, "same_ordered_motifs": same_patterns,
            "same_ordered_vocabulary_evidence": primary.sha256 == sensitivity.sha256,
            "retained_tokens": retained_tokens, "changed_tokens": changed_tokens,
            "modifier_opportunities": {label: {"present": dict(present[i]), "unavailable": dict(unavailable[i])}
                                       for i, label in enumerate(("primary", "sensitivity"))},
            "added_modifiers": dict(modifier_changes),
            "changed_modifier_opportunities": dict(opportunity_changes), "equal_scoring_within_profile": equal_scoring}
