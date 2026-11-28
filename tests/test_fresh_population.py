"""Exercise the replacement-corpus path without the historical workspace."""

import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pyarrow.parquet as pq

from gambling_research.config import COLUMNS


def test_fresh_population_in_relocated_checkout(tmp_path):
    source = Path(__file__).resolve().parents[1]
    checkout = tmp_path / "clean checkout"
    checkout.mkdir()
    for directory in ("src/gambling_research", "audit", "config", "docs"):
        shutil.copytree(source / directory, checkout / directory, ignore=shutil.ignore_patterns("__pycache__"))
    raw, work = tmp_path / "replacement data", checkout / "data/fresh-population/bounded"
    for package, start in (("p1", 801), ("p2", 901)):
        root = raw / package
        (root / "csv/17").mkdir(parents=True)
        (root / "README.md").write_text("Synthetic provider-v4 fixture\n")
        with (root / "account_currency.csv").open("w", newline="") as metadata:
            currency = csv.writer(metadata)
            currency.writerow(("file", "net_id", "player_id", "currency", "currency_basis"))
            for account in range(start, start + 3):
                name = f"csv/17/{account}.csv"
                currency.writerow((name, "17", account, "EUR", "fixture"))
                with (root / name).open("w", newline="") as history:
                    writer = csv.writer(history)
                    writer.writerow(COLUMNS)
                    for order, hour in ((1, 0), (2, 2)):
                        writer.writerow((account, f"{account}-{order}", order, f"2026-01-01T{hour:02}:00:00Z",
                                         "ROUND", "g", "1.00", "1.00", "", "100.00", "REAL"))
    exposure = tmp_path / "exposure.json"
    exposure.write_text(json.dumps({"complete": True, "exposed_provider_ids": ["801"]}))

    def command(*args, ok=True):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "gambling_research.runtime", "audit.fresh_population", "--work", str(work), *args],
            cwd=checkout, env=os.environ | {"PYTHONPATH": str(checkout / "src")}, capture_output=True, text=True,
        )
        if ok:
            assert result.returncode == 0, result.stderr
            return json.loads(result.stdout)
        assert result.returncode != 0
        return result.stderr

    intake = command("inventory", "--raw-root", str(raw), "--exposure", str(exposure),
                     "--train", "4", "--validation", "1", "--internal-test", "1")
    assert intake["counts"] == {"train": 4, "validation": 1, "internal_test": 1}
    assert "fingerprint mismatch" in command("plan", "--approval-sha256", "0" * 64, ok=False)
    plan = command("plan", "--approval-sha256", intake["candidate_sha256"])["plan_sha256"]
    stored = json.loads((work / "plans" / f"{plan}.json").read_bytes())
    candidate = json.loads((work / "candidate.json").read_bytes())
    training = set(stored["scope"]["accounts"])
    account = next(item for item in candidate["accounts"] if item["player_id"] in training)
    history = raw / account["source_package"] / account["relative_path"]
    original = history.read_bytes()
    history.write_bytes(original.replace(b"100.00", b"101.00"))
    assert "differs from locked identity" in command("run", "--plan-sha256", plan, ok=False)
    history.write_bytes(original)

    output = command("run", "--plan-sha256", plan)
    assert output["counts"] == {"state": 8, "transition": 4}
    assert command("run", "--plan-sha256", plan) == output
    args = ("verify", "--plan-sha256", plan, "--receipt-sha256", output["receipt_sha256"])
    assert command(*args)["status"] == "verified"
    run = Path(output["run"])
    states = run / "numerical/shard-0000/F0.states.parquet"
    assert set(pq.read_table(states, columns=["player_id"])["player_id"].to_pylist()) == training
    with states.open("ab") as file:
        file.write(b"tampered")
    assert "payload authentication failed" in command(*args, ok=False)
