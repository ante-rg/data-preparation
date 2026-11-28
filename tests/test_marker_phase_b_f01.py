from types import SimpleNamespace

import numpy as np
import pandas as pd

from audit.behavioral_marker_phase_a import Marker
from audit.marker_phase_a_stats import evaluate, personal_candidates
from audit.marker_phase_b_f01 import adapt, select


def _definition(marker_id, concept, source=()):
    family, scope, _, funding, *_ = marker_id.split(".")
    return {
        "marker_id": marker_id, "family": family.split("-")[0], "scope": scope, "funding": funding,
        "concept_id": concept, "source": list(source), "null_conditions": ["No structural opportunity"],
    }


def _select(definition, *rules):
    key = definition["marker_id"]
    return select({key: definition}, {key: {"proposed_disposition": "Multiple viable candidates"}}, {key: rules})[key]


def _keys():
    return pd.MultiIndex.from_tuples(
        [("a", "s1"), ("a", "s2"), ("a", "s3"), ("b", "s1"), ("b", "s2"), ("b", "s3")],
        names=["player_id", "session_id"],
    )


def test_loss_policy_retains_two_distinct_rules_and_discloses_censoring_change():
    key = "F1.state.LOSS_STREAK.REAL"
    definition = _definition(key, "LOSS_STREAK", ["REAL_right_censored_loss_runs"])
    fixed = {"class": "fixed", "operator": ">=", "threshold": 10,
             "discovery": {"evaluable": 13, "positive_accounts": 3}}
    population = {"class": "population", "operator": ">=", "threshold": 27., "weighting": "account",
                  "conditioning": "all", "percentile": 90}
    strict = population | {"operator": ">"}
    selection = _select(definition, strict, population, fixed)
    assert selection["disposition"] == "PRIMARY_PILOT"
    assert selection["rule"] == fixed
    assert selection["definition_updates"]["source"] == ["REAL_right_censored_loss_runs", "REAL_left_censored_loss_runs"]
    assert not selection["phase_a_counts_comparable"]
    more, = selection["additional"]
    assert more["definition_updates"]["marker_id"] == "F1.state.LONG_LOSS_STREAK.REAL"
    assert more["rule"]["threshold"] == 27
    assert type(more["rule"]["threshold"]) is int
    assert more["comparisons"] == [strict]
    sparse = _select(definition, fixed | {"discovery": {"evaluable": 13, "positive_accounts": 0}}, population, strict)
    assert sparse["disposition"] == "DEFERRED"
    assert sparse["additional"][0]["disposition"] == "PRIMARY_PILOT"


def test_loss_run_short_censoring_is_unknown_and_positive_evidence_wins():
    index = _keys()
    maximum = pd.Series([10, 2, 9, 10, np.nan, 2], index=index)
    coverage = pd.DataFrame({
        "REAL_left_censored_loss_runs": [0, 1, 0, 0, 0, 0],
        "REAL_right_censored_loss_runs": [1, 0, 0, 1, 0, 1],
        "BONUS_right_censored_loss_runs": [0, 0, 1, 0, 0, 0],
    }, index=index)
    pilot = SimpleNamespace(inputs={"F1": {"state_coverage": coverage}})
    key = "F1.state.LOSS_STREAK.REAL"
    marker = Marker(_definition(key, "LOSS_STREAK"), maximum, {"null_reasons": {}, "support_evidence": {}})
    inclusive = {"operator": ">=", "threshold": 10}
    strict = inclusive | {"operator": ">"}
    result = adapt(key, marker, pilot, inclusive)
    np.testing.assert_equal(evaluate(result.values.to_numpy(), inclusive), [1, -1, 0, 1, -1, -1])
    np.testing.assert_equal(evaluate(adapt(key, marker, pilot, strict).values.to_numpy(), strict),
                            [-1, -1, 0, -1, -1, -1])
    np.testing.assert_equal(marker.values.to_numpy(), [10, 2, 9, 10, np.nan, 2])


def test_phase_b_duration_uses_ninety_minutes_and_stake_uses_strict_account_tail():
    definition = _definition("F0.state.LONG_SESSION.all", "LONG_SESSION")
    result = _select(definition, {"class": "fixed", "threshold": 3600})
    assert result["disposition"] == "PRIMARY_PILOT"
    assert result["rule"]["threshold"] == 5400
    np.testing.assert_equal(evaluate(np.array([0., 5399., 5400., np.nan]), result["rule"]), [0, 0, 1, -1])
    stake = _definition("F0.state.HIGH_STAKE.BONUS.median", "HIGH_STAKE") | {"limitations": "Example."}
    tail = {"class": "population", "operator": ">", "threshold": 0, "weighting": "account",
            "conditioning": "all", "percentile": 90}
    result = _select(stake, tail | {"weighting": "observation"}, tail | {"operator": ">="}, tail)
    assert result["rule"] == tail
    np.testing.assert_equal(evaluate(np.array([0., .01, np.nan]), result["rule"]), [0, 1, -1])


def test_cross_game_sensitivity_registry_names_both_unavailable_counters():
    direction_field = "REAL_game_adjacent_cross_game_primary_unavailable_decreases"
    total_field = "REAL_game_adjacent_cross_game_primary_unavailable"
    definition = _definition("F1-GAME.state.CROSS_GAME_STAKE_DECREASE.REAL.primary.min5pairs",
                             "CROSS_GAME_STAKE_DECREASE", [direction_field])
    choice = _select(definition, {"reporting_reference": True, "discovery": {"evaluable": 6}})
    assert choice["disposition"] == "SENSITIVITY"
    assert direction_field in choice["definition_updates"]["source"]
    assert total_field in choice["definition_updates"]["source"]
    assert definition["source"] == [direction_field]


def test_personal_median_is_past_only_and_zero_comparisons_stay_evaluable():
    keys = pd.MultiIndex.from_tuples(
        [("a", f"s{i}") for i in range(1, 9)] + [("b", "s1")], names=["player_id", "session_id"]
    )
    values = pd.Series([0., 0., np.nan, 0., 0., 1., 2., 100., 50.], index=keys)
    first = [10, 20, 30, 40, 50, 60, 70, 80, 10]
    sessions = pd.DataFrame({"first_event_position": first, "last_event_position": [start + 1 for start in first]},
                            index=keys)
    definition = _definition("F0.state.HIGH_STAKE.REAL.median", "HIGH_STAKE") | {
        "representation": "F0/session-aggregates-v1", "units": "nominal EUR", "calibrate": True,
    }

    def at_five(descriptors, observations):
        return {row["marker_id"].split(".")[-1]: scores
                for row, scores in personal_candidates(definition, descriptors, observations)
                if ".prior5." in row["marker_id"]}

    short = at_five(values.iloc[:7], sessions.iloc[:7])
    full = at_five(values, sessions)
    pd.testing.assert_series_equal(short["absolute"], full["absolute"].reindex(values.index[:7]))
    assert full["absolute"].loc[("a", "s7")] == 2
    assert pd.isna(full["relative"].loc[("a", "s7")])
    assert full["absolute"].loc[("a", "s1"):("a", "s6")].isna().all()
    assert pd.isna(full["absolute"].loc[("b", "s1")])
