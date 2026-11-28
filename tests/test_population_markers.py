from dataclasses import replace

import pandas as pd
import pyarrow as pa
import pytest

from audit import marker_phase_a_stats
from gambling_research.features.marker_publication import score_array
from gambling_research.population import markers
from gambling_research.population.scope import TrainingFitScope


def _fit():
    return TrainingFitScope("fixture", tuple("abcdefghij"), "1" * 64, "2" * 64, "p480", True)


def _subs(fit):
    accounts = fit.ordered_accounts
    return tuple(frozenset(accounts[j] for j in range(len(accounts)) if j not in {i, (i + 1) % 10})
                 for i in range(10))


def _shard(path, rows, players):
    table = pa.table({"player_id": [row[0] for row in rows],
                      "session_id": [str(i) for i in range(len(rows))],
                      "D": pa.array([row[1] for row in rows], type=pa.float64())})
    return markers.write_descriptor_shard(path, table, keys=("player_id", "session_id"), accounts=players)


def _calibration_fixture(tmp_path, rule=None):
    fit = _fit()
    # Account a has 100 rows before all other observations. Its mass is exactly one tenth.
    first = [("a", 0.)] * 100 + [("b", 1.), ("c", 2.), ("d", 3.), ("e", 4.)]
    second = [("f", 5.), ("g", 6.), ("h", 7.), ("i", 8.), ("j", 9.), ("j", None)]
    evidence = markers.DescriptorSlice(fit.sha256, (("common", "3" * 64),), (
        _shard(tmp_path / "a.parquet", first, fit.ordered_accounts[:5]),
        _shard(tmp_path / "b.parquet", second, fit.ordered_accounts[5:]),
    ))
    rule = rule or {"type": "population", "weighting": "account",
                    "calibration_slice": "all", "percentile": 50, "operator": ">"}
    return fit, evidence, rule


def test_marker_calibration_exact_equal_account_weighting_and_ties(tmp_path):
    fit, evidence, rule = _calibration_fixture(tmp_path)
    result = markers.calibrate(fit, evidence, expected_sha256=evidence.sha256, identifier="D", rule=rule,
                               subsamples=_subs(fit), work_directory=tmp_path)
    assert result["threshold"] == 4.
    assert result["counts"] == {"accounts": 10, "observations": 109}
    assert (result["zeros"], result["exact_ties"], result["observed_rows"]) == (100, 1, 110)
    assert [row["threshold"] for row in result["stability"]] == [5., 5., 5., 5., 3., 3., 3., 3., 3., 4.]
    assert result["telemetry"]["spill_bytes"] > 0
    assert result["lifetime"] == "temporary_profile"
    assert not result["release_eligible"]


def test_marker_calibration_refuses_stale_or_unauthorized_evidence(tmp_path):
    fit, evidence, rule = _calibration_fixture(tmp_path)
    opts = {"identifier": "D", "rule": rule, "subsamples": _subs(fit), "work_directory": tmp_path}
    with pytest.raises(ValueError, match="stale"):
        markers.calibrate(fit, evidence, expected_sha256="0" * 64, **opts)
    with pytest.raises(PermissionError, match="Training fit scope"):
        markers.calibrate(replace(fit, purpose="different"), evidence, expected_sha256=evidence.sha256, **opts)
    bad = replace(evidence, shards=(evidence.shards[1], evidence.shards[0]))
    with pytest.raises(PermissionError, match="exact Training roster"):
        markers.calibrate(fit, bad, expected_sha256=bad.sha256, **opts)
    with evidence.shards[0].path.open("ab") as handle:
        handle.write(b"alteration")
    with pytest.raises(ValueError, match="digest differs"):
        markers.calibrate(fit, evidence, expected_sha256=evidence.sha256, **opts)


