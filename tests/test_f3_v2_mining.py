"""Hand-derived F3 v2 examples independent of the production matcher."""

import pytest

from gambling_research.features.f3_v2_mining import (
    Discovery,
    Score,
    discover_v2,
    pattern_category,
    score_v2,
    select_v2,
    support_floor,
)
from gambling_research.features.f3_v2_tokens import Token


SECOND = 1_000_000_000


def base(*tokens):
    return tokens, -1, ""


def tokens(*bases):
    return tuple(Token(item, index * SECOND, index) for index, item in enumerate(bases))


def itemsets(*rows):
    return tuple(
        Token(base_item, index * SECOND, index, items, unknown)
        for index, (base_item, items, unknown) in enumerate(rows)
    )


def test_discovery_support_counts_accounts_with_structural_starts_and_uses_both_floors():
    common = (tokens("C", "D"),)
    ten = {f"rare-{i}": (tokens("A", "B", "A", "B"), tokens("A", "B")) for i in range(10)}
    inactive = {"inactive": (tokens("A"), tokens("B"))}
    accounts = {**ten, **{f"common-{i}": common for i in range(190)}, **inactive}

    discovery = discover_v2(accounts, max_skips=0, max_seconds=None, extended=False)
    assert discovery.eligible_mask.bit_count() == 200
    assert discovery.masks[base("A", "B")].bit_count() == 10
    assert support_floor(discovery.eligible_mask.bit_count()) == 10
    assert base("A", "B") in select_v2(discovery)

    discovery = discover_v2(
        {**accounts, "new": common}, max_skips=0, max_seconds=None, extended=False,
    )
    assert support_floor(discovery.eligible_mask.bit_count()) == 11
    assert select_v2(discovery) == (base("C", "D"),)
    assert select_v2(discovery, subset=tuple(ten)) == tuple(sorted(
        p for p in discovery.masks if p[0][0] in {"A", "B"}
    ))
    assert not select_v2(discovery, subset=tuple(ten)[:-1])
    with pytest.raises(ValueError, match="part of the discovery"):
        select_v2(discovery, subset=("application",))


def test_portfolio_uses_qualified_category_slots_and_refills_in_global_order():
    rounds = [base(f"ROUND_R{i:03}", "ROUND_R") for i in range(101)]
    mixed = [base(f"ROUND_M{i:03}", "DEPOSIT") for i in range(33)]
    finance = [base("DEPOSIT", "WITHDRAWAL"), base("WITHDRAWAL", "DEPOSIT")]
    masks = (
        {pattern: (1 << 20) - 1 for pattern in reversed(rounds)}
        | {pattern: (1 << 15) - 1 for pattern in reversed(mixed)}
        | {pattern: (1 << 10) - 1 for pattern in reversed(finance)}
        | {base("DEPOSIT", "DEPOSIT"): (1 << 9) - 1}
    )
    discovery = Discovery(tuple(map(str, range(20))), (1 << 20) - 1, masks, {})

    assert select_v2(discovery) == tuple(rounds[:100])
    # Only two of the ten finance slots can be filled above the floor. The
    # remaining eight slots go to the next round-only candidates.
    assert select_v2(discovery, portfolio=True) == (*rounds[:68], *mixed[:30], *finance)
    assert [pattern_category(p) for p in (rounds[0], mixed[0], finance[0])] == [
        "round_only", "mixed_event", "financial_only",
    ]


def test_structural_paths_observe_event_and_time_limits_and_physical_gaps():
    session = tuple(
        Token(item, time * SECOND, number)
        for item, time, number in (("A", 0, 1), ("X", 1, 2), ("B", 2, 4), ("B", 4, 9), ("C", 1802, 10))
    )
    discovery = discover_v2({"one": (session,)}, max_skips=2, max_seconds=1800, extended=False)

    # A reaches each B, and both B positions can reach C. X is one second
    # beyond the elapsed limit from C. The direct A-C hop skips three events.
    assert base("A", "B", "C") in discovery.masks
    assert base("B", "C") in discovery.masks
    assert base("A", "C") not in discovery.masks
    assert base("X", "C") not in discovery.masks
    assert discovery.diagnostics == {
        "position_paths_examined": 22,
        "admitted_edges": 8,
        "time_pruned_edges": 1,
        "intervening_source_rows_sum": 25,
        "intervening_source_rows_max": 7,
        "elapsed_gap_ns_sum": 3611 * SECOND,
        "elapsed_gap_ns_max": 1800 * SECOND,
        "structural_starts_2": 4,
        "structural_starts_3": 3,
        "structural_starts_4": 2,
    }
    patterns = (base("A", "B"), base("A", "B", "C"), base("B", "C"), base("A", "C"))
    scores, _ = score_v2((session,), patterns, max_skips=2, max_seconds=1800, extended=False)
    assert scores == (
        Score(1, 1, 1 / 4, 1.0, 4, 4, 0, 1, 1, 1),
        Score(1, 1, 1 / 3, 1.0, 3, 3, 0, 1, 1, 1),
        Score(1, 2, 1 / 2, 1.0, 4, 4, 0, 1, 1, 1),
        Score(0, 0, 0.0, 0.0, 4, 4, 0, 1, 1, 0),
    )


