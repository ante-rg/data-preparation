"""Hand-derived gate and read-back cases for the scoped Phase B amendment."""

from copy import deepcopy
from types import SimpleNamespace

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from audit import behavioral_marker_review_amendment as amendment
from audit.behavioral_marker_phase_b import _scores
from gambling_research.features import marker_publication as publication
from gambling_research.features.f4_session_fit import _digest


def _approved_policy():
    return publication.read_json(amendment.POLICY)


def test_policy_rejects_tampered_support_and_repromotion():
    policy = _approved_policy()
    assert len(amendment._approved_promotions(policy)) == 15
    relaxed = deepcopy(policy)
    relaxed["promotions"]["F4"]["minimum_modeled_edges_each_endpoint"] = 1
    with pytest.raises(ValueError, match="directional rules"):
        amendment._approved_promotions(relaxed)
    relaxed = deepcopy(policy)
    relaxed["promotions"]["F1"]["minimum_shared_round_share_each_endpoint"] = 0.0
    with pytest.raises(ValueError, match="directional rules"):
        amendment._approved_promotions(relaxed)
    relaxed = deepcopy(policy)
    relaxed["demotions"].clear()
    with pytest.raises(ValueError, match="outside the approved"):
        amendment._approved_promotions(relaxed)


def test_f1_game_controlled_inclusive_directions_and_independent_endpoint_support():
    policy = _approved_policy()
    approved = amendment._approved_promotions(policy)
    funding = "REAL"
    policy["promotions"]["F1"]["funding"] = [funding]
    index = pd.MultiIndex.from_tuples(
        [("p", f"t{n}") for n in range(8)], names=["player_id", "transition_id"],
    )
    prefix = "REAL_game_link_"
    states = pd.DataFrame({
        f"{prefix}jaccard": [0.5] * 7 + [0.0],
        f"{prefix}controlled_relative_change": [0.25, -0.25, 0.30, -0.30, 0.40, 0.0, 0.2499, 0.35],
    }, index=index)
    coverage = pd.DataFrame({
        f"{prefix}origin_rounds": 100, f"{prefix}destination_rounds": 100,
        f"{prefix}shared_games": [1] * 7 + [0],
        f"{prefix}origin_shared_round_share": [0.50, 0.50, 0.49, 0.99, 0.75, 0.75, 0.75, 0.0],
        f"{prefix}destination_shared_round_share": [0.50, 0.50, 0.99, 0.49, 0.75, 0.75, 0.75, 0.0],
        f"{prefix}controlled_positive_origin_mean": [True] * 4 + [False, True, True, False],
    }, index=index)
    inputs = {"F1-GAME": {"transition": states, "transition_coverage": coverage}}
    pilot = SimpleNamespace(discovery={"p"}, application=set())
    observed = {}
    for definition, values in amendment._f1_descriptors(inputs, policy):
        score, _ = _scores(values, approved[definition["marker_id"]], pilot)
        observed[definition["concept_id"]] = score.tolist()
    assert observed == {
        "GAME_CONTROLLED_STAKE_INCREASE": [1, 0, -1, -1, -1, 0, 0, -1],
        "GAME_CONTROLLED_STAKE_DECREASE": [0, 1, -1, -1, -1, 0, 0, -1],
    }


