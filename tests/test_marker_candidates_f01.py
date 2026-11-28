from decimal import Decimal
from types import SimpleNamespace

import numpy as np
import pandas as pd

from audit.marker_candidates_f01 import (
    _adjacent_game,
    _cross_financial,
    _endpoint,
    _game_links,
    _historical_destinations,
    _pair_support_sensitivity,
    _trigger_mean,
    _within_financial,
)
from gambling_research.features.f1_game_pairs import adjacent_summary
from gambling_research.features.f1_inputs import Round


def _frame(rows, key="session_id"):
    index = pd.MultiIndex.from_tuples(
        [("p", str(i)) for i in range(len(rows))], names=["player_id", key]
    )
    return pd.DataFrame(rows, index=index)


def _selected(rows, ending):
    return next((definition, values) for definition, values in rows if definition["marker_id"].endswith(ending))


def test_cross_game_exact_joint_axes_direction_and_missing_origin():
    # The first upward switch increases by exactly EUR 1 and 50%.
    # The second has an undefined relative comparison. It cannot erase
    # the confirmed first increase and cannot conceal a decrease.
    possibilities = [[("a", "2"), ("b", "3"), ("a", "0"), ("b", "1")],
                     [("a", "0"), ("b", "1")],
                     [("a", "99"), ("b", "101")],
                     [("a", "2"), ("a", "3")]]
    rows = []
    for options in possibilities:
        block = tuple(Round(i, i, 0, "REAL", Decimal(stake), Decimal(0), "b")
                      for i, (_, stake) in enumerate(options))
        games = {i: game for i, (game, _) in enumerate(options)}
        row, _ = adjacent_summary(SimpleNamespace(blocks=[block]), games, Decimal(1))
        rows.append(row)
    candidates = list(_adjacent_game(_frame(rows), "REAL"))
    _, increase = _selected(candidates, "CROSS_GAME_STAKE_INCREASE.REAL.primary")
    _, decrease = _selected(candidates, "CROSS_GAME_STAKE_DECREASE.REAL.primary")
    _, same = _selected(candidates, "SAME_GAME_STAKE_INCREASE.REAL")
    _, switched = _selected(candidates, "GAME_SWITCH.REAL")
    np.testing.assert_equal(increase.to_numpy(), [1, np.nan, 0, np.nan])
    np.testing.assert_equal(decrease.to_numpy(), [1, 0, 0, np.nan])
    np.testing.assert_equal(same.to_numpy(), [np.nan, np.nan, np.nan, 1])
    np.testing.assert_equal(switched.to_numpy(), [1, 1, 1, 0])


def test_longer_within_bonus_prefix_uses_only_valid_bounds():
    state = _frame([
        {"REAL_loss_runs": 1, "REAL_max_observed_loss_run": 5, "REAL_loss_deposit_links": 0,
         "REAL_deposit_after_loss_mean_loss_run_length": np.nan, "REAL_bonus_credit_after_loss_count": count,
         "REAL_bonus_credit_after_loss_mean_loss_run_length": mean}
        for count, mean in [(2, 4.5), (2, 3), (1, 4), (0, np.nan), (0, np.nan)]
    ])
    coverage = _frame([
        {"bonus_balance_missing_amount_count": ambiguous, "bonus_balance_ambiguous_classification_count": 0}
        for ambiguous in (1, 0, 0, 0, 1)
    ])
    candidates = list(_within_financial(state, coverage, "REAL"))
    _, basic = _selected(candidates, "BONUS_CREDIT_AFTER_LOSS.REAL")
    _, longer = _selected(candidates, "BONUS_CREDIT_AFTER_LOSS.REAL.prefix5")
    np.testing.assert_equal(basic.to_numpy(), [1, 1, 1, 0, np.nan])
    np.testing.assert_equal(longer.to_numpy(), [1, np.nan, 0, 0, np.nan])


def test_cross_link_missing_continuity_does_not_erase_confirmed_association():
    transitions = _frame([
        {f"REAL_cross_{event}_after_loss_{field}": value for event in ("deposit", "bonus_credit")
         for field, value in (("count", count), ("origin_loss_run_length", length))}
        for count, length in [(1, 3), (np.nan, np.nan), (0, np.nan), (0, np.nan), (0, np.nan)]
    ], key="transition_id")
    coverage = _frame([
        {"terminal_funding": funding, "terminal_status": status, "relation_search_status": search,
         "prefix_bonus_missing_count": missing}
        for funding, status, search, missing in [
            ("REAL", "eligible", "continuity_barrier", 0),
            ("REAL", "eligible", "continuity_barrier", 0),
            ("REAL", "eligible", "destination_end", 1),
            ("REAL", "last_round_nonloss", "not_searched", 0),
            ("BONUS", "last_round_nonloss", "not_searched", 0),
        ]
    ], key="transition_id")
    candidates = list(_cross_financial(transitions, coverage, "REAL"))
    _, basic = _selected(candidates, "CROSS_SESSION_BONUS_CREDIT_AFTER_LOSS.REAL")
    _, longer = _selected(candidates, "CROSS_SESSION_BONUS_CREDIT_AFTER_LOSS.REAL.prefix5")
    np.testing.assert_equal(basic.to_numpy(), [1, np.nan, np.nan, 0, np.nan])
    np.testing.assert_equal(longer.to_numpy(), [0, np.nan, np.nan, 0, np.nan])


