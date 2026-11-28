"""Hand-derived checks for the Phase A calibration and evidence boundaries."""

import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from audit.behavioral_marker_phase_a import Marker, _persist_frozen, _relative_output, freeze, score
from audit.marker_phase_a_inputs import validate_partition, verify_files
from audit.marker_phase_a_stats import (
    Sample, candidate_rules, chronological_references, distributions, evaluate, existential,
    pair_metrics, quantiles, relative_change, threshold_rates,
)


def test_existential_presence_and_absence_have_different_evidence_requirements():
    assert existential(confirmed=True, resolved=False, opportunity=True) == 1
    assert existential(confirmed=False, resolved=True, opportunity=True) == 0
    assert existential(confirmed=False, resolved=False, opportunity=True) is None
    assert existential(confirmed=False, resolved=True, opportunity=False) is None


def test_zero_reference_signed_changes_and_strict_inclusive_comparisons():
    assert np.isnan(relative_change(10, 0))
    assert np.isnan(relative_change(10, np.nan))
    assert relative_change(6, 8) == -0.25
    values = np.array([-0.30, -0.25, 0.0, 0.25, 0.30, np.nan])
    assert evaluate(values, {"threshold": -0.25, "operator": "<="}).tolist() == [1, 1, 0, 0, 0, -1]
    assert evaluate(values, {"threshold": 0.25, "operator": ">"}).tolist() == [0, 0, 0, 0, 1, -1]


def test_equal_account_empirical_cdf_includes_ties_and_weights_accounts_with_finite_values_only():
    sample = Sample(np.array([0., 0., 2., 5.]), np.array(["a", "a", "a", "b"]))
    assert quantiles(sample, (50, 75)) == {
        "observation": {"50": 1.0, "75": 2.75}, "account": {"50": 2.0, "75": 5.0}
    }
    conditional = sample.conditioning("positive")
    assert quantiles(conditional, (50,)) == {"observation": {"50": 3.5}, "account": {"50": 2.0}}


def test_zero_inflation_and_all_null_rows_stay_distinct():
    sample = Sample(np.array([0., 0., 0., 0., 8., -2., np.nan]), np.array(list("abcdefg")))
    report = distributions(sample)
    assert report["structure"] == {
        "total": 7, "finite": 6, "zeros": 4, "positive": 1, "negative": 1, "null": 1,
        "unique_finite": 3, "constant": False, "all_null": False, "contributing_accounts": 6,
        "represented_accounts": 7,
    }
    assert report["slices"]["nonzero"]["quantiles"]["observation"]["50"] == 3
    assert report["slices"]["negative"]["quantiles"]["account"]["50"] == -2
    assert report["slices"]["positive"]["observations"] == 1
    rules = candidate_rules({"marker_id": "example", "direction": "upper", "calibrate": True}, report)
    assert any(rule["threshold"] == 0 for rule in rules)
    assert all(rule["operator"] == ">" for rule in rules if rule["threshold"] == 0)
    all_null = distributions(Sample(np.array([np.nan]), np.array(["a"])))
    assert all_null["structure"]["all_null"] and all_null["slices"]["all"]["quantiles"]["account"]["99"] is None


def test_pair_readiness_excludes_partially_observed_rows():
    left = np.array([1, 1, 0, 0, 1, -1])
    right = np.array([1, 0, 1, 0, -1, 1])
    pair = pair_metrics(left, right)
    assert pair["jointly_evaluable"] == 4
    assert pair["both_positive"] == 1
    assert pair["joint_positive_prevalence"] == 0.25
    assert pair["positive_jaccard"] == pytest.approx(1 / 3)
    assert pair["binary_agreement"] == 0.5 and pair["phi"] == 0


def test_partition_rejects_heldout_permuted_and_unassigned_accounts():
    records = [{"player_id": "a", "f3_partition": "discovery"},
               {"player_id": "b", "f3_partition": "application"}]
    locked = SimpleNamespace(rows={"a": {"split": "train"}, "b": {"split": "train"}})
    assert validate_partition(records, ["a", "b"], locked) == {"discovery": {"a"}, "application": {"b"}}
    with pytest.raises(ValueError, match="ordered Training roster"):
        validate_partition(records[::-1], ["a", "b"], locked)
    with pytest.raises(ValueError, match="Invalid discovery/application"):
        validate_partition(records[:1] + [records[1] | {"f3_partition": "external"}], ["a", "b"], locked)
    locked.rows["b"]["split"] = "test"
    with pytest.raises(ValueError, match="outside locked Training"):
        validate_partition(records, ["a", "b"], locked)


def test_frozen_discovery_rules_are_persisted_before_application_scores(tmp_path):
    index = pd.MultiIndex.from_tuples([("d1", "s1"), ("d2", "s2"), ("a1", "s3")],
                                      names=("player_id", "session_id"))
    values = pd.Series([1., 3., 100.], index=index)
    pilot = SimpleNamespace(
        discovery=frozenset({"d1", "d2"}), application=frozenset({"a1"}), subsamples=(),
        provenance={"partitions": [2, 1]},
    )
    record = {"marker_id": "duration", "direction": "upper", "calibrate": True, "units": "seconds",
              "opportunity": "", "minimum_evidence": "", "positive_rule": "",
              "negative_rule": "", "null_conditions": ""}
    marker = Marker(record, values, {"null_reasons": {}, "support_evidence": {}})
    frozen, distributions_before = freeze({"duration": marker}, pilot, {"example": "abc"})
    persisted, fingerprint = _persist_frozen(tmp_path, frozen)
    candidate = "duration/all-observation-p50-strict"
    _, first, _ = score({"duration": marker}, pilot, persisted, distributions_before)
    assert first[candidate]["threshold"] == 2
    assert first[candidate]["application"]["positive"] == 1

    values.iloc[2] = -30
    regenerated, _ = freeze({"duration": marker}, pilot, {"example": "abc"})
    assert regenerated == frozen
    _, moved, _ = score({"duration": marker}, pilot, persisted, distributions_before)
    assert moved[candidate]["threshold"] == 2
    assert moved[candidate]["application"]["negative"] == 1
    assert _persist_frozen(tmp_path, regenerated)[1] == fingerprint
    changed = json.loads((tmp_path / "frozen_candidates.json").read_text())
    changed["version"] = "changed"
    with pytest.raises(ValueError, match="Existing freeze differs"):
        _persist_frozen(tmp_path, changed)