def test_ties_keep_source_order_and_elapsed_boundary_is_exact_to_nanoseconds():
    session = (Token("B", 0, 2), Token("A", 0, 3), Token("C", SECOND + 1, 4))
    patterns = (base("B", "A"), base("A", "B"), base("A", "C"))
    scores, diagnostics = score_v2((session,), patterns, max_skips=2, max_seconds=1, extended=False)
    assert tuple(score.presence for score in scores) == (1, 0, 0)
    assert diagnostics["structural_starts_2"] == 1
    assert diagnostics["time_pruned_edges"] == 2


def test_scoring_counts_overlapping_starts_and_never_crosses_sessions():
    sessions = (tokens("A", "A", "A"), tokens("A"), tokens("B"))
    shapes = (base("A", "A"), base("A", "B"), base("A", "A", "A", "B"))
    for skips in (0, 2):
        scores, _ = score_v2(sessions, shapes, max_skips=skips, max_seconds=None, extended=False)
        assert scores == (
            Score(1, 2, 1.0, 1.0, 2, 2, 0, 1, 1, 1),
            Score(0, 0, 0.0, 0.0, 2, 2, 0, 1, 1, 0),
            Score(None, None, None, None, 0, 0, 0, 0, 0, 0),
        )


def test_unknown_modifiers_affect_only_compatible_starts_and_confirmed_hits_win():
    unresolved_b = ("B", (), ("STAKE",))
    sessions = (
        itemsets(("A", (), ()), unresolved_b, ("B", ("STAKE_INCREASE",), ())),
        itemsets(("A", (), ()), unresolved_b),
        itemsets(("A", (), ()), ("B", ("STAKE_STABLE",), ())),
        tokens("A"),
        itemsets(("A", (), ()), ("C", (), ("STAKE",))),
    )
    patterns = (
        (("A", "B"), 1, "STAKE_INCREASE"),
        (("A", "B"), 1, "WIN_SIGNIFICANT"),
        (("A", "B"), 1, "STAKE_DECREASE"),
        base("A", "B"),
    )
    scores, _ = score_v2(sessions, patterns, max_skips=1, max_seconds=None, extended=True)
    assert scores == (
        Score(1, 1, 1 / 4, 1 / 3, 5, 4, 1, 4, 3, 1),
        Score(0, 0, 0.0, 0.0, 5, 5, 0, 4, 4, 0),
        Score(None, 0, 0.0, 0.0, 5, 3, 2, 4, 2, 0),
        Score(1, 3, 3 / 5, 3 / 4, 5, 5, 0, 4, 4, 3),
    )
    blank, _ = score_v2(sessions[1:2], patterns[:1], max_skips=1, max_seconds=None, extended=True)
    assert blank == (Score(None, None, None, None, 1, 0, 1, 1, 0, 0),)


def test_extended_discovery_attaches_at_most_one_observed_item_at_the_source_offset():
    accounts = {
        "alpha": (itemsets(("A", ("STAKE_STABLE", "WIN_SIGNIFICANT"), ()), ("B", ("PACE_TIE",), ())),),
        "beta": (itemsets(("A", ("WIN_SIGNIFICANT",), ("STAKE",)), ("B", (), ("PACE",))),),
    }
    modes = {"max_skips": 0, "max_seconds": None}
    extended = discover_v2(accounts, **modes, extended=True)
    assert extended.masks == {
        base("A", "B"): 0b11,
        (("A", "B"), 0, "STAKE_STABLE"): 0b01,
        (("A", "B"), 0, "WIN_SIGNIFICANT"): 0b11,
        (("A", "B"), 1, "PACE_TIE"): 0b01,
    }
    original = discover_v2(accounts, **modes, extended=False)
    assert original.masks == {base("A", "B"): 0b11}