def test_composition_requires_both_played_endpoints_and_controlled_share():
    prefix = "REAL_game_link_"
    state = _frame([
        {prefix + "jaccard": j, prefix + "controlled_relative_change": delta}
        for j, delta in [(1, .25), (0, np.nan), (0, np.nan), (0, np.nan), (np.nan, np.nan),
                         (.5, -.25), (1, np.nan)]
    ], key="transition_id")
    coverage = _frame([
        {prefix + "origin_rounds": a, prefix + "destination_rounds": b, prefix + "shared_games": games,
         prefix + "controlled_positive_origin_mean": positive,
         prefix + "origin_shared_round_share": left, prefix + "destination_shared_round_share": right}
        for a, b, games, positive, left, right in [
            (5, 5, 1, True, 1, 1), (5, 5, 0, False, 0, 0), (0, 5, 0, False, np.nan, 0),
            (5, 0, 0, False, 0, np.nan), (0, 0, 0, False, np.nan, np.nan),
            (5, 5, 1, True, .4, .8), (5, 5, 1, False, 1, 1),
        ]
    ], key="transition_id")
    candidates = list(_game_links(state, coverage, "REAL"))
    definition, j_values = _selected(candidates, "GAME_COMPOSITION_SHIFT.REAL")
    _, raw_change = _selected(candidates, "GAME_CONTROLLED_STAKE_DECREASE.REAL")
    _, well_covered_change = _selected(candidates, "GAME_CONTROLLED_STAKE_DECREASE.REAL.share50")
    np.testing.assert_equal(j_values.to_numpy(), [1, 0, np.nan, np.nan, np.nan, .5, 1])
    np.testing.assert_equal(raw_change.to_numpy(), [.25, np.nan, np.nan, np.nan, np.nan, -.25, np.nan])
    np.testing.assert_equal(well_covered_change.to_numpy(), [.25, np.nan, np.nan, np.nan, np.nan, np.nan, np.nan])
    assert definition["support_evidence"]["endpoint composition category"].nunique() == 5


def test_trigger_mean_threshold_measures_only_complete_subset():
    index = _frame([{}, {}, {}, {}]).index
    changes = pd.Series([np.nan, np.nan, .3, -.2], index=index)
    windows = pd.Series([0, 0, 2, 3], index=index)
    triggers = pd.Series([0, 1, 5, 3], index=index)
    rows = list(_trigger_mean("F1", "POST_WIN_ESCALATION", "REAL", changes, windows, triggers,
                              "change", "windows", "triggers", "unrestricted", "test formula"))
    _, at_least_one = _selected(rows, ".min1")
    spec, at_least_three = _selected(rows, ".min3")
    np.testing.assert_equal(at_least_one.to_numpy(), [np.nan, np.nan, .3, -.2])
    np.testing.assert_equal(at_least_three.to_numpy(), [np.nan, np.nan, np.nan, -.2])
    assert spec["null_reasons"]["Truncated response"].tolist() == [False, True, False, False]


def test_history_ref_is_funding_compatible_and_window_specific():
    data = []
    for ordinal, funding, first, reference, persistence in [
        (1, "REAL", True, False, True), (2, "REAL", False, False, True),
        (3, "REAL", False, True, False), (4, "BONUS", False, True, True),
    ]:
        data.append({
            "player_id": "player", "scope": "adjacent_switch", "observation_id": "session",
            "comparison_ordinal": ordinal, "funding": funding,
            "first_observed_game_visit": first, "prior_reference_available": reference,
            "prior_count": 20 if reference else 0 if first else 10,
            "prior_p25_eur": .25, "prior_median_eur": .50, "prior_p75_eur": 1, "prior_p95_eur": 2,
            "rounds_1_delta_from_prior_median_eur": 2.50, "rounds_1_relative_to_prior_median": 5,
            **{f"rounds_{width}_complete": width == 1 or persistence for width in (1, 5, 10)},
            **{f"rounds_{width}_above_prior_p95": True for width in (1, 5, 10)},
            **{f"rounds_{width}_inside_prior_iqr": False for width in (1, 5, 10)},
        })
    candidates = list(_historical_destinations(pd.DataFrame(data)))
    one_def, one = _selected(candidates, "REAL.adjacent_switch.p95.rounds1")
    five_def, five = _selected(candidates, "REAL.adjacent_switch.p95.rounds5")
    np.testing.assert_equal(one.to_numpy(), [np.nan, np.nan, 1, np.nan])
    np.testing.assert_equal(five.to_numpy(), [np.nan, np.nan, np.nan, np.nan])
    assert list(one.index.names) == one_def["key_columns"] == ["player_id", "session_id", "comparison_ordinal"]
    assert five_def["null_reasons"]["Truncated response"].tolist() == [False, False, True, False]


def test_f0_endpoint_projection_uses_both_account_and_session_identity():
    values = pd.Series([12, 35, 10], index=pd.MultiIndex.from_tuples(
        [("a", "s1"), ("b", "s1"), ("b", "s2")], names=["player_id", "session_id"]
    ))
    links = pd.DataFrame({"from_session_id": ["s2", "s1"]},
                         index=pd.MultiIndex.from_tuples([("b", "t1"), ("a", "t1")],
                                                        names=["player_id", "transition_id"]))
    assert _endpoint(values, links, "from").tolist() == [10, 12]


def test_minimum_pairs_is_an_explicit_support_sensitivity():
    index = _frame([{}, {}, {}]).index
    base = ({"marker_id": "pair", "minimum_evidence": "At least one comparable pair.",
             "positive_rule": "Observed positive.", "negative_rule": "Evaluable zero.",
             "null_conditions": [], "null_reasons": {}}, pd.Series([1., 0., np.nan], index=index))
    definition, evaluated = _pair_support_sensitivity(base, pd.Series([4, 5, 7], index=index))
    np.testing.assert_equal(evaluated.to_numpy(), [np.nan, 0., np.nan])
    assert definition["marker_id"] == "pair.min5pairs"
    assert definition["null_reasons"]["Fewer than five comparable pairs"].tolist() == [True, False, False]
