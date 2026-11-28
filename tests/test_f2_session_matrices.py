"""Manual expectations for state, transition and diagnostic contracts."""

import json
import sys

import pytest

from gambling_research.features.f2_session_matrices import VARIANTS, build_matrices, table_specs
from gambling_research.features.f2_session_readiness import analyze_variants
from gambling_research.features.time_series import CHARACTERISTICS


PLAYER = "0" * 64
SECOND_PLAYER = "9" * 64
SESSIONS = [str(index) * 64 for index in range(1, 9)]
FIRST, SECOND, THIRD = tuple(CHARACTERISTICS)[:3]
STAKE = f"REAL_stake__{FIRST}"
STAKE_SECOND = f"REAL_stake__{SECOND}"
STAKE_THIRD = f"REAL_stake__{THIRD}"
PACE = f"REAL_inter_round_seconds__{FIRST}"


def _session(id_, player=PLAYER, *, financial_only=False):
    return {"player_id": player, "session_id": SESSIONS[id_], "financial_only": financial_only}


def _link(id_, *, eligible=True, player=PLAYER):
    return {"player_id": player, "transition_id": chr(97 + id_) * 64,
            "from_session_id": SESSIONS[id_], "to_session_id": SESSIONS[id_ + 1],
            "structurally_eligible": eligible}


def _run(id_, number, count, value=None, *, funding="REAL", signal="stake", policies=("A", "B"),
         status="evaluated", player=PLAYER, **overrides):
    estimates = dict.fromkeys(CHARACTERISTICS) | {FIRST: value} | overrides
    return {"player_id": player, "session_id": SESSIONS[id_], "run_id": str(number), "block_id": str(number),
            "funding_source": funding, "signal": signal, "policies": list(policies),
            "status": status, "finite_samples": count} | estimates


def test_all_three_medians_and_characteristic_specific_nulls():
    runs = [_run(0, 0, 24, 0), _run(0, 1, 24, 10), _run(0, 2, 24, 20),
            _run(0, 3, 100, 30, **{SECOND: 0.0}), _run(0, 4, 30, 6, funding="BONUS")]
    for method, expected in (("unweighted", 15), ("sample_count", 30), ("sqrt_count", 20)):
        matrix = build_matrices([_session(0)], [], runs, "A", method)
        row = matrix.tables["states"].to_pylist()[0]
        counts = matrix.tables["state_coverage"].to_pylist()[0]
        assert row[STAKE] == expected
        assert row[STAKE_SECOND] == 0
        assert row[STAKE_THIRD] is None
        assert row[f"BONUS_stake__{FIRST}"] == 6
        assert row[f"MIXED_stake__{FIRST}"] is None
        assert counts[f"contributing_runs__{STAKE}"] == 4
        assert counts[f"contributing_runs__{STAKE_SECOND}"] == 1
        assert counts[f"contributing_runs__{STAKE_THIRD}"] == 0
        assert counts["available_characteristics"] == 3
        assert matrix.tables["states"].num_columns == 332
        assert matrix.tables["transitions"].num_columns == 332


def test_signed_transition_and_endpoint_codes_on_common_order():
    largest = sys.float_info.max
    runs = [_run(0, 0, 24, 2, **{SECOND: 0, THIRD: largest}),
            _run(1, 1, 24, 1, **{SECOND: 0, THIRD: -largest}),
            _run(3, 2, 24, 1), _run(5, 3, 24, 2, player=SECOND_PLAYER)]
    sessions = [_session(0), _session(1), _session(2, financial_only=True), _session(3), _session(4),
                _session(5, player=SECOND_PLAYER)]
    links = [_link(0), _link(1), _link(2), _link(3, eligible=False)]
    matrix = build_matrices(sessions, links, runs, "A", "unweighted")
    tables = matrix.tables
    assert tables["transitions"][f"abs_change__{STAKE}"].to_pylist() == [-1, None, None]
    assert tables["transitions"][f"abs_change__{STAKE_SECOND}"].to_pylist() == [0, None, None]
    assert tables["transitions"][f"abs_change__{STAKE_THIRD}"].to_pylist() == [None, None, None]
    coverage = tables["transition_coverage"]
    assert coverage[f"availability__{STAKE}"].to_pylist() == [3, 1, 2]
    assert coverage[f"availability__{STAKE_THIRD}"].to_pylist() == [4, 1, 0]
    assert coverage["available_characteristics"].to_pylist() == [2, 0, 0]
    assert tables["states"]["session_id"].to_pylist() == SESSIONS[:6]
    assert tables["transitions"]["transition_id"].to_pylist() == [link["transition_id"] for link in links[:3]]
    assert tables["state_coverage"]["financial_only"].to_pylist() == [False, False, True, False, False, False]

    with pytest.raises(KeyError):
        build_matrices(sessions, [_link(4)], runs, "A", "unweighted")


