import json
from time import sleep

import pytest

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features import f3_v2_pilot as pilot
from gambling_research.features.publication import file_sha256
from gambling_research.features.sequence_pilot import PilotConfig, run_pilot as run_v1
from test_sequence_pilot import _pilot_inputs, _rows


@pytest.fixture
def frozen_panel(tmp_path):
    raw = tmp_path / "raw"
    _pilot_inputs(raw)
    baseline = tmp_path / "v1"
    review = tmp_path / "review" / "vocabulary.json"
    validation, eda = ValidationConfig(), EDAConfig()
    run_v1(raw, ["p1"], baseline, PilotConfig(session_gap_minutes=(30,)), validation, eda)
    review.parent.mkdir()
    review.write_text(json.dumps({"by_gap": {"30": {
        "eligible_discovery_accounts": 12,
        "candidates": [{
            "tokens": ["ROUND_LOSS_REAL", "ROUND_WIN_BONUS"], "support_accounts": 12,
        }],
    }}}))
    return raw, baseline, review, validation, eda


def _run(frozen, out, profile=False):
    raw, baseline, review, validation, eda = frozen
    return pilot._run_pilot(raw, baseline, review, out, validation, eda, profile,
                            {"discovery": 12, "application": 3})


def test_frozen_panel_exports_all_policies_and_stable_artifacts(tmp_path, frozen_panel, monkeypatch):
    mine = pilot._mine_bounded
    telemetry = {"wall_seconds": 1, "peak_rss_kib": 1024}

    def measured(*args):
        discovery, resources = mine(*args)
        return discovery, resources | telemetry

    monkeypatch.setattr(pilot, "_mine_bounded", measured)
    out = tmp_path / "v2"
    summary = _run(frozen_panel, out)
    assert summary["accounts_by_split"] == {"discovery": 12, "application": 3}
    assert summary["v1_control"] == {
        "candidates": 1, "vocabulary_patterns": 1, "matched_presence_cells": 15,
    }

    baseline = frozen_panel[1]
    keys = [row["observation_id"] for row in _rows(baseline / "observation_index.csv")]
    assert [row["observation_id"] for row in _rows(out / "observation_index.csv")] == keys
    assert "player_id" not in _rows(out / "observation_index.csv")[0]
    assert [row["observation_id"] for row in _rows(out / "split_assignments.csv")] == keys

    vocabularies = json.loads((out / "vocabulary.json").read_text())
    assert len(vocabularies) == 8
    for name, variant in vocabularies.items():
        assert variant["patterns"][0]["tokens"] == ["ROUND_LOSS_REAL", "ROUND_WIN_BONUS"]
        assert variant["patterns"][0]["support_accounts"] == 12
        assert all(all("MIXED" not in token for token in definition["tokens"])
                   for definition in variant["patterns"])
        for metric in pilot.METRICS:
            assert [row["observation_id"] for row in _rows(out / f"{name}_{metric}.csv")] == keys

    application = summary["jobs"]["original_contiguous"]["portfolios"]["global"]["scores"]["application"]
    assert (application["present_cells"], application["absent_cells"], application["blank_cells"]) == (1, 1, 1)
    for metric, expected in {"presence": {"", "0", "1"}, "count": {"", "0", "1"},
                             "frequency": {"", "0.0", "1.0"}, "session_support": {"", "0.0", "1.0"}}.items():
        table = _rows(out / f"original_contiguous_global_{metric}.csv")
        column = f"{vocabularies['original_contiguous_global']['patterns'][0]['name']}__{metric}"
        assert {row[column] for row in table} == expected

    provenance = json.loads((out / "provenance.json").read_text())
    for name, digest in provenance["artifacts_sha256"].items():
        assert file_sha256(out / name) == digest
    assert provenance["vocabulary_sha256"] == file_sha256(out / "vocabulary.json")
    assert all(job["wall_seconds"] == 1 for job in provenance["mining_job_performance"].values())
    assert "mining_job_performance" not in summary

    telemetry.update(wall_seconds=20, peak_rss_kib=3072)
    rerun = tmp_path / "replay"
    _run(frozen_panel, rerun)
    rerun_provenance = json.loads((rerun / "provenance.json").read_text())
    assert all(job["wall_seconds"] == 20 for job in rerun_provenance["mining_job_performance"].values())
    assert rerun_provenance["artifacts_sha256"] == provenance["artifacts_sha256"]
    with pytest.raises(ValueError, match="overwrite"):
        _run(frozen_panel, out)


def test_fixed_profile_reads_only_selected_discovery_accounts(tmp_path, frozen_panel, monkeypatch):
    original = pilot.load_file
    history_names = []

    def read(path):
        history_names.append(path.name)
        return original(path)

    monkeypatch.setattr(pilot, "load_file", read)
    out = tmp_path / "profile"
    summary = _run(frozen_panel, out, profile=True)
    assert summary["profile_only"]
    assert summary["accounts_by_split"] == {"discovery": len(history_names)}
    assert len(history_names) <= 5
    assert not {"p01.csv", "p08SE.csv", "p10.csv"}.intersection(history_names)
    assert set(path.name for path in out.iterdir()) == {"summary.json", "provenance.json"}
    assert "profile_sample_sha256" in json.loads((out / "provenance.json").read_text())


def test_corrupted_baseline_is_rejected_without_creating_output(tmp_path, frozen_panel):
    baseline = frozen_panel[1]
    path = baseline / "vocabulary.json"
    path.write_text(path.read_text() + " ")
    out = tmp_path / "v2"
    with pytest.raises(ValueError, match="artifact hash mismatch"):
        _run(frozen_panel, out)
    assert not out.exists()


def test_worker_enforces_wall_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "WALL_SECONDS", 0.05)
    monkeypatch.setattr(pilot, "discover_v2", lambda *_args, **_options: sleep(2))
    with pytest.raises(pilot.MiningLimitError, match="wall limit"):
        pilot._mine_bounded(tmp_path, "slow", {}, {})
