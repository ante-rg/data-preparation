"""Focused checks for Phase B selection and strengthened frozen-model support."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from audit.behavioral_marker_phase_a import Marker
from audit.marker_candidates_f234 import _f4_hypothesis, _model_identity
from audit.marker_phase_a_stats import Sample, evaluate
from audit.marker_phase_b_f234 import adapt, select
from gambling_research.features.f4_session_fit import _digest


def _single(definition, *rules):
    marker_id = definition["marker_id"]
    return select({marker_id: definition}, {marker_id: {}}, {marker_id: rules})[marker_id]


def test_f2_keeps_signed_equal_account_tail_and_rejects_a_failed_stability_screen():
    definition = {
        "marker_id": "F2-B3.transition.NORMALIZED_STAKE_FORECAST_ERROR_DISPERSION_DECREASE.real.min1runs",
        "concept_id": "NORMALIZED_STAKE_FORECAST_ERROR_DISPERSION_DECREASE",
        "family": "F2", "representation": "F2-B3", "scope": "transition",
        "funding": "REAL", "direction": "lower", "conditioning": "negative",
    }
    chosen = {"class": "population", "weighting": "account", "percentile": 10, "operator": "<",
              "conditioning": "negative", "threshold": -0.25, "stability": {"flags": []}}
    observation = chosen | {"weighting": "observation", "threshold": -0.46}
    fixed = {"class": "fixed", "threshold": -0.25, "operator": "<="}
    result = _single(definition, observation, fixed, chosen)
    assert result["disposition"] == "PRIMARY_PILOT"
    assert result["rule"] is chosen
    assert result["definition_updates"]["characteristic"] == "FC_LocalSimple_mean3_stde"
    assert result["definition_updates"]["segmentation"] == "game-aware-v1"
    assert result["definition_updates"]["aggregation"] == "sqrt_count"
    assert evaluate(np.array([-0.26, -0.25, 0.0, 0.26, np.nan]), result["rule"]).tolist() == [1, 0, 0, 0, -1]
    flagged = chosen | {"stability": {"flags": ["fewer_than_eight_usable_subsamples"]}}
    assert _single(definition, observation, fixed, flagged)["disposition"] == "DEFERRED"
    assert _single(definition | {"funding": "MIXED"}, observation, fixed, chosen)["disposition"] == "UNSUPPORTED"


def test_f3_only_base_named_motif_indicators_are_primary():
    marker_id = "F3-B1.transition.MOTIF_APPEARANCE.bonus.p001.min1starts"
    definition = {"marker_id": marker_id, "family": "F3",
                  "motif": {"id": "p001", "tokens": ["ROUND_LOSS_BONUS", "ROUND_WIN_BONUS"]},
                  "equivalent_in_pilot_to": None}
    rule = {"class": "fixed", "operator": "==", "threshold": 1}
    assert _single(definition, rule)["disposition"] == "PRIMARY_PILOT"
    assert _single(definition | {"equivalent_in_pilot_to": marker_id}, rule)["disposition"] == "ALIAS"
    sensitivity = definition | {"marker_id": marker_id.replace("min1starts", "min5starts")}
    assert _single(sensitivity, rule)["disposition"] == "SENSITIVITY"
    unsupported = {"marker_id": "F3.state.GAME_SWITCH.na", "family": "F3",
                   "null_conditions": "A unary game-switch motif is unavailable."}
    assert _single(unsupported)["disposition"] == "UNSUPPORTED"


@pytest.fixture
def frozen_inputs():
    sessions = pd.MultiIndex.from_tuples(
        [("p", "a"), ("p", "b"), ("p", "c"), ("q", "a")], names=["player_id", "session_id"],
    )
    transitions = pd.MultiIndex.from_tuples(
        [("p", "t1"), ("p", "t2")], names=["player_id", "transition_id"],
    )
    model = {"selected_states": 2, "state_order": "lexicographic", "hmm": {"means": [[-1, 0, 0], [1, 0, 0]]}}
    digest = _digest(model)
    occupancy = "f4__state_2_occupancy"
    return {
        "common": {
            "session_links": pd.DataFrame(
                {"from_session_id": ["a", "b"], "to_session_id": ["b", "c"]}, index=transitions,
            ),
        },
        "F4-A1": {
            "manifest": {"fitted_artifact_dependencies": {"frozen_model": digest}},
            "documents": {"frozen_models.json": model},
            "state": pd.DataFrame({occupancy: [0.75, 0.85, 0.95, 0.60],
                                   "f4__switch_rate": [0.10, 0.00, 0.20, 0.10]}, index=sessions),
            "transition": pd.DataFrame({f"{occupancy}_change": [0.10, 0.10]}, index=transitions),
            "state_coverage": pd.DataFrame({
                "eligible_rounds": [100, 101, 100, 90], "modeled_rounds": [50, 51, 49, 50],
                "real_eligible_rounds": [100, 101, 100, 90], "bonus_eligible_rounds": 0, "mixed_eligible_rounds": 0,
                "real_modeled_rounds": [50, 51, 49, 50], "bonus_modeled_rounds": 0, "mixed_modeled_rounds": 0,
                "within_fragment_edges": [48, 50, 48, 0], "scoreable": True, "frozen_model_sha256": digest,
            }, index=sessions),
            "transition_coverage": pd.DataFrame({
                f"{occupancy}_endpoints": [3, 3],
                "origin_modeled_rounds": [50, 51], "destination_modeled_rounds": [51, 49],
                "origin_within_fragment_edges": [48, 50], "destination_within_fragment_edges": [50, 48],
                "scoreable": True, "frozen_model_sha256": digest,
            }, index=transitions),
        },
    }


def _base_marker(inputs, scope, state_number):
    definition, values = _f4_hypothesis(
        inputs, "F4-A1", _model_identity(inputs["F4-A1"]), scope, state_number=state_number,
    )
    return Marker(definition, values, {})


def _adapted(marker, inputs, selection):
    definition = marker.definition | selection["definition_updates"]
    return adapt(
        marker.definition["marker_id"], Marker(definition, marker.values, marker.supporting),
        SimpleNamespace(inputs=inputs), selection["rule"],
    )


def test_f4_strong_occupancy_uses_inclusive_cutoffs_and_independent_endpoint_floors(frozen_inputs):
    for scope, threshold, expected in (("state", 0.75, [1, 1, -1, 0]), ("transition", 0.10, [1, -1])):
        original = _base_marker(frozen_inputs, scope, 2)
        old_rule = {"class": "fixed", "threshold": threshold, "operator": ">="}
        reviewed = _single(original.definition, old_rule)
        assert reviewed["disposition"] == "SENSITIVITY"
        selected = reviewed["additional"][0]
        assert selected["disposition"] == "PRIMARY_PILOT"
        assert not selected["phase_a_counts_comparable"]
        marker = _adapted(original, frozen_inputs, selected)
        assert evaluate(Sample.from_series(marker.values).values, selected["rule"]).tolist() == expected
        assert marker.definition["frozen_model_sha256"] == original.definition["frozen_model_sha256"]
        assert marker.supporting["null_reasons"]["insufficient_model_coverage"].any()


def test_f4_switching_edge_comparisons_are_deferred_and_require_positive_edges(frozen_inputs):
    original = _base_marker(frozen_inputs, "state", None)
    reviewed = _single(original.definition, {"class": "fixed", "threshold": 0.10, "operator": ">="})
    for selected in reviewed["additional"]:
        assert selected["disposition"] == "DEFERRED"
        marker = _adapted(original, frozen_inputs, selected)
        assert evaluate(Sample.from_series(marker.values).values, selected["rule"]).tolist() == [1, 0, -1, -1]
    frozen_inputs["F4-A1"]["state_coverage"]["within_fragment_edges"] = [48, 50, 48, 2]
    with pytest.raises(ValueError, match="decoded-edge minimum"):
        _adapted(original, frozen_inputs, reviewed["additional"][1])


def test_f4_strong_support_rejects_a_different_model_identity(frozen_inputs):
    original = _base_marker(frozen_inputs, "state", 2)
    chosen = _single(original.definition, {"class": "fixed", "threshold": 0.75, "operator": ">="})["additional"][0]
    family = frozen_inputs["F4-A1"]
    family["state_coverage"]["frozen_model_sha256"] = "unexpected model"
    with pytest.raises(ValueError, match="authenticated frozen model identity"):
        _adapted(original, frozen_inputs, chosen)
