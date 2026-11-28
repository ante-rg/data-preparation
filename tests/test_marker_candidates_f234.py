"""Independent synthetic checks for published sequence marker semantics."""

import numpy as np
import pandas as pd
import pytest

from audit.marker_candidates_f234 import (
    _PNN,
    _RESIDUAL,
    _f2_hypothesis,
    _f3_motif,
    _f4_hypothesis,
    _model_identity,
)
from gambling_research.features.f4_session_fit import _digest


@pytest.fixture
def common():
    state = pd.MultiIndex.from_tuples(
        [("p", "s1"), ("p", "s2"), ("p", "s3"), ("q", "s1"), ("q", "s2")],
        names=("player_id", "session_id"),
    )
    transition = pd.MultiIndex.from_tuples(
        [("p", "t1"), ("p", "t2"), ("q", "t1"), ("q", "barred")],
        names=("player_id", "transition_id"),
    )
    return {
        "sessions": pd.DataFrame(
            {"eligible_round_count": [20, 60, 0, 80, 16], "real_round_count": [20, 40, 0, 0, 0],
             "bonus_round_count": [0, 20, 0, 80, 16], "mixed_round_count": [0, 0, 0, 0, 0]},
            index=state,
        ),
        "session_links": pd.DataFrame(
            {"from_session_id": ["s1", "s2", "s1", "s1"], "to_session_id": ["s2", "s3", "s2", "s2"],
             "structurally_eligible": [True, True, True, False]},
            index=transition,
        ),
    }


def test_f2_runs_and_funding_isolation_use_the_frozen_normalized_statistic(common):
    index = common["sessions"].index
    col = "REAL_stake_change__MD_pNN_pnn40"
    data = {
        "common": common,
        "F2-A2": {
            "manifest": {"configuration": {"aggregation": "sample_count", "segmentation": "game-independent-v1"}},
            "state": pd.DataFrame({col: pd.array([0.88, 0.90, pd.NA, pd.NA, pd.NA], dtype="Float64")}, index=index),
            "state_coverage": pd.DataFrame({f"contributing_runs__{col}": [1, 2, 0, 0, 0]}, index=index),
        },
    }
    summary, result = _f2_hypothesis(data, "F2-A2", _PNN, "REAL", "state")
    strict, sensitivity = _f2_hypothesis(data, "F2-A2", _PNN, "REAL", "state", minimum_runs=2)
    assert result.iloc[:2].tolist() == [0.88, 0.90]
    assert result.iloc[2:].isna().all()
    assert sensitivity.iloc[1] == 0.90
    assert sensitivity.notna().sum() == 1
    assert strict["null_reasons"]["insufficient_scoreable_runs"].tolist() == [True, False, False, False, False]
    assert summary["null_reasons"]["no_structural_opportunity"].tolist() == [False, False, True, False, False]
    assert summary["null_reasons"]["incompatible_funding"].tolist() == [False, False, False, True, True]
    assert "count(|z[i] − z[i−1]| > 0.04) / (n−1)" in summary["formula"]
    assert summary["units"] == "fraction"


def test_f2_signed_shift_uses_both_common_endpoints_and_signed_publication(common):
    col = "BONUS_stake__FC_LocalSimple_mean3_stde"
    links = common["session_links"].index[:3]
    data = {
        "common": common,
        "F2-B3": {
            "manifest": {"configuration": {"aggregation": "sqrt_count", "segmentation": "game-aware-v1"}},
            "state_coverage": pd.DataFrame({f"contributing_runs__{col}": [0, 1, 0, 1, 2]},
                                           index=common["sessions"].index),
            "transition": pd.DataFrame({f"abs_change__{col}": [np.nan, np.nan, -0.25]}, index=links),
            "transition_coverage": pd.DataFrame({f"availability__{col}": [2, 1, 3]}, index=links),
        },
    }
    definition, result = _f2_hypothesis(data, "F2-B3", _RESIDUAL, "BONUS", "transition", direction="lower")
    assert result.iloc[:2].isna().all()
    assert result.iloc[2] == -0.25
    assert definition["fixed"][0] == {"threshold": -0.25, "operator": "<=", "class": "fixed"}
    assert definition["conditioning"] == "negative"
    _, supported = _f2_hypothesis(data, "F2-B3", _RESIDUAL, "BONUS", "transition", minimum_runs=2)
    assert supported.isna().all()
    data["F2-B3"]["transition"] = data["F2-B3"]["transition"].iloc[::-1]
    with pytest.raises(ValueError, match="keys"):
        _f2_hypothesis(data, "F2-B3", _RESIDUAL, "BONUS", "transition")


