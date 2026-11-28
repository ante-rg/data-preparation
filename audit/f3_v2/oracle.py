"""Independent tiny F3 v2 reference using bounded combinations and start-state sets."""
from collections import Counter, defaultdict
from itertools import combinations, product
from random import Random

NS = 10**9


def candidate_paths(session, skips, seconds, *, exhaustive=False):
    for length in range(2, 5):
        if exhaustive:
            indices = combinations(range(len(session)), length)
        else:
            offsets = tuple(
                tuple(sum(steps[:end]) for end in range(length))
                for steps in product(range(1, skips + 2), repeat=length - 1)
            )
            indices = (tuple(start + offset for offset in shape)
                       for shape in offsets for start in range(len(session) - shape[-1]))
        for path in indices:
            if any(right - left > skips + 1 or (seconds is not None and
                   session[right][1] - session[left][1] > seconds * NS)
                   for left, right in zip(path, path[1:])):
                continue
            yield path


def fieldnames():
    return ("presence", "count", "frequency", "session_support", "structural_starts", "evaluable_starts",
            "unresolved_starts", "eligible_sessions", "evaluable_sessions", "matched_sessions")


def reference_scores(sessions, patterns, skips, seconds, *, exhaustive=False):
    groups = defaultdict(list)
    for pattern in patterns:
        groups[pattern[0]].append(pattern)
    length_starts, length_sessions = Counter(), Counter()
    hits, unknowns, sessions_hit, sessions_unknown = Counter(), Counter(), Counter(), Counter()
    for session in sessions:
        structural = defaultdict(set)
        positives, unknown = defaultdict(set), defaultdict(set)
        for path in candidate_paths(session, skips, seconds, exhaustive=exhaustive):
            structural[len(path)].add(path[0])
            if not (matching := groups.get(tuple(session[index][0] for index in path))):
                continue
            for pattern in matching:
                _, offset, item = pattern
                if offset == -1 or item in session[path[offset]][3]:
                    positives[pattern].add(path[0])
                elif item.split("_")[0] in session[path[offset]][4]:
                    unknown[pattern].add(path[0])
        for length, starts in structural.items():
            length_starts[length] += len(starts)
            length_sessions[length] += 1
        for pattern, starts in positives.items():
            hits[pattern] += len(starts)
            sessions_hit[pattern] += 1
        for pattern, starts in unknown.items():
            unresolved = starts - positives.get(pattern, set())
            unknowns[pattern] += len(unresolved)
            if unresolved and not positives.get(pattern):
                sessions_unknown[pattern] += 1
    result = []
    for p in patterns:
        length = len(p[0])
        eligible_starts = length_starts[length]
        eligible_sessions = length_sessions[length]
        n = hits[p]
        u = unknowns[p]
        eval_starts = eligible_starts - u
        eval_sessions = eligible_sessions - sessions_unknown[p]
        result.append((1 if n else None if not eligible_starts or u else 0,
                       n if eval_starts else None,
                       n / eval_starts if eval_starts else None,
                       sessions_hit[p] / eval_sessions if eval_sessions else None,
                       eligible_starts, eval_starts, u, eligible_sessions, eval_sessions, sessions_hit[p]))
    return result


def reference_support(accounts, skips, seconds, extended):
    support = defaultdict(set)
    eligible = set()
    for name, sessions in accounts.items():
        for session in sessions:
            for path in candidate_paths(session, skips, seconds, exhaustive=True):
                eligible.add(name)
                base = tuple(session[position][0] for position in path)
                support[(base, -1, "")].add(name)
                if extended:
                    for offset, position in enumerate(path):
                        for item in session[position][3]:
                            support[(base, offset, item)].add(name)
    return dict(support), eligible