def test_marker_zero_cutoff_and_temporary_registry(tmp_path):
    fit, evidence, rule = _calibration_fixture(tmp_path)
    rule |= {"percentile": 10, "operator": ">="}
    result = markers.calibrate(fit, evidence, expected_sha256=evidence.sha256, identifier="D", rule=rule,
                               subsamples=_subs(fit), work_directory=tmp_path)
    assert result["threshold"] == 0. and "inclusive_upper_zero_unsupported" in result["flags"]
    assert not result["usable"]
    sources = dict(evidence.source_bindings)
    registry = markers.FrozenMarkerRegistry.bind({"D": result}, catalog_sha256="4" * 64,
                                                 fit_scope_sha256=fit.sha256, source_bindings=sources, temporary=True)
    assert registry.apply(registry.sha256, source_bindings=sources)["D"] == result
    with pytest.raises(PermissionError, match="cannot be activated"):
        registry.apply(registry.sha256, source_bindings=sources, final=True)
    with pytest.raises(ValueError, match="source identities differ"):
        registry.apply(registry.sha256, source_bindings={"common": "0" * 64})


def _learned_frames():
    states = pd.MultiIndex.from_tuples([("a", "s")], names=["player_id", "session_id"])
    transitions = pd.MultiIndex.from_tuples([], names=["player_id", "transition_id"])
    vocabulary = [{"tokens": ["ROUND_LOSS_REAL", "DEPOSIT"], "modifier_position": None, "modifier": None,
                   "id": "motif"}]
    return {"state": pd.DataFrame({"motif_presence": [1.]}, index=states),
            "transition": pd.DataFrame({"motif_appearance": pd.Series(dtype=float)}, index=transitions),
            "state_coverage": pd.DataFrame({"motif_structural_starts": [2]}, index=states),
            "transition_coverage": pd.DataFrame(index=transitions),
            "documents": {"vocabulary.json": vocabulary}, "manifest": {"publication_sha256": "1" * 64}}


def test_marker_dynamic_binding_requires_pinned_ordered_vocabulary_and_schema():
    data = _learned_frames()
    binding = markers.LearnedSource("1" * 64, markers.vocabulary_digest(data["documents"]["vocabulary.json"]),
                                    markers.learned_schema_digest(data))
    motifs = markers._require_learned(data, binding, "F3")
    assert list(motifs) == [(("ROUND_LOSS_REAL", "DEPOSIT"), None, None)]
    definition = {"representation": "F3-B2", "motif": {"tokens": ["ROUND_LOSS_REAL", "ROUND_LOSS_REAL"],
                                                         "modifier_position": None, "modifier": None}}
    assert markers._resolve_f3({"F3-B2": data}, definition, motifs) is None
    data["documents"]["vocabulary.json"][0]["tokens"].reverse()
    with pytest.raises(ValueError, match="Ordered marker vocabulary"):
        markers._require_learned(data, binding, "F3")
    data["state"] = data["state"].rename(columns={"motif_presence": "replaced"})
    with pytest.raises(ValueError, match="ordered column schema"):
        markers._require_learned(data, binding, "F3")


def test_marker_censoring_distinguishes_confirmed_negative_and_unresolved():
    index = pd.MultiIndex.from_tuples([("a", "1"), ("a", "2"), ("a", "3")],
                                    names=["player_id", "session_id"])
    values = pd.Series([10., 6., 6.], index=index)
    coverage = pd.DataFrame({"REAL_left_censored_loss_runs": [1, 0, 0],
                             "REAL_right_censored_loss_runs": [0, 1, 0]}, index=index)
    definition = {"marker_id": "F1.state.LONG_LOSS_STREAK.real", "family": "F1", "funding": "REAL"}
    observed = markers._descriptor(definition, values)
    rule = {"operator": ">=", "threshold": 10}
    outcome = markers._adapt(definition["marker_id"], observed, {"F1": {"state_coverage": coverage}}, rule)
    scores = marker_phase_a_stats.evaluate(outcome.values.to_numpy(), rule)
    assert score_array(scores).to_pylist() == [1, None, 0]


def test_history_reference_invariants_under_future_append():
    index = pd.MultiIndex.from_tuples([("a", str(i)) for i in range(7)], names=["player_id", "session_id"])
    sessions = pd.DataFrame({"first_event_position": list(range(7)), "last_event_position": list(range(7))}, index=index)
    amounts = pd.Series([1., 2., 3., 4., 5., 8., 1000.], index=index)
    before = marker_phase_a_stats.chronological_references(amounts.iloc[:-1], sessions.iloc[:-1])
    after = marker_phase_a_stats.chronological_references(amounts, sessions)
    pd.testing.assert_frame_equal(before, after.iloc[:-1])
    assert before.iloc[-1]["median"] == 3.


