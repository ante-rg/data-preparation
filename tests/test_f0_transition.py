"""Synthetic arithmetic and alignment checks for session-based F0 changes."""

from decimal import Decimal, localcontext

import pytest

from gambling_research.features.f0_state import STATE_FEATURES
from gambling_research.features.f0_transition import (
    TRANSITION_COVERAGE_FIELDS, TRANSITION_FEATURES, extract_transitions,
)
from gambling_research.features.monetary_export import export_eur_aggregate


def state(player, session, **observed):
    zero = {"int64": 0, "float64": 0.0, "decimal128_38_2": Decimal(0)}
    return {
        "player_id": player,
        "session_id": session,
        **{name: zero[field["type"]] for name, field in STATE_FEATURES.items()},
        **observed,
    }


def link(player, transition, origin, destination, *, eligible=True, ordinal=1):
    return {
        "player_id": player,
        "transition_id": transition,
        "from_session_id": origin,
        "to_session_id": destination,
        "structurally_eligible": eligible,
        "transition_ordinal": ordinal,
    }


def test_all_state_fields_have_absolute_changes_and_only_applicable_terms_have_relative_changes():
    excluded = {
        f"{funding}_{feature}"
        for funding in ("REAL", "BONUS", "MIXED")
        for feature in ("net_gambling_result_eur", "stake_cv", "loss_round_ratio",
                        "payout_to_stake_ratio", "unique_games_ratio")
    }
    assert len(TRANSITION_FEATURES) == 117
    assert len(STATE_FEATURES) == 66
    assert {name.removeprefix("abs_change__") for name in TRANSITION_FEATURES
            if name.startswith("abs_change__")} == set(STATE_FEATURES)
    assert {name.removeprefix("rel_change__") for name in TRANSITION_FEATURES
            if name.startswith("rel_change__")} == set(STATE_FEATURES) - excluded
    assert TRANSITION_FEATURES["abs_change__REAL_total_wagered_eur"]["rounding"] == "ordinary"
    assert TRANSITION_FEATURES["rel_change__REAL_total_wagered_eur"]["unit"] == "fraction"


def test_changes_use_pre_export_endpoints_and_keep_funding_and_sign_separate():
    origin = state("a", "before", deposit_count=2, deposit_amount_eur=Decimal("0.0049"),
                   REAL_total_wagered_eur=Decimal("1.001"), BONUS_total_winnings_eur=Decimal("1.009"),
                   MIXED_net_gambling_result_eur=Decimal("-1.234"), REAL_loss_round_ratio=0.25,
                   REAL_mean_round_gap_seconds=1.0)
    destination = state("a", "after", deposit_count=5, deposit_amount_eur=Decimal("0.0051"),
                        REAL_total_wagered_eur=Decimal("1.009"), BONUS_total_winnings_eur=Decimal("1.001"),
                        MIXED_net_gambling_result_eur=Decimal("-1.239"), REAL_loss_round_ratio=0.40,
                        REAL_mean_round_gap_seconds=1.0)

    (row,), (coverage,) = extract_transitions([origin, destination], [link("a", "change", "before", "after")])

    assert set(row) == {"player_id", "transition_id", *TRANSITION_FEATURES}
    assert set(coverage) == {"player_id", "transition_id", *TRANSITION_COVERAGE_FIELDS}
    assert row["abs_change__deposit_count"] == 3
    assert row["rel_change__deposit_count"] == 1.5
    assert row["abs_change__deposit_amount_eur"] == Decimal("0.0002")
    assert row["rel_change__deposit_amount_eur"] == pytest.approx(0.04081632653061224)
    assert export_eur_aggregate(origin["deposit_amount_eur"], "total_deposits") == Decimal("0.00")
    assert export_eur_aggregate(destination["deposit_amount_eur"], "total_deposits") == Decimal("0.01")
    assert export_eur_aggregate(row["abs_change__deposit_amount_eur"], "ordinary") == Decimal("0.00")
    assert row["abs_change__REAL_total_wagered_eur"] == Decimal("0.008")
    assert row["abs_change__BONUS_total_winnings_eur"] == Decimal("-0.008")
    assert export_eur_aggregate(row["abs_change__REAL_total_wagered_eur"], "ordinary") == Decimal("0.01")
    assert export_eur_aggregate(row["abs_change__BONUS_total_winnings_eur"], "ordinary") == Decimal("-0.01")
    assert row["abs_change__MIXED_net_gambling_result_eur"] == Decimal("-0.005")
    assert export_eur_aggregate(row["abs_change__MIXED_net_gambling_result_eur"], "ordinary") == Decimal("-0.01")
    assert row["abs_change__REAL_loss_round_ratio"] == pytest.approx(0.15)
    assert row["rel_change__REAL_mean_round_gap_seconds"] == 0.0


def test_unavailable_endpoints_and_zero_origins_stay_distinct():
    origin = state("a", "s1", deposit_count=0, deposit_amount_eur=Decimal(0),
                   bonus_credit_eur=None, REAL_mean_round_gap_seconds=0.0, BONUS_mean_stake_eur=None)
    destination = state("a", "s2", deposit_count=1, deposit_amount_eur=None,
                        bonus_credit_eur=Decimal("2.3"), REAL_mean_round_gap_seconds=1.0,
                        BONUS_mean_stake_eur=None)

    (row,), (coverage,) = extract_transitions([origin, destination], [link("a", "t1", "s1", "s2")])

    assert row["abs_change__deposit_count"] == 1
    assert row["rel_change__deposit_count"] is None
    assert row["abs_change__deposit_amount_eur"] is None
    assert row["abs_change__bonus_credit_eur"] is None
    assert row["rel_change__bonus_credit_eur"] is None
    assert row["abs_change__REAL_mean_round_gap_seconds"] == 1.0
    assert row["rel_change__REAL_mean_round_gap_seconds"] is None
    assert coverage["unavailable_origin_features"] == ["bonus_credit_eur", "BONUS_mean_stake_eur"]
    assert coverage["unavailable_destination_features"] == ["deposit_amount_eur", "BONUS_mean_stake_eur"]
    assert "deposit_count" in coverage["zero_origin_relative_features"]
    assert "REAL_mean_round_gap_seconds" in coverage["zero_origin_relative_features"]
    assert "deposit_amount_eur" not in coverage["zero_origin_relative_features"]


