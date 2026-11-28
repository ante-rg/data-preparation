import csv
from hashlib import sha256
import json

import pytest

from gambling_research.behavioral.config import BehavioralConfig
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.config import FeatureConfig
from gambling_research.features.export import export_features
from gambling_research.features.sequence_pilot import PilotConfig, run_pilot
from test_validation import event, write_history


def _pilot_inputs(root):
    package = root / "p1"
    histories = package / "csv" / "154"
    histories.mkdir(parents=True)
    with (package / "account_currency.csv").open("w", newline="") as manifest:
        writer = csv.writer(manifest)
        writer.writerow(("file", "player_id", "currency"))
        for number in range(15):
            player = f"p{number:02d}"
            # The deterministic package split assigns p01, p08, and p10 to
            # application. These supply a match, sufficient coverage without a
            # match, and a sequence with insufficient coverage respectively.
            rounds = [
                event(player_id=player, event_id=f"{player}-e1", funding_source="REAL"),
                event(player_id=player, event_id=f"{player}-e2", event_order="2",
                      funding_source="BONUS", win_amount="5.00"),
            ]
            if player == "p08":
                rounds = [row | {"funding_source": "MIXED", "win_amount": "0"} for row in rounds]
            if player == "p10":
                rounds.pop()
            filename = f"{player}SE.csv" if player == "p08" else f"{player}.csv"
            write_history(histories, rounds, filename)
            writer.writerow((f"csv/154/{filename}", player, "EUR"))


def _rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def test_pilot_freezes_discovery_vocabulary_and_aligns_prior_full_history(tmp_path):
    root = tmp_path / "raw"
    _pilot_inputs(root)
    validation, eda = ValidationConfig(), EDAConfig()
    prior = tmp_path / "baseline"
    export_features(root, ["p1"], None, None, prior, FeatureConfig(), validation, eda,
                    BehavioralConfig(loss_to_deposit_mode="next_deposit"))

    out = tmp_path / "pilot"
    summary = run_pilot(root, ["p1"], out, PilotConfig(), validation, eda)
    assert summary["accounts_by_split"] == {"discovery": 12, "application": 3}
    assert summary["observations"] == 45
    assert (prior / "observation_index.csv").read_bytes() == (out / "observation_index.csv").read_bytes()
    index = _rows(out / "observation_index.csv")
    splits = _rows(out / "split_assignments.csv")
    coverage = _rows(out / "coverage.csv")
    for table in (splits, coverage):
        assert [row["observation_id"] for row in table] == [row["observation_id"] for row in index]
    assert {row["player_id"] for row, split in zip(index, splits, strict=True)
            if split["split"] == "application"} == {"p01", "p08", "p10"}

    vocabulary = json.loads((out / "vocabulary.json").read_text())["by_gap_minutes"]
    for gap in (15, 30, 60):
        name = f"f3__g{gap}__001"
        assert vocabulary[str(gap)] == {
            "eligible_discovery_accounts": 12,
            "patterns": [{"name": name, "tokens": ["ROUND_LOSS_REAL", "ROUND_WIN_BONUS"],
                          "support_accounts": 12}],
        }
        scores = _rows(out / f"pattern_presence_{gap}m.csv")
        gap_index = [row for row in index if row["session_gap_minutes"] == str(gap)]
        assert [row["observation_id"] for row in scores] == [row["observation_id"] for row in gap_index]
        scores_by_player = {row["player_id"]: values[name] for row, values in zip(gap_index, scores, strict=True)}
        assert scores_by_player == {f"p{i:02d}": {8: "0", 10: ""}.get(i, "1") for i in range(15)}
        application = summary["by_gap_minutes"][str(gap)]["split"]["application"]
        assert {key: application[key] for key in ("present_cells", "absent_cells", "blank_cells")} == {
            "present_cells": 1, "absent_cells": 1, "blank_cells": 1,
        }
    provenance = json.loads((out / "provenance.json").read_text())
    assert len(provenance["raw_input_sha256"]) == 15
    for filename, digest in provenance["artifacts_sha256"].items():
        assert sha256((out / filename).read_bytes()).hexdigest() == digest
    assert provenance["vocabulary_sha256"] == sha256((out / "vocabulary.json").read_bytes()).hexdigest()
    assert "player_id" not in (out / "summary.json").read_text()
    with pytest.raises(ValueError, match="overwrite"):
        run_pilot(root, ["p1"], out, PilotConfig(), validation, eda)


def test_invalid_application_history_leaves_no_partial_bundle(tmp_path):
    root = tmp_path / "raw"
    _pilot_inputs(root)
    application = root / "p1" / "csv" / "154" / "p08SE.csv"
    application.write_text(application.read_text().replace("p08-e2", "p08-e1"))
    out = tmp_path / "pilot"
    with pytest.raises(ValueError, match="duplicate_event_id"):
        run_pilot(root, ["p1"], out, PilotConfig(), ValidationConfig(), EDAConfig())
    assert not out.exists()
    assert not list(tmp_path.glob(".f3-pilot-*"))