def test_personal_reference_uses_completed_same_account_sessions_and_is_append_invariant():
    index = pd.MultiIndex.from_tuples([("p", "s3"), ("p", "s1"), ("q", "q1"), ("p", "s2")],
                                      names=("player_id", "session_id"))
    positions = pd.DataFrame({"first_event_position": [20, 0, 0, 10],
                              "last_event_position": [24, 4, 4, 14]}, index=index)
    values = pd.Series([12., 2., 100., 6.], index=index)
    result = chronological_references(values, positions, minima=(2,))
    assert result.at[("p", "s3"), "prior_count"] == 2
    assert result.at[("p", "s3"), "median"] == 4
    assert result.at[("p", "s3"), "delta"] == 8
    assert result.at[("p", "s3"), "relative"] == 2
    assert result.at[("q", "q1"), "prior_count"] == 0
    next_key = pd.MultiIndex.from_tuples([("p", "s4")], names=index.names)
    more = pd.concat([positions, pd.DataFrame({"first_event_position": [30], "last_event_position": [31]},
                                              index=next_key)])
    extended = chronological_references(pd.concat([values, pd.Series([-99.], index=next_key)]), more, minima=(2,))
    pd.testing.assert_frame_equal(result, extended.loc[index])
    with pytest.raises(ValueError, match="exact ordered common session keys"):
        chronological_references(values.iloc[::-1], positions)
    overlapping = positions.copy()
    overlapping.at[("p", "s3"), "first_event_position"] = 13
    with pytest.raises(ValueError, match="overlap in accepted source order"):
        chronological_references(values, overlapping)


def test_coverage_counts_missing_and_exact_zero_distinctly():
    sample = Sample(np.array([0., 1., 1., np.nan]), np.array(["p", "p", "q", "r"]))
    result = threshold_rates(sample, {"threshold": 0, "operator": ">"})
    assert (result["positive"], result["negative"], result["unresolved"]) == (2, 1, 1)
    assert result["positive_prevalence"] == pytest.approx(2 / 3)
    assert result["equal_account_positive_prevalence"] == 0.75
    assert result["evaluable_accounts"] == 2 and result["unresolved_accounts"] == 1


def test_output_refuses_raw_directory_and_checks_protected_link_identity(tmp_path):
    from hashlib import sha256
    from audit.marker_phase_a_inputs import ROOT

    with pytest.raises(ValueError, match="ignored session_common"):
        _relative_output(ROOT / "data" / "raw" / "markers")
    original = tmp_path / "source"
    original.write_bytes(b"source")
    active = tmp_path / "active"
    active.symlink_to("source")
    inventory = {original: sha256(b"source").hexdigest(), active: "source"}
    verify_files(inventory)
    active.unlink()
    active.symlink_to(original)
    with pytest.raises(ValueError, match="Protected research dependency changed"):
        verify_files(inventory)


def test_exclusivity_applies_to_one_signed_contrast_and_the_same_motif_only():
    from audit.behavioral_marker_phase_a import _exclusive_pair_identity, _pair_readiness

    def marker(concept, direction):
        definition = {"concept_id": concept, "direction": direction, "marker_id": f"r.scope.{concept}.real"}
        group, polarity = _exclusive_pair_identity(definition)
        return definition | {"exclusive_group": group, "exclusive_polarity": polarity}

    left, right = marker("PACE_INCREASE", "upper"), marker("PACE_DECREASE", "lower")
    assert _pair_readiness(left, right, np.array([1, 0]), np.array([0, 1]))["declared_mutually_exclusive"]
    appearance = marker("MOTIF_APPEARANCE", "binary")
    disappearance = marker("MOTIF_DISAPPEARANCE", "binary")
    with pytest.raises(ValueError, match="simultaneously positive"):
        _pair_readiness(appearance, disappearance, np.array([1]), np.array([1]))
    state_increase = marker("SAME_GAME_STAKE_INCREASE", "binary")
    state_decrease = marker("SAME_GAME_STAKE_DECREASE", "binary")
    assert not _pair_readiness(state_increase, state_decrease, np.array([1]), np.array([1]))[
        "declared_mutually_exclusive"
    ]


def test_lower_zero_remains_a_meaningful_boundary_for_disjoint_games():
    sample = Sample(np.array([0., 0., 0.5, 1.]), np.array(list("abcd")))
    definition = {"marker_id": "jaccard", "direction": "lower", "calibrate": True}
    rules = candidate_rules(definition, distributions(sample))
    inclusive = next(rule for rule in rules if rule["threshold"] == 0 and rule["operator"] == "<=")
    assert evaluate(sample.values, inclusive).tolist() == [1, 1, 0, 0]
