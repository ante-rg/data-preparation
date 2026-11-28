"""Independent hand-calculated game identity, stake and composition cases."""

from dataclasses import replace
from decimal import Decimal, localcontext
from fractions import Fraction

import pytest

pytest.importorskip("pyarrow")

from gambling_research.features.f1_game_pairs import (
    ADJACENT_COVERAGE, ADJACENT_FEATURES, adjacent_summary, compare_stakes, game_totals,
    matched_game_means, resolve_account,
)
from gambling_research.features.family_publication import encode_table
from test_f1_session import GAP, event, fixture, round_


def _source_fixture(rows, games):
    view, tables = fixture(rows)
    source_games = dict(zip(view.rounds.index, games, strict=True))
    events = view.events.assign(game_id=[source_games.get(index, "") for index in view.events.index])
    return replace(view, events=events, rounds=events.loc[view.rounds.index]), tables


def test_resolve_exact_game_identity_at_admitted_source_positions():
    view, tables = _source_fixture(
        [round_(1), event(1, "UpdateBonusBalance", "1"), round_(1), round_(2)],
        ["01", " 01 ", "01"],
    )
    sessions, _, games = resolve_account(view, tables, gaming_gap_ns=GAP)
    assert [round_.position for round_ in sessions[0].rounds] == [0, 2, 3]
    assert games == {0: "01", 2: " 01 ", 3: "01"}
    values, switches = adjacent_summary(sessions[0], games, Decimal(1))
    assert [(left.position, right.position) for left, right, _ in switches] == [(0, 2), (2, 3)]
    assert values["REAL_game_adjacent_cross_game_unchanged"] == 2
    assert values["REAL_game_adjacent_same_game_change_fraction"] is None

    wrong = [dict(tables["gaming_blocks"][0], first_round_source_order=2)]
    with pytest.raises(ValueError, match="block differs"):
        resolve_account(view, tables | {"gaming_blocks": wrong}, gaming_gap_ns=GAP)
    blank = view.events.assign(game_id=["01", "", " ", "01"])
    with pytest.raises(ValueError, match="invalid source order, kind or game identity"):
        resolve_account(replace(view, events=blank), tables, gaming_gap_ns=GAP)


@pytest.mark.parametrize(
    "before,after,rate,delta,relative,direction,primary,sensitivity",
    (
        ("2", "3", "1", Fraction(1), Fraction(1, 2), 1, "both", "both"),
        ("2", "1", "1", Fraction(-1), Fraction(-1, 2), -1, "both", "both"),
        ("0.80", "1", "1", Fraction(1, 5), Fraction(1, 4), 1, "neither", "both"),
        ("6", "7", "1", Fraction(1), Fraction(1, 6), 1, "absolute_only", "absolute_only"),
        ("1", "1.50", "1", Fraction(1, 2), Fraction(1, 2), 1, "relative_only", "both"),
        ("2", "2.01", "1", Fraction(1, 100), Fraction(1, 200), 1, "neither", "neither"),
        ("0", "2", "1", Fraction(2), None, 1, "unavailable", "unavailable"),
        ("0", "0", "1", Fraction(0), None, 0, "unavailable", "unavailable"),
        ("3", "3", "1", Fraction(0), Fraction(0), 0, "neither", "neither"),
        ("1", "3", None, None, Fraction(2), 1, "unavailable", "unavailable"),
    ),
)
def test_exact_signed_direct_comparisons(before, after, rate, delta, relative, direction, primary, sensitivity):
    coefficient = None if rate is None else Decimal(rate)
    result = compare_stakes(Decimal(before), Decimal(after), coefficient, same_game=False)
    assert (result.delta_eur, result.relative, result.direction) == (delta, relative, direction)
    assert (result.threshold_status("primary"), result.threshold_status("sensitivity")) == (primary, sensitivity)


def test_fx_boundary_uses_unrounded_stakes_and_retains_independent_available_axes():
    with localcontext() as context:
        context.prec = 2
        value = compare_stakes(Decimal(2), Decimal(3), Decimal("0.9999999999999999999999"), same_game=False)
        assert value.delta_eur == Fraction(9_999_999_999_999_999_999_999, 10**22)
        assert value.threshold_axes("primary") == (False, True)
        assert value.threshold_status("primary") == "relative_only"
        exact = compare_stakes(Decimal(4), Decimal(6), Decimal("0.5"), same_game=False)
        assert exact.threshold_axes("primary") == (True, True)
    zero = compare_stakes(Decimal(0), Decimal(1), Decimal(1), same_game=False)
    assert zero.threshold_axes("primary") == (True, None)
    missing_fx = compare_stakes(Decimal(1), Decimal(2), None, same_game=False)
    assert missing_fx.threshold_axes("primary") == (None, True)
    same_game = compare_stakes(Decimal(1), Decimal(2), Decimal(1), same_game=True)
    assert same_game.threshold_status("primary") is None
    missing_stake = compare_stakes(None, Decimal(2), Decimal(1), same_game=False)
    assert missing_stake.direction is None
    assert missing_stake.threshold_axes("primary") == (None, None)