def _motif_frames(common):
    state_index = common["sessions"].index
    links = common["session_links"].index[:3]
    return {
        "state": pd.DataFrame({"p001_presence": [0, 1, np.nan, 1, 0]}, index=state_index),
        "state_coverage": pd.DataFrame({
            "p001_structural_starts": [1, 8, 1, 4, 6],
            "p001_unresolved_starts": [0, 1, 1, 0, 0],
            "p001_count_is_lower_bound": [False, True, False, False, False],
        }, index=state_index),
        "transition": pd.DataFrame(
            {"p001_appearance": [1, np.nan, 0], "p001_disappearance": [0, np.nan, 1]}, index=links,
        ),
        "transition_coverage": pd.DataFrame({
            "p001_presence_endpoints": [3, 1, 3],
            "p001_origin_unresolved_starts": [0, 1, 0],
            "p001_destination_unresolved_starts": [1, 1, 0],
            "p001_count_lower_bound_endpoints": [2, 1, 0],
        }, index=links),
        "manifest": {
            "configuration": {
                "matching": "contiguous", "token_policy": "primary", "vocabulary_selection": "global",
            },
            "artifacts_sha256": {"vocabulary.json": "published-vocabulary"},
            "fitted_artifact_dependencies": {"frozen_vocabularies": "frozen-vocabularies"},
        },
    }


def test_f3_confirmed_match_survives_unresolved_starts_and_transition_requires_both(common):
    motif = {"id": "p001", "tokens": ["ROUND_LOSS_BONUS", "ROUND_WIN_BONUS"],
             "modifier": "WIN_SIGNIFICANT", "modifier_position": 1}
    data = {"common": common, "F3-B1": _motif_frames(common)}
    args = (data, "F3-B1", motif, "BONUS_LOSS_THEN_TENFOLD_WIN", "BONUS", "BIG_WIN")
    intrinsic, values = _f3_motif(*args, "presence")
    assert values.iloc[[0, 1, 3, 4]].tolist() == [0, 1, 1, 0]
    assert np.isnan(values.iloc[2])
    assert intrinsic["support_evidence"]["motif_count_lower_bound"].iloc[1]
    assert intrinsic["null_reasons"]["unresolved_modifier_evidence"].iloc[2]
    assert "at least 10 times" in intrinsic["formula"]
    extra, values = _f3_motif(*args, "presence", minimum_starts=5)
    assert values.notna().tolist() == [False, True, False, False, True]
    assert extra["null_reasons"]["insufficient_observations"].iloc[3]
    for metric, expected in [("appearance", [1, 0]), ("disappearance", [0, 1])]:
        change, values = _f3_motif(*args, metric)
        assert values.iloc[[0, 2]].tolist() == expected
        assert np.isnan(values.iloc[1])
        assert change["vocabulary_sha256"] == intrinsic["vocabulary_sha256"]


def test_f3_zero_without_opportunity_is_rejected(common):
    motif = {"id": "p001", "tokens": ["ROUND_LOSS_BONUS", "ROUND_LOSS_BONUS"],
             "modifier": None, "modifier_position": None}
    data = {"common": common, "F3-B1": _motif_frames(common)}
    data["F3-B1"]["state_coverage"].iloc[0, 0] = 0
    with pytest.raises(ValueError, match="structural opportunities"):
        _f3_motif(data, "F3-B1", motif, "TWO_BONUS_LOSSES", "BONUS", "LOSS_STREAK", "presence")