def test_link_selection_preserves_supplied_order_and_excludes_structurally_unavailable_pairs():
    states = [state("a", "s1", deposit_count=3), state("b", "s1", deposit_count=7),
              state("a", "s2", deposit_count=5), state("a", "s3", deposit_count=19),
              state("b", "s2", deposit_count=4), state("a", "s4", deposit_count=15)]
    links = [link("a", "t1", "s1", "s2"), link("a", "t2", "s2", "s3", eligible=False, ordinal=2),
             link("b", "t2", "s1", "s2"), link("a", "t3", "s3", "s4", ordinal=3)]

    rows, coverage = extract_transitions(states, links)

    assert [(row["player_id"], row["transition_id"], row["abs_change__deposit_count"])
            for row in rows] == [("a", "t1", 2), ("b", "t2", -3), ("a", "t3", -4)]
    assert [(row["player_id"], row["transition_id"])
            for row in coverage] == [("a", "t1"), ("b", "t2"), ("a", "t3")]
    assert extract_transitions([state("a", "singleton")], []) == ([], [])


@pytest.mark.parametrize(("bad_link", "message"), [
    (link("a", "t1", "s1", "s3"), "consecutive"),
    (link("a", "t1", "s2", "s1"), "consecutive"),
    (link("a", "t1", "s1", "s1"), "consecutive"),
    (link("a", "t1", "s1", "outside"), "of the link account"),
    (link("a", "t1", "s1", "s2", ordinal=2), "ordinal"),
    (link("a", "t1", "s1", "s2", eligible=1), "Boolean"),
    (link("a", " ", "s1", "s2"), "nonblank"),
    ({"player_id": "a", "transition_id": "t1"}, "missing fields"),
])
def test_malformed_or_misaligned_link_fails(bad_link, message):
    states = [state("a", "s1"), state("a", "s2"), state("a", "s3"), state("b", "outside")]
    with pytest.raises(ValueError, match=message):
        extract_transitions(states, [bad_link])


def test_duplicate_state_keys_and_link_observations_fail():
    origin = state("a", "s1")
    destination = state("a", "s2")
    tail = state("a", "s3")
    row = link("a", "t1", "s1", "s2")
    with pytest.raises(ValueError, match="Duplicate F0 state"):
        extract_transitions([origin, destination, origin], [row])
    with pytest.raises(ValueError, match="Duplicate common transition"):
        extract_transitions([origin, destination, tail], [row, link("a", "t1", "s2", "s3", ordinal=2)])
    with pytest.raises(ValueError, match="Duplicate common transition"):
        extract_transitions([origin, destination], [row, link("a", "t2", "s1", "s2")])


@pytest.mark.parametrize(("overrides", "message"), [
    ({"deposit_count": True}, "integer"),
    ({"deposit_count": -1}, "integer"),
    ({"deposit_count": 2**63}, "integer"),
    ({"deposit_amount_eur": Decimal("+Infinity")}, "Decimal"),
    ({"deposit_amount_eur": Decimal("-0.01")}, "nonnegative"),
    ({"session_duration_seconds": float("nan")}, "Float64"),
    ({"unexpected_column": 3}, "dictionary"),
])
def test_invalid_state_values_fail_instead_of_becoming_observed_changes(overrides, message):
    with pytest.raises(ValueError, match=message):
        extract_transitions([state("a", "s1", **overrides), state("a", "s2")], [link("a", "t1", "s1", "s2")])


def test_decimal_difference_does_not_use_the_callers_active_precision():
    before = Decimal("123456789012345678901234567890.123456789012345678901234567890")
    after = Decimal("123456789012345678901234567890.123456789012345678901234567891")
    states = [state("a", "s1", REAL_total_wagered_eur=before), state("a", "s2", REAL_total_wagered_eur=after)]
    with localcontext(prec=3, Emax=10, Emin=-10):
        (row,), _ = extract_transitions(states, [link("a", "t1", "s1", "s2")])
    assert row["abs_change__REAL_total_wagered_eur"] == Decimal("1E-30")
    assert row["rel_change__REAL_total_wagered_eur"] == pytest.approx(8.1000000729e-60, rel=1e-12, abs=0.0)


def test_relative_float_overflow_is_explicit():
    states = [state("a", "s1", session_duration_seconds=1e-310),
              state("a", "s2", session_duration_seconds=1e308)]
    with pytest.raises(OverflowError, match="Float64"):
        extract_transitions(states, [link("a", "t1", "s1", "s2")])


def test_decimal_ratio_cancels_common_scale_before_float_conversion():
    states = [state("a", "s1", deposit_amount_eur=Decimal("4E-10000")),
              state("a", "s2", deposit_amount_eur=Decimal("5E-10000"))]

    (row,), _ = extract_transitions(states, [link("a", "t1", "s1", "s2")])

    assert row["abs_change__deposit_amount_eur"] == Decimal("1E-10000")
    assert row["rel_change__deposit_amount_eur"] == 0.25