def test_marker_profile_recovers_after_interrupted_calibration(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from gambling_research.population import profile_markers as runner

    fit = _fit()
    roster = [(account, ("p1", 0)) for account in fit.ordered_accounts]
    index = pd.MultiIndex.from_tuples([(account, "s") for account in fit.ordered_accounts],
                                    names=["player_id", "session_id"])
    definition = {"marker_id": "D", "phase_a_marker_id": "D", "family": "F0",
                  "representation": "F0", "grid": "F0:state", "rule_id": "R"}
    rule = {"type": "population", "operator": ">", "threshold": 4., "percentile": 50,
            "calibration_slice": "all", "weighting": "account"}
    catalog = markers.MarkerCatalog({"D": definition}, {"R": rule}, {}, "5" * 64)
    selected = markers._descriptor(definition, pd.Series(range(10), index=index, dtype=float))

    monkeypatch.setattr(runner.markers, "load_pilot_catalog", lambda: catalog)
    monkeypatch.setattr(runner, "_analysis_inputs", lambda *args: ({}, {}))
    monkeypatch.setattr(runner.markers, "describe_markers", lambda *args, **kwargs: markers.DescribedMarkers(
        {"D": selected}, (), {"descriptor_wall_seconds": 0., "descriptor_cpu_seconds": 0.}))
    monkeypatch.setattr(runner, "_stability_subsets", lambda accounts: _subs(fit))
    common = SimpleNamespace(directory=tmp_path / "shard-0000", sha256="3" * 64,
                             record={"evidence": {"accounts": list(fit.ordered_accounts)}})
    numerical = SimpleNamespace(sha256="4" * 64)
    binding = SimpleNamespace(sha256="5" * 64)
    guard = SimpleNamespace(check=lambda: None)
    args = (tmp_path / "marks", binding, fit, roster, [common], [numerical], {}, guard)
    compute = markers.calibrate

    def interrupted(*args, **kwargs):
        raise InterruptedError("fixture")

    monkeypatch.setattr(runner.markers, "calibrate", interrupted)
    with pytest.raises(InterruptedError, match="fixture"):
        runner.profile_markers(*args)
    assert not (tmp_path / "marks" / "profile-registry.json").exists()
    descriptor = tmp_path / "marks" / "descriptors" / "shard-0000" / "checkpoint.json"
    inode = descriptor.stat().st_ino

    monkeypatch.setattr(runner.markers, "calibrate", compute)
    registry, _, scored, result = runner.profile_markers(*args)
    assert registry.exists() and len(scored) == result["calibrated_rules"] == 1
    assert result["descriptor_extraction"]["reused"]["shards"] == 1
    assert descriptor.stat().st_ino == inode
    _, _, _, resumed = runner.profile_markers(*args)
    assert resumed["calibration"]["reused"]["rules"] == 1
    assert resumed["scoring"]["reused"]["shards"] == 1


def test_profile_dictionary_uses_exact_scoped_calibration():
    from gambling_research.population.profile_markers import scoped_marker_dictionary

    pilot = {"funded": {"threshold": 10, "operator": ">=", "unit": "EUR"},
             "fixed": {"threshold": 25, "operator": ">="}}
    rule = {"threshold": 12, "operator": ">=", "fit_scope_sha256": "a" * 64,
            "descriptor_slice_sha256": "b" * 64, "lifetime": "temporary_profile", "usable": True}
    scoped = scoped_marker_dictionary(pilot, {"funded": rule}, "c" * 64)
    assert scoped["funded"]["threshold"] == 12
    assert scoped["funded"]["calibration_fit_scope_sha256"] == "a" * 64
    assert scoped["funded"]["profile_registry_sha256"] == "c" * 64
    assert scoped["fixed"] == pilot["fixed"]
    assert pilot["funded"]["threshold"] == 10
