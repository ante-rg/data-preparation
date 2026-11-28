from dataclasses import dataclass, replace
from hashlib import sha256
import math
import sys

import pytest

pytest.importorskip("pyarrow")

from gambling_research.features import f2_session_cache as cache
from gambling_research.features.time_series import CHARACTERISTICS


BLOCK = {"player_id": "account", "session_id": "session", "block_id": "block", "funding_source": "REAL"}
SOURCE = sha256(b"synthetic admitted source").hexdigest()
RANGE = "SC_FluctAnal_2_rsrangefit_50_1_logi_prop_r1"
DFA = "SC_FluctAnal_2_dfa_50_1_2_logi_prop_r1"
AMI = "IN_AutoMutualInfoStats_40_gaussian_fmmi"
PERIODICITY = "PD_PeriodicityWang_th0_01"
EMBEDDING = "CO_Embed2_Dist_tau_d_expfit_meandiff"


@dataclass(frozen=True)
class SampleRun:
    policy: str
    signal: str
    first_position: int
    last_position: int
    first_source_order: int
    last_source_order: int
    predecessor_position: int | None
    values: tuple[float, ...]


def run(values, *, policy="A", signal="stake", first=5, predecessor=None):
    values = tuple(map(float, values))
    return SampleRun(policy, signal, first, first + len(values) - 1, first + 1, first + len(values), predecessor, values)


def test_run_identity_reuses_same_inputs_without_merging_different_semantics(monkeypatch):
    evaluations = []

    def estimate(values):
        evaluations.append(values)
        return [0.0] * 22

    monkeypatch.setattr(cache, "_catch22", estimate)
    collection = cache.RunCache()
    original = run(range(80), signal="stake_change", predecessor=4)
    same = replace(original, policy="B")
    shared = collection.add(BLOCK, same, source_sha256=SOURCE)
    assert collection.add(BLOCK, original, source_sha256=SOURCE) == shared

    altered = [
        collection.add(BLOCK, replace(same, predecessor_position=3), source_sha256=SOURCE),
        collection.add(BLOCK, replace(same, values=(0.5,) + same.values[1:]), source_sha256=SOURCE),
        collection.add(BLOCK, run(range(80), first=9, signal="stake_change", predecessor=8), source_sha256=SOURCE),
        collection.add(BLOCK, original, source_sha256=sha256(b"different source bytes").hexdigest()),
        collection.add(BLOCK | {"block_id": "other block"}, original, source_sha256=SOURCE),
    ]
    assert len(set(altered + [shared])) == 6
    rows = list(collection.rows())
    assert rows[0]["run_id"] == shared
    assert rows[0]["policies"] == ["A", "B"]
    assert rows[0]["finite_samples"] == 80
    assert rows[0]["finite_estimates"] == 22
    assert rows[0][PERIODICITY] == 0
    assert len(evaluations) == 6
    assert collection.statistics()["total_requests"] == 7
    assert collection.statistics()["repeated_runs"] == 1
    assert collection.statistics()["reused_catch22_calls"] == 1
    assert collection.statistics()["catch22_calls"] == 6
    with pytest.raises(ValueError, match="twice"):
        collection.add(BLOCK, same, source_sha256=SOURCE)


def test_backend_status_length_and_distinct_unavailability():
    collection = cache.RunCache()
    cases = [
        run(range(23)),
        run([1] * 24),
        run(range(1, 25)),
        *(run([(i * i + 17 * i) % 173 for i in range(n)]) for n in (39, 40, 48, 78, 79)),
    ]
    for case in cases:
        collection.add(BLOCK, case, source_sha256=SOURCE)
    short, constant, ramp, *length_checks = collection.rows()
    for row, status in ((short, "short"), (constant, "constant")):
        assert row["status"] == status
        assert all(row[name] is None for name in CHARACTERISTICS)
        assert row["length_unavailable_estimates"] == 0
    assert ramp["status"] == "evaluated"
    assert (ramp[RANGE], ramp[DFA], ramp[EMBEDDING]) == (None, None, None)
    assert (ramp[AMI], ramp[PERIODICITY]) == (12, 0)
    assert (ramp["finite_estimates"], ramp["length_unavailable_estimates"], ramp["backend_nonfinite_estimates"]) == (
        19, 2, 1,
    )
    for row in length_checks:
        assert (row[RANGE] is not None) == (row["finite_samples"] >= 40)
        assert (row[DFA] is not None) == (row["finite_samples"] >= 79)
    assert collection.statistics()["catch22_calls"] == 6