def test_f4_switches_respect_state_and_both_link_endpoint_gates():
    policy = _approved_policy()
    approved = amendment._approved_promotions(policy)
    policy["promotions"]["F4"]["representations"] = ["F4-A1"]
    sessions = pd.MultiIndex.from_tuples(
        [("p", f"s{n}") for n in range(6)], names=["player_id", "session_id"],
    )
    links = pd.MultiIndex.from_tuples(
        [("p", f"t{n}") for n in range(5)], names=["player_id", "transition_id"],
    )
    model = {"selected_states": 2, "state_order": "lexicographic", "hmm": {"means": [[-1, 0, 0], [1, 0, 0]]}}
    model_id = _digest(model)
    inputs = {
        "common": {"session_links": pd.DataFrame({
            "from_session_id": [f"s{n}" for n in range(5)], "to_session_id": [f"s{n}" for n in range(1, 6)],
        }, index=links)},
        "F4-A1": {
            "manifest": {"fitted_artifact_dependencies": {"frozen_model": model_id}},
            "documents": {"frozen_models.json": model},
            "state": pd.DataFrame({"f4__switch_rate": [0.0, 0.10, 0.0, 0.10, 0.20, 0.10]}, index=sessions),
            "state_coverage": pd.DataFrame({
                "eligible_rounds": [100, 100, 90, 90, 103, 96], "modeled_rounds": [50, 50, 50, 50, 50, 48],
                "real_eligible_rounds": [100, 100, 90, 90, 103, 96],
                "real_modeled_rounds": [50, 50, 50, 50, 50, 48],
                "bonus_eligible_rounds": 0, "bonus_modeled_rounds": 0,
                "mixed_eligible_rounds": 0, "mixed_modeled_rounds": 0,
                # Edge values 3 and 4 isolate the acceptance gate from fragment construction.
                "within_fragment_edges": [4, 4, 4, 3, 46, 44], "scoreable": True,
                "frozen_model_sha256": model_id,
            }, index=sessions),
            "transition": pd.DataFrame({
                "f4__switch_rate_change": [0.10, -0.10, 0.10, 0.10, -0.10],
            }, index=links),
            "transition_coverage": pd.DataFrame({
                "f4__switch_rate_endpoints": [3] * 5, "scoreable": True, "frozen_model_sha256": model_id,
                "origin_modeled_rounds": [50] * 5, "destination_modeled_rounds": [50, 50, 50, 50, 48],
                "origin_within_fragment_edges": [4, 4, 4, 3, 46],
                "destination_within_fragment_edges": [4, 4, 3, 46, 44],
            }, index=links),
        },
    }
    pilot = SimpleNamespace(discovery={"p"}, application=set())
    observed = {}
    for definition, values in amendment._f4_descriptors(inputs, policy):
        assert definition["frozen_model_sha256"] == model_id
        score, _ = _scores(values, approved[definition["marker_id"]], pilot)
        observed[definition["concept_id"]] = score.tolist()
    assert observed == {
        "HIGH_STATE_SWITCHING": [0, 1, 0, -1, -1, -1],
        "STATE_SWITCHING_INCREASE": [1, 0, -1, -1, -1],
        "STATE_SWITCHING_DECREASE": [0, 1, -1, -1, -1],
    }


def test_grid_readback_preserves_old_columns_and_rejects_bad_status_or_key(tmp_path):
    keys = pa.table({"player_id": ["p", "p"], "session_id": ["s1", "s2"]})
    base = keys.append_column("inherited", pa.array([0, None], type=pa.int8()))
    source = {"keys": keys.column_names, "representation": "F4-A1", "scope": "state"}
    layout = source | {"markers": ["new"], "observations": len(keys),
                       "values_path": "values", "coverage_path": "coverage"}
    artifacts = {kind: tmp_path / f"{kind}.parquet" for kind in ("values", "coverage")}
    delta = keys.append_column("new", pa.array([1, None], type=pa.int8()))
    original_coverage = keys.append_column("inherited", pa.array([
        {"evaluability": "evaluated_absence", "null_reasons": [], "evidence": []},
        {"evaluability": "unresolved", "null_reasons": ["unseen"], "evidence": []},
    ], type=publication.STATUS))
    delta_coverage = keys.append_column("new", pa.array([
        {"evaluability": "present", "null_reasons": [], "evidence": []},
        {"evaluability": "unresolved", "null_reasons": ["insufficient_model_coverage"], "evidence": []},
    ], type=publication.STATUS))
    pq.write_table(delta, artifacts["values"])
    pq.write_table(delta_coverage, artifacts["coverage"])
    values, coverage = amendment._verified_grid(source, artifacts, layout, base, original_coverage)
    assert values["inherited"].equals(base["inherited"])
    assert values["new"].to_pylist() == [1, None]
    assert coverage["new"][1].as_py()["null_reasons"] == ["insufficient_model_coverage"]

    pq.write_table(delta_coverage.take([1, 0]), artifacts["coverage"])
    with pytest.raises(ValueError, match="not aligned"):
        amendment._verified_grid(source, artifacts, layout, base, original_coverage)
    wrong_status = keys.append_column("new", delta_coverage["new"].take([1, 0]))
    pq.write_table(wrong_status, artifacts["coverage"])
    with pytest.raises(ValueError, match="disagrees"):
        amendment._verified_grid(source, artifacts, layout, base, original_coverage)
