"""Run an independent catch22 smoke check on a bounded local v4 subset.

Copy selected histories to a temporary directory, invoke the feature CLI with
and without catch22, and reconcile both bundles. The oracle uses source-ordered
CSV rows and Decimal arithmetic for segmentation and signals, direct pycatch22
calls for the 22 characteristics, and an independent formula for pnn40.
Report aggregate counts only.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from itertools import groupby, pairwise
from math import isclose, isfinite
from pathlib import Path
from statistics import median, stdev
import csv
import json
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

from pycatch22 import catch22_all

WORKSPACE = Path(__file__).resolve().parents[1]
FUNDS = ("REAL", "BONUS", "MIXED")
SIGNALS = ("stake", "net_result", "stake_change", "inter_round_seconds", "payout_ratio")
CUTOFFS = ("2026-03-01T00:00:00Z", "2026-09-01T00:00:00Z")
BANDS = ((60_000, 200_000), (200_000, 600_000), (600_000, 1_500_000))
FEATURE_NAMES = catch22_all(list(range(24)), catch24=False, mask_nans=False)["names"]
assert len(FEATURE_NAMES) == len(set(FEATURE_NAMES)) == 22

with (WORKSPACE / "config/validation_v4.toml").open("rb") as handle:
    KNOWN_TYPES = set(tomllib.load(handle)["known_event_types"])
with (WORKSPACE / "config/eda_v4.toml").open("rb") as handle:
    EXTRA_BARRIERS = set(tomllib.load(handle)["additional_continuity_break_types"])


def csv_rows(path):
    with path.open(newline="", encoding="utf-8-sig") as handle:
        yield from csv.DictReader(handle)


def valid_amount(value):
    try:
        amount = Decimal(value)
        return amount if amount.is_finite() and amount >= 0 else None
    except InvalidOperation:
        return None


def scan_history(path):
    for r in csv_rows(path):
        kind = r["event_type"]
        stake, payout = valid_amount(r["bet_amount"]), valid_amount(r["win_amount"])
        eligible = (kind == "ROUND" and r["game_id"].strip() and
                    r["funding_source"] in FUNDS and stake is not None and payout is not None)
        round_data = (r["funding_source"], stake, payout) if eligible else None
        yield datetime.fromisoformat(r["timestamp"]), int(r["event_order"]), kind, round_data


def expected_for_window(raw_rows, gap_seconds, totals, min_length=24):
    diagnostics = dict.fromkeys((
        "eligible_rounds", "round_sessions", "round_blocks", "continuity_boundaries",
        "order_gap_events", "residual_game_action_events", "unknown_event_type_events",
        "configured_barrier_events", "ineligible_round_events"), 0)
    blocks = defaultdict(list)
    previous_order = None
    previous_round_time = None
    previous_funding = None
    saw_barrier_since_round = False
    for time, order, kind, round_data in raw_rows:
        has_order_gap = previous_order is not None and order != previous_order + 1
        residual = kind.startswith("GameAction:")
        unknown = kind not in KNOWN_TYPES and not residual
        configured = kind in EXTRA_BARRIERS
        incomplete = kind == "ROUND" and round_data is None
        diagnostics["order_gap_events"] += has_order_gap
        diagnostics["residual_game_action_events"] += residual
        diagnostics["unknown_event_type_events"] += unknown
        diagnostics["configured_barrier_events"] += configured
        diagnostics["ineligible_round_events"] += incomplete
        if has_order_gap or residual or unknown or configured or incomplete:
            saw_barrier_since_round = True
            diagnostics["continuity_boundaries"] += 1
        previous_order = order
        if round_data is None:
            continue
        funding, stake, payout = round_data
        new_session = (previous_round_time is None or saw_barrier_since_round or
                       (time - previous_round_time).total_seconds() > gap_seconds)
        diagnostics["eligible_rounds"] += 1
        diagnostics["round_sessions"] += new_session
        if new_session or funding != previous_funding:
            blocks[funding].append([])
            diagnostics["round_blocks"] += 1
        blocks[funding][-1].append((time, stake, payout))
        previous_funding = funding
        previous_round_time = time
        saw_barrier_since_round = False

    predictors = {}
    for fund in FUNDS:
        prefix = fund + "_"
        diagnostics[prefix + "blocks"] = len(blocks[fund])
        diagnostics[prefix + "rounds"] = sum(len(block) for block in blocks[fund])
        diagnostics[prefix + "max_block_rounds"] = max((len(block) for block in blocks[fund]), default=0)
        observed = defaultdict(list)
        missing_samples = Counter()
        for block in blocks[fund]:
            previous_time = None
            previous_stake = None
            measurements = defaultdict(list)
            for time, stake, payout in block:
                stake_change = float((stake - previous_stake) / previous_stake) if previous_stake else None
                gap = (time - previous_time).total_seconds() if previous_time is not None else None
                measurements["stake"].append(float(stake))
                measurements["net_result"].append(float(payout - stake))
                measurements["stake_change"].append(stake_change)
                measurements["inter_round_seconds"].append(gap)
                measurements["payout_ratio"].append(float(payout / stake) if stake else None)
                previous_time = time
                previous_stake = stake
            for signal, values in measurements.items():
                for undefined, run in groupby(values, lambda item: item is None):
                    if undefined:
                        missing_samples[signal] += sum(1 for _ in run)
                    else:
                        observed[signal].append(list(run))
        for signal in SIGNALS:
            stem = prefix + signal
            n_short = n_constant = n_evaluated = 0
            counts = defaultdict(list)
            for run in observed[signal]:
                if len(run) < min_length:
                    n_short += 1
                    continue
                if min(run) == max(run):
                    n_constant += 1
                    continue
                n_evaluated += 1
                backend = catch22_all(run, catch24=False, mask_nans=False)
                values = dict(zip(backend["names"], backend["values"], strict=True))
                assert list(values) == FEATURE_NAMES
                pnn40 = values["MD_pNN_pnn40"]
                scale = stdev(run)
                exceedances = sum(abs(right - left) / scale > 0.04 for left, right in pairwise(run))
                expected_pnn40 = exceedances / (len(run) - 1)
                assert isclose(pnn40, expected_pnn40, rel_tol=1e-12, abs_tol=1e-12)
                totals["manual_pnn40_runs"] += 1
                for field, value in values.items():
                    if value is not None and isfinite(value):
                        counts[field].append(value)
                    else:
                        totals["nonfinite_backend_estimates"] += 1
            diagnostics[stem + "_observed_samples"] = sum(len(run) for run in observed[signal])
            diagnostics[stem + "_missing_samples"] = missing_samples[signal]
            diagnostics[stem + "_short_runs"] = n_short
            diagnostics[stem + "_constant_runs"] = n_constant
            diagnostics[stem + "_evaluated_runs"] = n_evaluated
            diagnostics[stem + "_max_finite_run_length"] = max((len(run) for run in observed[signal]), default=0)
            diagnostics[stem + "_finite_estimates"] = sum(map(len, counts.values()))
            diagnostics[stem + "_available_characteristics"] = len(counts)
            totals["short_runs"] += n_short
            totals["constant_runs"] += n_constant
            totals["evaluated_runs"] += n_evaluated
            for name in FEATURE_NAMES:
                value = median(counts[name]) if name in counts else None
                predictors[f"time_series__{stem}__{name}__median"] = value
    return predictors, diagnostics


def verify_artifact_hashes(new):
    provenance = json.loads((new / "provenance.json").read_text())
    for name, digest in provenance["artifacts_sha256"].items():
        assert sha256((new / name).read_bytes()).hexdigest() == digest, name


def verify(mode, root, sources, min_length):
    old = root / f"{mode}-legacy"
    new = root / f"{mode}-catch22"
    totals = Counter()
    for part in ("observation_index", "baseline", "loss_deposit", "win_response"):
        old_bytes = (old / f"{part}.csv").read_bytes()
        new_bytes = (new / f"{part}.csv").read_bytes()
        assert old_bytes == new_bytes, f"CSV output changed for {mode} {part}"
        totals["legacy_files_byte_identical"] += 1
    verify_artifact_hashes(new)
    inputs = {}
    for package in ("p1", "p2"):
        base = root / "raw" / package
        for mapping in csv_rows(base / "account_currency.csv"):
            filename = mapping["file"]
            original = sources / package / filename
            copied = base / filename
            assert sha256(original.read_bytes()).digest() == sha256(copied.read_bytes()).digest()
            inputs[package, mapping["player_id"]] = list(scan_history(copied))
    totals["sample_source_hashes_matched"] = len(inputs)
    baseline_parts = csv_rows(old / "combined.csv")
    index_parts = csv_rows(new / "observation_index.csv")
    f2_parts = csv_rows(new / "time_series.csv")
    coverage_parts = csv_rows(new / "time_series_coverage.csv")
    combined_parts = csv_rows(new / "combined.csv")
    dictionary = json.loads((new / "feature_dictionary.json").read_text())
    previous_window = None
    tables = zip(index_parts, f2_parts, coverage_parts, combined_parts, baseline_parts, strict=True)
    for context, f2, coverage, combined, baseline in tables:
        totals["aligned_index_rows"] += 1
        for table in (f2, coverage, combined, baseline):
            assert table.pop("observation_id") == context["observation_id"]
        assert list(f2) == dictionary["feature_sets"]["time_series"]
        assert set(combined) == set(f2).union(baseline) and not set(f2).intersection(baseline)
        assert combined == baseline | f2
        totals["combined_legacy_cells_equal"] += len(baseline)
        assert not set(coverage).intersection(combined)
        assert context["coverage_status"] == "unverified"
        key = (context["source_package"], context["player_id"])
        window = key + (context["cutoff_utc"], context["window_days"])
        if previous_window != window:
            raw_rows = inputs[key]
            if context["cutoff_utc"]:
                cutoff = datetime.fromisoformat(context["cutoff_utc"])
                start = cutoff - timedelta(days=int(context["window_days"]))
                raw_rows = [row for row in raw_rows if start <= row[0] < cutoff]
            previous_window = window
        totals["empty_selected_rows"] += not raw_rows
        assert len(raw_rows) == int(context["observed_event_count"])
        if raw_rows:
            assert datetime.fromisoformat(context["observed_start_utc"]) == raw_rows[0][0]
            assert datetime.fromisoformat(context["observed_end_utc"]) == raw_rows[-1][0]
        gap_seconds = float(context["session_gap_minutes"]) * 60
        predictions, diagnostics = expected_for_window(raw_rows, gap_seconds, totals, min_length)
        assert int(context["observed_round_count"]) == diagnostics["eligible_rounds"]
        assert f2.keys() == predictions.keys(), set(f2).symmetric_difference(predictions)
        totals["rows_with_any_features"] += any(value is not None for value in predictions.values())
        for fund in FUNDS:
            totals[f"{fund}_nonblank_predictions"] += sum(
                value is not None for name, value in predictions.items()
                if name.startswith(f"time_series__{fund}_")
            )
        for column, value in predictions.items():
            actual = f2[column]
            totals["features_compared"] += 1
            totals["nonblank_predictions"] += value is not None
            if value is None:
                assert actual == "", column
            else:
                assert actual and isclose(float(actual), value, rel_tol=1e-12, abs_tol=1e-12), column
        assert coverage.keys() == diagnostics.keys(), set(coverage).symmetric_difference(diagnostics)
        for column, value in diagnostics.items():
            totals["diagnostics_compared"] += 1
            assert int(coverage[column]) == value, (column, coverage[column], value)
    print(mode, "minimum run length", min_length, json.dumps(dict(totals), sort_keys=True))


def write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fields)
        writer.writeheader()
        writer.writerows(rows)


def prepare_subset(sources, scratch):
    cutoffs = []
    currency_codes = set()
    package_counts = Counter()
    for package in ("p1", "p2"):
        source = sources / package
        destination = scratch / "raw" / package
        entries = list(csv_rows(source / "account_currency.csv"))
        sizes = {entry["file"]: (source / entry["file"]).stat().st_size for entry in entries}

        def first(low, high, euro):
            candidates = (entry for entry in entries
                          if (entry["currency"] == "EUR") == euro
                          and low <= sizes[entry["file"]] < high)
            return min(candidates, key=lambda entry: sha256(entry["file"].encode()).digest())

        sample = [first(low, high, euro) for low, high in BANDS for euro in (True, False)]
        sample.append(first(1_500_000, 3_000_000, True))
        if package == "p2":
            sample.append(first(0, 60_000, False))
        package_counts[package] = len(sample)
        currency_codes.update(entry["currency"] for entry in sample)
        for entry in sample:
            filename = entry["file"]
            target = destination / filename
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source / filename, target)
            cutoffs.extend({"source_package": package, "player_id": entry["player_id"], "cutoff_utc": cutoff}
                           for cutoff in CUTOFFS)
        write_csv(destination / "account_currency.csv", sample[0], sample)
        shutil.copyfile(source / "README.md", destination / "README.md")
    write_csv(scratch / "cutoffs.csv", cutoffs[0], cutoffs)
    print("Selected histories", dict(package_counts), "distinct currencies", len(currency_codes))


def export_cli(scratch, mode, min_length=None):
    tag = "legacy" if min_length is None else "catch22"
    args = [sys.executable, "-m", "gambling_research.features.cli", "--raw-root", str(scratch / "raw"),
            "--out", str(scratch / f"{mode}-{tag}"), "--mode", mode]
    if mode == "explicit_cutoff":
        args.extend(("--cutoffs", str(scratch / "cutoffs.csv")))
    if min_length is None:
        args.append("--no-time-series")
    else:
        args.extend(("--time-series", "--catch22-min-length", str(min_length)))
    result = subprocess.run(args, cwd=WORKSPACE, capture_output=True, check=False)
    if result.returncode:
        raise SystemExit(f"Feature CLI failed for {mode} ({tag}), exit code {result.returncode}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=WORKSPACE / "data/raw",
                        help="Directory containing local p1 and p2 v4 packages")
    parser.add_argument("--min-length", type=int, default=24,
                        help="Minimum finite signal run length passed to catch22 export")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="ante-f2-smoke-", dir="/tmp") as tmp:
        scratch = Path(tmp)
        prepare_subset(args.raw_root, scratch)
        for mode in ("full_history", "explicit_cutoff"):
            export_cli(scratch, mode)
            export_cli(scratch, mode, args.min_length)
            verify(mode, scratch, args.raw_root, args.min_length)


if __name__ == "__main__":
    main()
