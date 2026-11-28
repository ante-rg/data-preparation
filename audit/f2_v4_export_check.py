"""Compare normal F2 exporter output with the independent raw-v4 audit oracle."""

from collections import Counter
import csv
from hashlib import file_digest
from itertools import pairwise
import json
from math import isclose, isfinite
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory

from pycatch22 import catch22_all

from f2_coverage_sensitivity import (
    CUTOFFS, FUNDS, ROOT, SIGNALS, STUDY_MIN, blocks, candidates, read_history,
    rows, run_stats, signal_runs, toml, windows,
)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def stage(directory):
    part = Counter()
    selected = {"p1": set(), "p2": set()}
    for package, band, _, _, original in candidates():
        part[package, band] += 1
        if part[package, band] % 6 != 1:
            continue
        package_directory = directory / package
        relative = original.relative_to(ROOT / "data" / "raw" / package)
        path = package_directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, path)
        assert digest(path) == digest(original)
        selected[package].add(relative.as_posix())
    accounts = {}
    for package, paths in selected.items():
        metadata = [row for row in rows(ROOT / "data" / "raw" / package / "account_currency.csv")
                    if row["file"] in paths]
        with (directory / package / "account_currency.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(metadata[0]))
            writer.writeheader()
            writer.writerows(metadata)
        for row in metadata:
            accounts[package, row["player_id"]] = directory / package / row["file"]
    return accounts


def export(raw, output, enabled, cutoff_file=None):
    command = [sys.executable, "-m", "gambling_research.features.cli", "--raw-root", str(raw),
               "--out", str(output), "--time-series" if enabled else "--no-time-series"]
    if cutoff_file is not None:
        command.extend(("--mode", "explicit_cutoff", "--cutoffs", str(cutoff_file)))
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    assert result.returncode == 0, "CLI export failed on the staged sample"


def expected_for_row(events, gap, cache, names):
    by_fund, topology = blocks(events, gap, "strict")
    diagnostics = dict(eligible_rounds=topology["rounds"], round_sessions=topology["round_sessions"],
                       round_blocks=topology["blocks"], continuity_boundaries=topology["barrier_rows"],
                       order_gap_events=sum(right[0] != left[0] + 1 for left, right in pairwise(events)),
                       residual_game_action_events=sum("residual" in flags for _, flags, _ in events),
                       unknown_event_type_events=sum("unknown" in flags for _, flags, _ in events),
                       configured_barrier_events=sum(any(flag.startswith("configured:") for flag in flags)
                                                     for _, flags, _ in events),
                       ineligible_round_events=0)
    predictors = {}
    for fund in FUNDS:
        fund_blocks = by_fund[fund]
        lengths = list(map(len, fund_blocks))
        diagnostics[f"{fund}_blocks"] = len(lengths)
        diagnostics[f"{fund}_rounds"] = sum(lengths)
        diagnostics[f"{fund}_max_block_rounds"] = max(lengths, default=0)
        channels, missing = signal_runs(fund_blocks)
        for signal in SIGNALS:
            channel = channels[signal]
            stats, eligible, mask = run_stats(channel, lengths, missing[signal], len(events),
                                             topology["rounds"], STUDY_MIN, cache, names)
            stem = f"{fund}_{signal}"
            for key in ("observed_samples", "missing_samples", "short_runs", "constant_runs",
                        "evaluated_runs", "finite_estimates"):
                diagnostics[f"{stem}_{key}"] = stats[key]
            diagnostics[f"{stem}_max_finite_run_length"] = max(map(len, channel), default=0)
            diagnostics[f"{stem}_available_characteristics"] = mask.bit_count()
            for i, name in enumerate(names):
                predictors[f"time_series__{stem}__{name}__median"] = (
                    median(values[i] for _, values in eligible if isfinite(values[i]))
                    if mask & (1 << i) else None
                )
    return predictors, diagnostics


def verify(enabled, disabled, accounts):
    provenance = json.loads((enabled / "provenance.json").read_text())
    assert all(digest(enabled / filename) == expected
               for filename, expected in provenance["artifacts_sha256"].items())
    assert provenance["time_series"]["package_version"] == "1.0.2"
    dictionary = json.loads((enabled / "feature_dictionary.json").read_text())
    names = catch22_all(list(range(24)), catch24=False, mask_nans=False)["names"]
    assert len(dictionary["feature_sets"]["time_series"]) == 330
    assert len(dictionary["feature_sets"]["combined"]) == 513
    assert len(dictionary["time_series_coverage"]["columns"]) == 138
    for file in ("observation_index.csv", "baseline.csv", "loss_deposit.csv", "win_response.csv"):
        assert digest(enabled / file) == digest(disabled / file), file
    known = set(toml("config/validation_v4.toml")["known_event_types"])
    configured = set(toml("config/eda_v4.toml")["additional_continuity_break_types"])
    totals = Counter(byte_identical_legacy_tables=4)
    streams = [rows(enabled / f"{stem}.csv") for stem in
               ("observation_index", "time_series", "time_series_coverage", "combined")]
    streams.append(rows(disabled / "combined.csv"))
    previous = None
    for index, f2, coverage, combined, baseline in zip(*streams, strict=True):
        key = index["source_package"], index["player_id"]
        if key != previous:
            times, events, _ = read_history(accounts[key], known, configured)
            by_window = dict(windows(times, events))
            cache = {}
            previous = key
        window = (f'{index["cutoff_utc"][:10]}/{index["window_days"]}' if index["cutoff_utc"] else "full")
        events = by_window[window]
        assert int(index["observed_event_count"]) == len(events)
        assert index["coverage_status"] == "unverified"
        gap = int(float(index["session_gap_minutes"]))
        expected, diagnostics = expected_for_row(events, gap, cache, names)
        assert int(index["observed_round_count"]) == diagnostics["eligible_rounds"]
        for item in (f2, coverage, combined, baseline):
            assert item.pop("observation_id") == index["observation_id"]
        assert not (set(f2) & set(baseline) or set(coverage) & set(combined))
        assert combined == baseline | f2
        assert list(f2) == dictionary["feature_sets"]["time_series"] and f2.keys() == expected.keys()
        assert list(coverage) == dictionary["time_series_coverage"]["columns"]
        assert {name: int(value) for name, value in coverage.items()} == diagnostics
        for name, wanted in expected.items():
            actual = f2[name]
            if wanted is None:
                assert actual == "", name
            else:
                assert actual and isclose(float(actual), wanted, rel_tol=1e-12, abs_tol=1e-12), name
        totals.update(observations=1, f2_cells=len(f2), diagnostic_cells=len(coverage),
                      nonblank_f2_cells=sum(value != "" for value in f2.values()),
                      legacy_values_in_union=len(baseline), empty_observations=not events)
    return totals


def main():
    with TemporaryDirectory(prefix="ante-f2-v4-export-audit-") as scratch:
        root = Path(scratch)
        raw = root / "raw"
        accounts = stage(raw)
        assert len(accounts) == 40
        cutoff_file = root / "cutoffs.csv"
        with cutoff_file.open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("source_package", "player_id", "cutoff_utc"))
            for package, player in sorted(accounts):
                for cutoff in CUTOFFS:
                    writer.writerow((package, player, cutoff.isoformat()))
        for mode, cutoffs in (("full", None), ("cutoff", cutoff_file)):
            on, off = root / (mode + "-on"), root / (mode + "-off")
            export(raw, on, True, cutoffs)
            export(raw, off, False, cutoffs)
            totals = verify(on, off, accounts)
            assert totals["observations"] == (120 if mode == "full" else 720)
            print(mode, json.dumps(dict(totals), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