def _model_frames(common):
    state_index = common["sessions"].index
    links = common["session_links"].index[:3]
    model = {"selected_states": 2, "state_order": "lexicographic", "hmm": {"means": [[-1, 0, 0], [1, 0, 0]]}}
    digest = _digest(model)
    col = "f4__state_2_occupancy"
    return {
        "manifest": {"fitted_artifact_dependencies": {"frozen_model": digest}},
        "documents": {"frozen_models.json": model},
        "state": pd.DataFrame({col: [0.25, 0.75, np.nan, 0.9, 0.0]}, index=state_index),
        "state_coverage": pd.DataFrame({
            "eligible_rounds": [20, 60, 0, 80, 16], "real_eligible_rounds": [20, 40, 0, 0, 0],
            "bonus_eligible_rounds": [0, 20, 0, 80, 16], "mixed_eligible_rounds": [0] * 5,
            "modeled_rounds": [5, 40, 0, 60, 5], "within_fragment_edges": [4, 38, 0, 59, 4],
            "real_modeled_rounds": [5, 30, 0, 0, 0],
            "bonus_modeled_rounds": [0, 10, 0, 60, 5], "mixed_modeled_rounds": [0] * 5,
            "scoreable": [True, True, False, True, True], "frozen_model_sha256": [digest] * 5,
        }, index=state_index),
        "transition": pd.DataFrame({f"{col}_change": [0.50, np.nan, -0.90]}, index=links),
        "transition_coverage": pd.DataFrame({
            f"{col}_endpoints": [3, 1, 3], "origin_modeled_rounds": [5, 40, 60],
            "destination_modeled_rounds": [40, 0, 5], "origin_within_fragment_edges": [4, 38, 59],
            "destination_within_fragment_edges": [38, 0, 4], "scoreable": [True, False, True],
            "frozen_model_sha256": [digest] * 3,
        }, index=links),
    }


def test_f4_funding_pure_and_modeled_coverage_filter_both_endpoints(common):
    data = {"common": common, "F4-A2": _model_frames(common)}
    model = _model_identity(data["F4-A2"])
    state, values = _f4_hypothesis(data, "F4-A2", model, "state", state_number=2)
    assert values.notna().tolist() == [True, True, False, True, True]
    assert values.iloc[-1] == 0
    assert state["support_evidence"]["multiple_modeled_funding_categories"].tolist() == [False, True, False, False, False]
    assert state["frozen_model_state"] == 2
    assert state["robust_scaled_emission_means"] == [1, 0, 0]
    _, real = _f4_hypothesis(data, "F4-A2", model, "state", state_number=2, funding="REAL")
    assert real.notna().tolist() == [True, False, False, False, False]
    link, bonus = _f4_hypothesis(data, "F4-A2", model, "transition", state_number=2, funding="BONUS", direction="lower")
    assert bonus.notna().tolist() == [False, False, True]
    assert bonus.iloc[2] == -0.90
    assert "percentage point" in link["units"]
    stronger, values = _f4_hypothesis(data, "F4-A2", model, "state", state_number=2, half_coverage=True)
    assert values.notna().tolist() == [False, True, False, True, False]
    assert stronger["fixed"][0]["class"] == "hybrid"


def test_f4_model_payload_and_endpoint_identity_are_both_required(common):
    family = _model_frames(common)
    family["transition_coverage"].iloc[0, -1] = "other-frozen-model"
    with pytest.raises(ValueError, match="same|identity"):
        _model_identity(family)
    family = _model_frames(common)
    family["documents"]["frozen_models.json"]["hmm"]["means"][1][0] = 2
    with pytest.raises(ValueError, match="authenticated"):
        _model_identity(family)


def test_f4_switching_requires_edges_and_preserves_evaluated_zero(common):
    family = _model_frames(common)
    family["state"]["f4__switch_rate"] = [0.0, 0.1, np.nan, 0.2, np.nan]
    family["state_coverage"]["within_fragment_edges"] = [4, 37, 0, 55, 0]
    data = {"common": common, "F4-A2": family}
    definition, values = _f4_hypothesis(data, "F4-A2", _model_identity(family), "state")
    assert values.notna().tolist() == [True, True, False, True, False]
    assert values.iloc[0] == 0.0
    assert definition["null_reasons"]["insufficient_model_coverage"].iloc[4]