@pytest.mark.parametrize("method", cache.METHODS)
def test_aggregation_uses_only_finite_estimates_and_handles_empty_and_single_runs(method):
    assert cache.aggregate_estimates(iter(()), method) is None
    assert cache.aggregate_estimates([(None, 200), (math.nan, 100), (math.inf, 800)], method) is None
    assert cache.aggregate_estimates([(None, 200), (math.nan, 100), (0, 1)], method) == 0
    assert cache.aggregate_estimates([(0, 4), (8, 4)], method) == 4
    maximum = sys.float_info.max
    assert cache.aggregate_estimates([(math.nextafter(maximum, 0), 7), (maximum, 7)], method) == math.nextafter(
        maximum, 0,
    )
    least_positive_float = math.ulp(0.0)
    assert cache.aggregate_estimates([(least_positive_float, 1), (2 * least_positive_float, 1)], method) == (
        2 * least_positive_float
    )


def test_unequal_run_lengths_and_exact_half_weight_ties():
    estimates = [(8, 216), (4, 96), (0, 24)]
    assert cache.aggregate_estimates(estimates, "unweighted") == 4
    assert cache.aggregate_estimates(estimates, "sample_count") == 8
    # sqrt(24) + sqrt(96) = sqrt(216) exactly.
    assert cache.aggregate_estimates(estimates, "sqrt_count") == 6

    assert cache.aggregate_estimates([(9, 90), (3, 60), (1, 30)], "sample_count") == 6
    # sqrt(96) + sqrt(30) = sqrt(24) + sqrt(24) + sqrt(30).
    assert cache.aggregate_estimates([(7, 24), (9, 30), (3, 96), (4, 30), (8, 24)], "sqrt_count") == 5.5
    # Adjacent Int64 lengths have equal Float64 square roots here.
    assert cache.aggregate_estimates([(1, 2**63 - 2), (9, 2**63 - 1)], "sqrt_count") == 9


def test_immutable_cache_publication_pins_verified_bytes_and_configuration(tmp_path):
    directory = tmp_path / "cache"
    collection = cache.RunCache()
    collection.add(BLOCK, run(range(24)), source_sha256=SOURCE)
    arguments = {"metadata": {"pilot_roster_sha256": SOURCE}, "documents": {"statistics.json": collection.statistics()}}
    assert cache.publish_cache(directory, collection.rows(), **arguments) == directory
    expected = sha256((directory / "provenance.json").read_bytes()).hexdigest()
    actual = cache.read_cache(directory, expected_manifest_sha256=expected)
    assert actual.manifest_sha256 == expected
    assert actual.table.to_pylist() == list(collection.rows())
    assert actual.manifest["pilot_roster_sha256"] == SOURCE
    assert actual.manifest["calculation"]["backend"]["version"] == "1.0.2"
    assert actual.documents == arguments["documents"]
    with pytest.raises(ValueError, match="immutable"):
        cache.publish_cache(directory, collection.rows(), **arguments)
    with pytest.raises(ValueError, match="manifest SHA-256"):
        cache.read_cache(directory, expected_manifest_sha256=SOURCE)

    payload = directory / cache.RUNS_FILE
    payload.write_bytes(payload.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        cache.read_cache(directory, expected_manifest_sha256=expected)


def test_invalid_run_cannot_become_published_checkpoint(tmp_path):
    collection = cache.RunCache()
    collection.add(BLOCK, run(range(24)), source_sha256=SOURCE)
    shifted = [row | {"predecessor_position": 4} for row in collection.rows()]
    directory = tmp_path / "cache"
    with pytest.raises(ValueError, match="Unexpected predecessor"):
        cache.publish_cache(directory, shifted, metadata={}, documents={})
    assert not directory.exists()


def test_run_identity_changes_with_configuration_or_backend(monkeypatch):
    fixture = run(range(23))
    baseline = cache.RunCache().add(BLOCK, fixture, source_sha256=SOURCE)
    provenance = cache._calculation()
    for field in ("configuration_sha256", "backend_sha256"):
        monkeypatch.setattr(cache, "_calculation", lambda: provenance | {field: "a" * 64})
        changed = cache.RunCache().add(BLOCK, fixture, source_sha256=SOURCE)
        assert changed != baseline