def reference_selection(support, eligible, *, portfolio):
    threshold = max(10, -(-len(eligible) // 20))
    actual_support = {p: len(keys & eligible) for p, keys in support.items()}
    ranked = sorted((p for p, count in actual_support.items() if count >= threshold),
                    key=lambda p: (-actual_support[p], p))
    if not portfolio:
        return ranked[:100]
    round_only, mixed, finance_only = [], [], []
    for p in ranked:
        tokens = p[0]
        rounds = sum(token.startswith("ROUND_") for token in tokens)
        target = round_only if rounds == len(tokens) else mixed if rounds else finance_only
        target.append(p)
    fixed = set(round_only[:60]) | set(mixed[:30]) | set(finance_only[:10])
    remainder = [p for p in ranked if p not in fixed]
    fixed.update(remainder[:100 - len(fixed)])
    return [p for p in ranked if p in fixed]


def run_synthetic():
    from gambling_research.features.f3_v2_mining import discover_v2, score_v2, select_v2
    from gambling_research.features.f3_v2_tokens import Token
    rng = Random(251125)
    bases = ("ROUND_LOSS_REAL", "ROUND_WIN_REAL", "ROUND_LOSS_BONUS", "DEPOSIT")
    items = (("STAKE", "STAKE_STABLE"), ("PACE", "PACE_FASTER"), ("WIN", "WIN_SIGNIFICANT"))

    def synth_session(size):
        at = pos = 0
        tokens = []
        for _ in range(size):
            at += rng.choice((0, 1, 17 * NS, 1799 * NS, 1800 * NS, 1800 * NS + 1))
            pos += rng.randint(1, 4)
            base = rng.choice(bases)
            active, unknown = [], []
            if base.startswith("ROUND"):
                for family, item in items:
                    kind = rng.randrange(3)
                    if kind == 1:
                        active.append(item)
                    elif kind == 2:
                        unknown.append(family)
            tokens.append((base, at, pos, tuple(active), tuple(unknown)))
        return tokens

    count = supports = portfolios = 0
    for replicate in range(26):
        accounts = {f"a{index:03}": [synth_session(rng.randrange(0, 11)) for _ in range(2)]
                    for index in range(14 + (replicate % 6))}
        for skips, seconds in ((0, None), (2, 1800)):
            for extended in (False, True):
                opts = dict(max_skips=skips, max_seconds=seconds, extended=extended)
                prod_accounts = {k: tuple(tuple(Token(*token) for token in session) for session in sessions)
                                 for k, sessions in accounts.items()}
                want_support, want_eligible = reference_support(accounts, skips, seconds, extended)
                disc = discover_v2(prod_accounts, **opts)
                def bits(mask):
                    return {key for i, key in enumerate(disc.account_keys) if mask & (1 << i)}
                assert {p: bits(mask) for p, mask in disc.masks.items()} == want_support
                assert bits(disc.eligible_mask) == want_eligible
                supports += len(want_support)
                sample = set(sorted(accounts)[::2])
                for subset, active in ((None, want_eligible), (sample, want_eligible & sample)):
                    for portfolio in (False, True):
                        assert list(select_v2(disc, subset=subset, portfolio=portfolio)) == reference_selection(
                            want_support, active, portfolio=portfolio)
                        portfolios += 1
                patterns = sorted(want_support)[::3][:75]
                patterns += [(tuple([bases[0]] * length), 0 if extended else -1,
                              "PACE_NEVER_OBSERVED" if extended else "")
                             for length in (2, 3, 4)]
                patterns = list(dict.fromkeys(patterns))
                for key, sessions in list(accounts.items())[:4]:
                    want = reference_scores(sessions, patterns, skips, seconds, exhaustive=True)
                    got = score_v2(prod_accounts[key], patterns, **opts)[0]
                    assert [tuple(getattr(cell, field) for field in fieldnames()) for cell in got] == want
                    count += len(patterns)
    # An adversarial ranking pool intentionally fills all three quota categories.
    from gambling_research.features.f3_v2_mining import Discovery
    many = ("ROUND_LOSS_REAL", "ROUND_WIN_REAL", "ROUND_LOSS_BONUS", "ROUND_WIN_BONUS", "DEPOSIT", "WITHDRAWAL",
            "BONUS_CREDIT")
    names = tuple(f"r{index:03}" for index in range(192))
    support = {(p, -1, ""): set(names[: rng.randrange(1, len(names) + 1)]) for p in product(many, repeat=3)}
    masks = {p: sum(1 << i for i, name in enumerate(names) if name in keys) for p, keys in support.items()}
    disc = Discovery(names, (1 << len(names)) - 1, masks, {})
    for subset in (set(names), set(names[::2])):
        for portfolio in (True, False):
            assert list(select_v2(disc, subset=subset, portfolio=portfolio)) == reference_selection(
                support, subset, portfolio=portfolio)
            portfolios += 1
    print(dict(synthetic_pattern_support_masks=supports, synthetic_scores=count, synthetic_rankings=portfolios))


if __name__ == "__main__":
    run_synthetic()
