from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest

from audit import common_session_pilot, f1_game_aware_pilot as pilot
from audit.f1_game_aware_analysis import adjacency, weighted
from gambling_research.features.f1_game_pairs import ADJACENT_COVERAGE, ADJACENT_FEATURES


def test_carried_null_zero_and_signed_fields_keep_order_and_types():
    keys = {"player_id": ["p", "p"], "session_id": ["a", "b"]}
    source = pa.table(keys | {"original": pa.array([None, 0], type=pa.int64())})
    extra = pa.table(keys | {"experimental": pa.array([None, -0.25], type=pa.float64())})
    transition = pa.table({"player_id": ["p"], "transition_id": ["t"]})
    original = {"states": source, "state_coverage": source,
                "transitions": transition, "transition_coverage": transition}
    supplements = original | {"states": extra, "state_coverage": extra}
    result = pilot._assemble(original, supplements)
    assert result["states"].to_pylist() == [
        {"player_id": "p", "session_id": "a", "original": None, "experimental": None},
        {"player_id": "p", "session_id": "b", "original": 0, "experimental": -0.25},
    ]
    assert result["states"].select(source.column_names).equals(source, check_metadata=True)
    with pytest.raises(ValueError, match="keys differ"):
        pilot._assemble(original, supplements | {"states": extra.take([1, 0])})


def test_checkpoint_digest_and_input_binding_fail_closed(tmp_path):
    manifest = {
        "binding": {"version": "v"}, "counts": pilot.BASE_COUNTS, "historical_rows": 0,
    }
    tables = {name: [] for name in pilot.SUPPLEMENT_SPECS}
    pilot._write_checkpoint(tmp_path, tables, [], manifest["counts"], manifest["binding"], {})
    supplements, history, saved = pilot._read_checkpoint(tmp_path, manifest["binding"])
    assert set(supplements) == set(tables)
    assert history == [] and saved["counts"] == pilot.BASE_COUNTS
    with pytest.raises(ValueError, match="input binding"):
        pilot._read_checkpoint(tmp_path, {"version": "another"})
    path = tmp_path / "checkpoint" / "states.parquet"
    path.write_bytes(path.read_bytes() + b"corrupt")
    with pytest.raises(ValueError, match="digest differs"):
        pilot._read_checkpoint(tmp_path, manifest["binding"])


def test_training_guard_precedes_raw_resolution(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Reader reached a held-out source")

    monkeypatch.setattr(common_session_pilot, "load_file", forbidden)
    for split in ("validation", "internal_test"):
        lock = SimpleNamespace(rows={"restricted": {"player_id": "restricted", "split": split}})
        with pytest.raises(ValueError, match="locked Training"):
            pilot._load_training_view(lock, "restricted", None, None, None)


def test_entry_point_rejects_existing_generation(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "COMMON_ROOT", tmp_path)
    published = tmp_path / "run"
    published.mkdir()
    pointer = published / ".current"
    pointer.symlink_to(Path(".generations") / "original")
    with pytest.raises(ValueError, match="new game-aware"):
        pilot.run(published)
    assert pointer.readlink() == Path(".generations/original")


def test_equal_account_weights_include_only_measured_opportunities():
    rows = [
        {"player_id": "a", "estimate": 0.0, "pairs": 9},
        {"player_id": "a", "estimate": 1.0, "pairs": 1},
        {"player_id": "b", "estimate": 1.0, "pairs": 1},
        {"player_id": "ignored", "estimate": None, "pairs": 0},
    ]
    assert weighted(rows, "estimate", lambda row: row["pairs"]) == {
        "accounts": 2, "observations": 11, "event_weighted": 2 / 11, "equal_account_weighted": 0.55,
    }


def test_adjacency_summary_counts_and_rates_ignore_nullable_predictor_fields():
    schema = ADJACENT_COVERAGE | ADJACENT_FEATURES
    blank = {"player_id": "p", "session_id": "s"} | {
        name: 0 if spec["type"] == "int64" else None for name, spec in schema.items()
    }
    root = "REAL_game_adjacent_cross_game_"
    row = blank | {root + name: value for name, value in {
        "pairs": 2, "increases": 1, "unchanged": 1, "eur_available": 2, "relative_available": 2,
        "mean_delta_eur": 0.5, "mean_relative_delta": 0.25,
        "primary_both": 1, "primary_both_increases": 1, "primary_absolute_pass": 1,
        "primary_relative_pass": 1, "primary_neither": 1,
        "sensitivity_both": 1, "sensitivity_both_increases": 1, "sensitivity_absolute_pass": 1,
        "sensitivity_relative_pass": 1, "sensitivity_neither": 1,
        "primary_increase_fraction": 0.5, "primary_decrease_fraction": 0.0,
    }.items()}
    summary = adjacency([row, blank | {"session_id": "b"}])
    primary = summary["funding"]["REAL"]["cross_game"]["thresholds"]["primary"]
    assert primary["counts"]["both"] == 1 and "increase_fraction" not in primary["counts"]
    assert primary["joint_classification"]["both_increases"]["event_weighted"] == 0.5
    assert summary["total"]["compatible_adjacent_pairs"] == 2
