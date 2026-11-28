"""Focused tests of the F0 pilot's admission and aggregate reporting."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

pa = pytest.importorskip("pyarrow")

from audit import f0_session_pilot as pilot
from gambling_research.features.aggregated import extract
from gambling_research.features.f0_legacy_mapping import legacy_mapping
from gambling_research.features.f0_readiness import _distribution, _redundancy
from test_activity_topology import prepared, round_at


def test_maps_every_legacy_baseline_column():
    legacy = extract(prepared([round_at(0)]), 60, ("REAL", "BONUS", "MIXED"))
    dictionary = {"features": {f"baseline__{key}": {} for key in legacy}}
    artifact = legacy_mapping(dictionary, "0" * 64, pilot.STATE_FEATURES, pilot.STATE_COVERAGE_FIELDS)

    assert artifact["legacy_feature_count"] == 63
    assert artifact["disposition_counts"] == {"adapted_to_activity_session_scope": 44,
                                             "moved_to_diagnostics": 8, "removed": 11}
    reservation = artifact["definitions"]["baseline__account_withdrawal_reserved_amount"]
    assert (reservation["destination_table"], reservation["destination_feature"]) == (
        "state_coverage", "withdrawal_reserved_amount_eur")


def _memberships(common_split="train", locked_split="train"):
    membership = {"player_id": "pilot-a", "split": common_split, "split_version": "synthetic-v1"}
    common = SimpleNamespace(manifest={"scope": {"kind": "training_only_pilot"}}, tables={
        "players": pa.table({"player_id": ["pilot-a"]}), "splits": pa.Table.from_pylist([membership]),
    })
    locked = SimpleNamespace(rows={"pilot-a": membership | {"split": locked_split}})
    return common, locked


@pytest.mark.parametrize(("common_split", "locked_split"), [
    ("validation", "validation"), ("internal_test", "internal_test"), ("train", "validation"),
])
def test_training_only_membership_rejects_nontraining_before_source_admission(common_split, locked_split):
    common, locked = _memberships(common_split, locked_split)

    with pytest.raises(ValueError, match="locked Training"):
        pilot._validate_training_membership(common, locked, ["pilot-a"])


def test_training_membership_requires_exact_roster_order():
    common, locked = _memberships()
    pilot._validate_training_membership(common, locked, ["pilot-a"])

    with pytest.raises(ValueError, match="roster"):
        pilot._validate_training_membership(common, locked, ["different-account"])


def test_state_distribution_preserves_published_zero_and_null_counts():
    values = [None, Decimal("0.00"), Decimal("2.00"), Decimal("4.00")]

    result = _distribution(values)

    assert (result["available"], result["null"], result["zero"], result["distinct"]) == (3, 1, 1, 3)
    assert result["mean"] == result["std_sample"] == result["median"] == 2.0
    assert result["p25"] == 1.0
    assert result["p75"] == 3.0
    assert result["p95"] == pytest.approx(3.8)


def test_redundancy_uses_pairwise_availability_and_reports_exact_near_duplicates():
    observed = list(range(100))
    redundant = observed[:-1] + [100]
    result = _redundancy({"base": observed, "similar": redundant, "constant": [2] * 100})

    assert len(result) == 1
    assert result[0]["paired"] == 100
    assert result[0]["pearson_r"] > 0.99
    assert result[0]["near_identical"] is True
    assert result[0]["numerically_equal_fraction"] == 0.99
