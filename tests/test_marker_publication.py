from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from audit.behavioral_marker_phase_b import _freeze, _scores, _write_json
from gambling_research.features import marker_publication as markers
from gambling_research.features.publication import file_sha256


def _pilot():
    index = pd.MultiIndex.from_tuples([("discovery", "s0"), ("application", "s1")],
                                     names=["player_id", "session_id"])
    return SimpleNamespace(inputs={"common": {"sessions": pd.DataFrame(index=index)}},
                           provenance={"source": "synthetic"},
                           discovery=frozenset({"discovery"}), application=frozenset({"application"}))


def _generation(path, pilot):
    path.mkdir()
    key = markers.observation_keys(pilot, "state")
    layout = {"representation": "F0/example", "scope": "state", "keys": key.column_names,
              "values_path": "values.parquet", "coverage_path": "coverage.parquet", "markers": ["m1"]}
    ident = markers.grid_identity("F0/example", "state")
    values = key.append_column("m1", markers.score_array(np.array([1, -1], dtype=np.int8)))
    coverage = key.append_column("m1", pa.array([
        {"evaluability": "present", "null_reasons": [], "evidence": []},
        {"evaluability": "unresolved", "null_reasons": ["insufficient evidence"], "evidence": [("count", "0")]},
    ], type=markers.STATUS))
    pq.write_table(values, path / "values.parquet")
    pq.write_table(coverage, path / "coverage.parquet")
    _write_json(path / "selection_manifest.json", {"version": markers.VERSION})
    _write_json(path / "threshold_registry.json", {
        "version": markers.VERSION, "selection_sha256": file_sha256(path / "selection_manifest.json"),
        "rules": {"r1": {"threshold": 4, "operator": ">="}},
    })
    _write_json(path / "marker_dictionary.json", {
        "version": markers.VERSION, "grids": {ident: layout},
        "markers": {"m1": {"grid": ident, "rule_id": "r1", "storage": {"kind": "physical"}}},
    })
    _write_json(path / "manifest.json", {
        "version": markers.VERSION, "input_provenance": pilot.provenance,
        "artifacts_sha256": {file.name: file_sha256(file) for file in path.iterdir()},
    })
    digest = file_sha256(path / "manifest.json")
    (path / "manifest.sha256").write_text(digest + "\n")
    return digest


def test_verified_marker_reader_rejects_corruption(tmp_path):
    pilot = _pilot()
    path = tmp_path / "bundle"
    digest = _generation(path, pilot)
    verified = markers._read_generation(path, pilot, expected_manifest_sha256=digest)
    actual = verified.read("F0/example", "state", ["m1"])
    assert actual["m1"].to_pylist() == [1, None]
    assert actual.schema.field("m1").type == pa.int8()
    assert actual.schema.field("m1").nullable
    assert verified.read("F0/example", "state", coverage=True)["m1"][1].as_py()["null_reasons"] == [
        "insufficient evidence"
    ]
    (path / "values.parquet").write_bytes(b"changed")
    with pytest.raises(ValueError, match="fingerprint differs"):
        markers._read_generation(path, pilot, expected_manifest_sha256=digest)


def test_invalid_marker_schema_and_missing_scores_are_rejected():
    with pytest.raises(ValueError, match="Invalid marker score"):
        markers.score_array(np.array([2], dtype=np.int8))
    with pytest.raises(ValueError, match="Invalid nullable marker column"):
        markers.validate_scores(pa.field("bad", pa.int64()), pa.array([1, None]))
    with pytest.raises(ValueError, match="Invalid nullable marker column"):
        markers.validate_scores(pa.field("bad", pa.int8()), pa.array([2], type=pa.int8()))


def test_freeze_failure_cannot_overwrite_selection(tmp_path, monkeypatch):
    payload = {"version": markers.VERSION, "rule": {"operator": ">", "threshold": 0}}
    original_replace = Path.replace

    def fail(path, destination):
        if Path(destination).parent == tmp_path:
            raise OSError("interrupted rename")
        return original_replace(path, destination)

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError, match="interrupted rename"):
        _freeze(tmp_path, payload)
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(Path, "replace", original_replace)
    digest = _freeze(tmp_path, payload)
    assert _freeze(tmp_path, payload) == digest
    with pytest.raises(ValueError, match="differs"):
        _freeze(tmp_path, payload | {"rule": {"operator": ">", "threshold": 1}})
    assert file_sha256(tmp_path / "selection_manifest.json") == digest


def test_frozen_cutoff_uses_three_values_and_has_no_application_feedback():
    pilot = _pilot()
    index = pd.MultiIndex.from_tuples([("discovery", "s0"), ("application", "s1"),
                                      ("application", "s2")], names=["player_id", "session_id"])
    observations = pd.Series([4, 12, np.nan], index=index)
    scores, groups = _scores(observations, {"threshold": 4, "operator": ">"}, pilot)
    assert scores.tolist() == [0, 1, -1]
    assert groups["discovery"]["threshold_ties"] == 1
    observations.iloc[1] = -100
    changed, after = _scores(observations, {"threshold": 4, "operator": ">"}, pilot)
    assert changed.tolist() == [0, 0, -1]
    assert after["discovery"] == groups["discovery"]