def test_comparison_and_coverage_reconcile_without_identifiers():
    runs = [
        _run(0, 0, 24, 0),
        _run(0, 1, 24, 10, policies=("A",)),
        _run(0, 2, 100, 20, policies=("A",)),
        _run(0, 3, 8, policies=("B",), status="short"),
        _run(0, 4, 24, policies=("B",), status="constant"),
        _run(1, 5, 24, 1, policies=("A",)),
        _run(0, 6, 24, 3, signal="inter_round_seconds"),
        _run(1, 7, 24, 8, signal="inter_round_seconds"),
    ]
    sessions = [_session(0), _session(1)]
    links = [_link(0)]
    matrices = {label: build_matrices(sessions, links, runs, policy, method)
                for label, (policy, method) in VARIANTS.items()}
    block_rows = [
        {"player_id": PLAYER, "session_id": SESSIONS[0], "block_id": "block",
         "funding_source": "REAL", "signal": signal, "policy": policy,
         "observed_samples": 120, "missing_samples": 1, "undefined_samples": 1, "invalid_samples": 0,
         "sequences": 1 + int(policy == "B" and signal == "stake"),
         "game_boundaries": int(policy == "B" and signal == "stake")}
        for signal in ("stake", "inter_round_seconds") for policy in ("A", "B")
    ]
    result = analyze_variants(matrices, runs, block_rows)
    assert result["pace_invariance"]["same_values_and_coverage_for_all_three_weights"]
    group = result["structural_and_finite"]["B"]["groups"]["REAL_stake"]
    assert group["runs_at_least_length"] == {"8": 3, "24": 2, "40": 0, "48": 0, "79": 0}
    assert group["eligible_nonconstant_runs"] == group["constant_runs"] == group["short_runs"] == 1
    assert group["characteristics"][FIRST]["finite_estimates"] == 1
    assert group["additional_same_game_sequences"] == 1
    assert result["structural_and_finite"]["B"]["sessions_affected_by_extra_segmentation"] == 1

    compare = result["segmentation_sensitivity"]["A1_vs_B1"]
    assert compare["states"]["fields"][STAKE]["left_available_only"] == 1
    assert compare["states"]["fields"][PACE]["pearson_r"] == pytest.approx(1)
    assert compare["transitions"]["fields"][f"abs_change__{STAKE}"]["left_available_only"] == 1
    field = result["aggregation_sensitivity"]["A"]["A1_vs_A2"]["states"]["fields"][STAKE]
    assert field["jointly_available"] == field["paired_pearson_denominator"] == 2
    assert field["changed"] == 1
    assert field["absolute_difference"]["median"] == 5
    assert result["readiness"]["B1"]["states"]["fields"][STAKE]["available"] == 1
    assert result["readiness"]["B1"]["states"]["fields"][STAKE]["zero"] == 1
    assert result["readiness"]["B1"]["transitions"]["fields"][f"abs_change__{STAKE}"]["all_null"]
    encoded = json.dumps(result, allow_nan=False)
    assert PLAYER not in encoded
    assert all(key not in encoded for key in SESSIONS)


def test_dictionary_and_guard_for_pace_mismatch():
    a, b = table_specs("A", "unweighted"), table_specs("B", "sqrt_count")
    assert set(a["states"][1]) == set(b["states"][1])
    assert "extra boundaries" in b["states"][1][STAKE]["definition"]
    assert "extra boundaries" not in b["states"][1][PACE]["definition"]
    assert a["states"][1][STAKE]["aggregation"] == "unweighted"
    assert b["states"][1][STAKE]["aggregation"] == "sqrt_count"
    assert b["transitions"][1][f"abs_change__{STAKE}"]["state_feature"] == STAKE
    runs = [_run(0, 0, 24, 1, signal="inter_round_seconds", policies=("A",))]
    matrices = {label: build_matrices([_session(0)], [], runs, policy, method)
                for label, (policy, method) in VARIANTS.items()}
    with pytest.raises(ValueError, match="different pace diagnostics"):
        analyze_variants(matrices, runs, [])