def test_adjacency_boundaries_and_signed_summaries_are_funding_specific():
    view, tables = _source_fixture(
        [
            round_(0, "2"), round_(1, "2"), round_(2, "3"),
            round_(3, "4"), round_(4, "3"), round_(5, "2.90"), round_(6, "2.80"),
            round_(7, "0", funding="BONUS"), round_(8, "2", funding="BONUS"),
            event(8, "BalanceCorrection", "1"), round_(8, "1", funding="BONUS"),
            round_(9, "1", funding="BONUS"), round_(10, "1", funding="MIXED"),
        ],
        ["A", "A", "B", "B", "A", "A", "C", "A", "B", "B", "B", "A"],
    )
    sessions, _, games = resolve_account(view, tables, gaming_gap_ns=GAP)
    summaries = [adjacent_summary(session, games, Decimal(1)) for session in sessions]
    values, switches = summaries[0]
    assert values.keys() == ADJACENT_COVERAGE.keys() | ADJACENT_FEATURES.keys()
    assert len(switches) == 4
    assert values["REAL_game_adjacent_same_game_pairs"] == 3
    assert values["REAL_game_adjacent_same_game_increases"] == 1
    assert values["REAL_game_adjacent_same_game_decreases"] == 1
    assert values["REAL_game_adjacent_same_game_unchanged"] == 1
    assert values["REAL_game_adjacent_same_game_mean_delta_eur"] == 0.3
    assert values["REAL_game_adjacent_same_game_mean_relative_delta"] == 0.1
    assert values["REAL_game_adjacent_same_game_change_fraction"] == 2 / 3
    assert values["REAL_game_adjacent_cross_game_pairs"] == 3
    assert values["REAL_game_adjacent_cross_game_mean_delta_eur"] == -1 / 30
    assert values["REAL_game_adjacent_cross_game_mean_relative_delta"] == 25 / 348
    assert values["REAL_game_adjacent_cross_game_primary_both_increases"] == 1
    assert values["REAL_game_adjacent_cross_game_primary_absolute_only_decreases"] == 1
    assert values["REAL_game_adjacent_cross_game_primary_neither_decreases"] == 1
    assert values["REAL_game_adjacent_cross_game_sensitivity_both_decreases"] == 1
    assert values["REAL_game_adjacent_cross_game_primary_increase_fraction"] == 1 / 3
    assert values["REAL_game_adjacent_cross_game_primary_decrease_fraction"] == 0
    assert values["BONUS_game_adjacent_cross_game_pairs"] == 1
    assert values["BONUS_game_adjacent_cross_game_eur_available"] == 1
    assert values["BONUS_game_adjacent_cross_game_relative_available"] == 0
    assert values["BONUS_game_adjacent_cross_game_primary_unavailable_increases"] == 1
    assert values["BONUS_game_adjacent_cross_game_primary_absolute_pass"] == 1
    assert values["BONUS_game_adjacent_cross_game_primary_increase_fraction"] is None

    assert sum(row["BONUS_game_adjacent_no_predecessor"] for row, _ in summaries) == 2
    assert sum(row["BONUS_game_adjacent_same_game_pairs"] for row, _ in summaries) == 1
    assert sum(row["MIXED_game_adjacent_no_predecessor"] for row, _ in summaries) == 1
    assert sum(row["MIXED_game_adjacent_cross_game_pairs"] for row, _ in summaries) == 0
    for session, (row, _) in zip(sessions, summaries, strict=True):
        key = {"player_id": session.player_id, "session_id": session.session_id}
        for fields in (ADJACENT_COVERAGE, ADJACENT_FEATURES):
            encode_table("session_id", fields, [key | {name: row[name] for name in fields}])


def test_fixed_origin_weights_condition_on_shared_games():
    view, tables = _source_fixture(
        [round_(n, stake) for n, stake in enumerate(("2", "4", "10", "100", "6", "14", "18", "200"))],
        ["A", "A", "B", "X", "A", "B", "B", "Y"],
    )
    sessions, _, games = resolve_account(view, tables, gaming_gap_ns=GAP)
    before = game_totals(sessions[0].rounds[:4], games)
    after = game_totals(sessions[0].rounds[4:], games)
    assert before == {"A": (2, 6), "B": (1, 10), "X": (1, 100)}
    assert after == {"A": (1, 6), "B": (2, 32), "Y": (1, 200)}
    assert matched_game_means(before, after) == (Fraction(16, 3), Fraction(28, 3))
    assert matched_game_means({"X": before["X"]}, after) == (None, None)
    assert matched_game_means({}, after) == (None, None)
