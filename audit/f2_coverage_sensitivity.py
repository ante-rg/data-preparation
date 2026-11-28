"""Independent, aggregate-only coverage and run weighting experiments on local v4 CSVs."""

from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import file_digest, sha256
from importlib.metadata import version
from itertools import groupby, pairwise
import json
from math import isclose, isfinite, sqrt
from pathlib import Path
from statistics import median
import sys
import tomllib

from pycatch22 import catch22_all


ROOT = Path(__file__).resolve().parents[1]
FUNDS = ("REAL", "BONUS", "MIXED")
SIGNALS = ("stake", "net_result", "stake_change", "inter_round_seconds", "payout_ratio")
GAPS = (15, 30, 60)
MINIMA = (8, 24, 48)
CUTOFFS = tuple(datetime.fromisoformat(day + "T00:00:00+00:00")
                for day in ("2026-03-01", "2026-09-01"))
DAYS = (7, 14, 30)
POLICIES = ("strict", "bridge_reconciliation", "pool_funding")
STUDY_GAP, STUDY_MIN = 30, 24
PREFIX = "f2-coverage-v1"
RECONCILIATION_ONLY = {"configured:balance_reconciliation"}


def toml(path):
    with (ROOT / path).open("rb") as stream:
        return tomllib.load(stream)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def candidates():
    for package in ("p1", "p2"):
        root = ROOT / "data" / "raw" / package
        currency = {row["file"]: row["currency"] for row in rows(root / "account_currency.csv")}
        paths = sorted((path.stat().st_size, path.relative_to(root).as_posix())
                       for path in root.glob("csv/*/*.csv"))
        assert set(currency) == {name for _, name in paths}
        for band in range(5):
            members = paths[len(paths) * band // 5:len(paths) * (band + 1) // 5]
            picked = sorted(members, key=lambda item: sha256(
                f"{PREFIX}|{package}|{item[1]}".encode()).digest())[:24]
            for size, name in picked:
                yield package, band + 1, currency[name], size, root / name


def read_history(path, known, configured):
    times, events = [], []
    flags = Counter()
    seen_ids = set()
    previous_order = None
    for row in rows(path):
        time = datetime.fromisoformat(row["timestamp"])
        order = int(row["event_order"])
        kind = row["event_type"]
        event_id = row["event_id"]
        assert time.utcoffset() == timedelta(0) and (not times or time >= times[-1])
        assert previous_order is None or order > previous_order
        assert row["player_id"].strip() and event_id.strip() and event_id not in seen_ids
        seen_ids.add(event_id)
        reasons = set()
        if kind.startswith("GameAction:"):
            reasons.add("residual")
        elif kind not in known:
            reasons.add("unknown")
        if kind in configured:
            reasons.add(f"configured:{kind}")
        if previous_order is not None and order != previous_order + 1:
            flags["order_gaps"] += 1
        if times and time == times[-1]:
            flags["timestamp_ties"] += 1
        point = None
        if kind == "ROUND":
            stake, payout = Decimal(row["bet_amount"]), Decimal(row["win_amount"])
            fund = row["funding_source"]
            assert row["game_id"].strip() and fund in FUNDS
            assert stake.is_finite() and payout.is_finite() and min(stake, payout) >= 0
            flags[f"rounds_{fund}"] += 1
            flags["zero_stakes"] += stake == 0
            point = (time, fund, stake, payout)
        flags.update(reasons)
        times.append(time)
        events.append((order, reasons, point))
        previous_order = order
    flags["events"] = len(events)
    return times, events, flags


def windows(times, events):
    yield "full", events
    for cutoff in CUTOFFS:
        end = bisect_left(times, cutoff)
        for days in DAYS:
            start = bisect_left(times, cutoff - timedelta(days=days))
            yield f"{cutoff.date()}/{days}", events[start:end]


def blocks(events, gap, policy):
    previous_order = None
    previous_round = None
    interrupted = False
    by_funding = defaultdict(list)
    diagnostics = Counter()
    for order, reasons, point in events:
        order_gap = previous_order is not None and order != previous_order + 1
        boundary = reasons or order_gap
        if policy == "bridge_reconciliation" and reasons == RECONCILIATION_ONLY and not order_gap:
            boundary = False
        interrupted |= bool(boundary)
        diagnostics["barrier_rows"] += bool(boundary)
        previous_order = order
        if point is None:
            continue
        time, fund, _, _ = point
        fund_key = "ALL" if policy == "pool_funding" else fund
        new_session = (previous_round is None or interrupted
                       or time - previous_round[0] > timedelta(minutes=gap))
        switch = previous_round is not None and fund != previous_round[1]
        diagnostics["rounds"] += 1
        diagnostics["round_sessions"] += new_session
        diagnostics["funding_switches_within_session"] += switch and not new_session
        diagnostics["continuity_round_session_splits"] += previous_round is not None and interrupted
        diagnostics["time_only_round_session_splits"] += previous_round is not None and not interrupted and new_session
        if new_session or (switch and policy != "pool_funding"):
            by_funding[fund_key].append([])
            diagnostics["blocks"] += 1
        by_funding[fund_key][-1].append(point)
        previous_round = point
        interrupted = False
    return by_funding, diagnostics


def signal_runs(blocks_for_fund):
    channels = defaultdict(list)
    missing = Counter()
    for block in blocks_for_fund:
        _, _, stake, payout = block[0]
        channels_for_block = ([float(stake)], [float(payout - stake)], [None], [None],
                              [float(payout / stake) if stake > 0 else None])
        for previous, current in pairwise(block):
            time, _, stake, payout = current
            change = float((stake - previous[2]) / previous[2]) if previous[2] > 0 else None
            seconds = (time - previous[0]).total_seconds()
            payout_ratio = float(payout / stake) if stake > 0 else None
            for channel, value in zip(channels_for_block,
                                      (float(stake), float(payout - stake), change, seconds, payout_ratio)):
                channel.append(value)
        for name, channel in zip(SIGNALS, channels_for_block):
            for undefined, run in groupby(channel, key=lambda sample: sample is None):
                samples = tuple(run)
                if undefined:
                    missing[name] += len(samples)
                else:
                    channels[name].append(samples)
    return channels, missing


def estimate(values, cache, names):
    if values not in cache:
        result = catch22_all(values, catch24=False, mask_nans=False)
        assert result["names"] == names
        cache[values] = result["values"]
    return cache[values]


def run_stats(finite_runs, lengths, missing, event_count, round_count, minimum, cache, names):
    stats = Counter(observations=1, observed_funding=bool(lengths), total_rounds=sum(lengths),
                    blocks=len(lengths), observed_samples=sum(map(len, finite_runs)), missing_samples=missing)
    assert stats["observed_samples"] + missing == stats["total_rounds"]
    assert round_count <= event_count
    eligible = []
    mask = 0
    for run in finite_runs:
        if len(run) < minimum:
            stats["short_runs"] += 1
        elif min(run) == max(run):
            stats["constant_runs"] += 1
        else:
            values = estimate(run, cache, names)
            eligible.append((len(run), values))
            for i, value in enumerate(values):
                if isfinite(value):
                    mask |= 1 << i
                    stats["finite_estimates"] += 1
                else:
                    stats[f"backend_nonfinite:{names[i]}"] += 1
    stats["evaluated_runs"] = len(eligible)
    stats["finite_cells"] = mask.bit_count()
    stats["positive_coverage"] = bool(mask)
    stats["all_22_available"] = mask.bit_count() == len(names)
    stats["evaluated_observations"] = bool(eligible)
    stats["fragmented_despite_enough_rounds"] = sum(lengths) >= minimum and max(lengths, default=0) < minimum
    if mask:
        reason = "available"
    elif not event_count:
        reason = "no_recorded_events"
    elif not round_count:
        reason = "events_but_no_eligible_rounds"
    elif not lengths:
        reason = "funding_absent"
    elif not finite_runs:
        reason = "no_finite_samples"
    elif max(lengths) < minimum:
        reason = "blocks_too_short"
    elif not eligible and not stats["constant_runs"]:
        reason = "finite_runs_too_short_after_missing"
    elif not eligible:
        reason = "all_length_eligible_runs_constant"
    else:
        reason = "backend_all_nonfinite"
    stats[f"reason:{reason}"] += 1
    for i, name in enumerate(names):
        if mask & (1 << i):
            stats[f"characteristic_available:{name}"] += 1
    return stats, eligible, mask


def weighted_median(pairs):
    pairs = sorted(pairs)
    total = sum(length for _, length in pairs)
    cumulative = 0
    for index, (value, length) in enumerate(pairs):
        cumulative += length
        if 2 * cumulative == total:
            return (value + pairs[index + 1][0]) / 2
        if 2 * cumulative > total:
            return value
    raise AssertionError("Expected at least one run")


def compare_weighting(eligible, names, accumulator):
    for index, name in enumerate(names):
        pairs = [(values[index], length) for length, values in eligible if isfinite(values[index])]
        if len(pairs) < 2:
            continue
        unweighted = median(value for value, _ in pairs)
        weighted = weighted_median(pairs)
        longest = max(length for _, length in pairs)
        shortest = min(length for _, length in pairs)
        disparity = "10x_or_more" if longest >= 10 * shortest else "under_10x"
        accumulator[(name, "all")].append(abs(unweighted - weighted))
        accumulator[(name, disparity)].append(abs(unweighted - weighted))


def backend_sweep(names):
    probes = {"irregular": lambda i: ((i * i + 11 * i) % 39) + sqrt(i + 1) / 9,
              "two_level": lambda i: float(i % 7 in (0, 1)),
              "ramp": float}
    results = {}
    for probe, function in probes.items():
        finite_at = defaultdict(list)
        for length in range(8, 161):
            values = estimate(tuple(function(i) for i in range(length)), {}, names)
            for name, value in zip(names, values):
                if isfinite(value):
                    finite_at[name].append(length)
        results[probe] = {name: [[group[0][1], group[-1][1]] for group in
                                 (list(items) for _, items in groupby(enumerate(values),
                                                                     key=lambda item: item[1] - item[0]))]
                          for name, values in finite_at.items()}
    return results


def main():
    assert version("pycatch22") == "1.0.2"
    known = set(toml("config/validation_v4.toml")["known_event_types"])
    configured = set(toml("config/eda_v4.toml")["additional_continuity_break_types"])
    names = catch22_all(list(range(24)), catch24=False, mask_nans=False)["names"]
    assert len(names) == len(set(names)) == 22
    inventory, participation, settings, topology, weights = (defaultdict(Counter) for _ in range(5))
    weighting_values = defaultdict(list)
    alternatives = defaultdict(Counter)
    highest_block_length = defaultdict(int)
    sample_digest = sha256()
    for package, band, currency, size, path in candidates():
        times, events, history_stats = read_history(path, known, configured)
        with path.open("rb") as stream:
            sample_digest.update(file_digest(stream, "sha256").digest())
        for key in ("all", package, f"{package}/size{band}"):
            inventory[key].update(history_stats)
            inventory[key].update({"histories": 1, "file_bytes": size, f"currency:{currency}": 1})
        cache = {}
        for window, observation in windows(times, events):
            mode = "full" if window == "full" else "cutoff"
            comparison = {}
            comparison_values = {}
            strata = tuple(dict.fromkeys((mode, window, f"{mode}/{package}", f"{mode}/{package}/size{band}")))
            for policy in POLICIES:
                for gap in GAPS if policy == "strict" else (STUDY_GAP,):
                    by_funding, diagnostics = blocks(observation, gap, policy)
                    round_count = diagnostics["rounds"]
                    topology[(mode, policy, gap)].update(diagnostics)
                    if policy == "strict" and gap == STUDY_GAP:
                        for key in strata:
                            participation[key].update(observations=1, recorded_events=bool(observation),
                                                      eligible_rounds=bool(round_count))
                    combined = defaultdict(int)
                    for fund in ("ALL",) if policy == "pool_funding" else FUNDS:
                        fund_blocks = by_funding[fund]
                        lengths = list(map(len, fund_blocks))
                        block_key = (mode, policy, gap, fund)
                        highest_block_length[block_key] = max(highest_block_length[block_key], max(lengths, default=0))
                        channels, missing = signal_runs(fund_blocks)
                        for signal in SIGNALS:
                            for minimum in MINIMA if policy == "strict" else (STUDY_MIN,):
                                stats, eligible, mask = run_stats(channels[signal], lengths, missing[signal],
                                                                 len(observation), round_count, minimum, cache, names)
                                settings[(mode, policy, gap, minimum, fund, signal)].update(stats)
                                combined[minimum] += stats["finite_cells"]
                                if minimum == STUDY_MIN:
                                    if gap == STUDY_GAP:
                                        comparison[policy, fund, signal] = mask
                                    if policy != "pool_funding":
                                        comparison_values[policy, gap, fund, signal] = {
                                            i: median(values[i] for _, values in eligible if isfinite(values[i]))
                                            for i in range(len(names)) if mask & (1 << i)
                                        }
                                    if policy == "strict" and gap == STUDY_GAP:
                                        compare_weighting(eligible, names, {
                                            (name, group): weighting_values[(mode, fund, signal, name, group)]
                                            for name in names for group in ("all", "10x_or_more", "under_10x")
                                        })
                    for minimum, cells in combined.items():
                        for key in strata:
                            weights[(key, policy, gap, minimum)].update(
                                observations=1, observations_with_any_feature=bool(cells), finite_cells=cells)
            for signal in SIGNALS:
                strict_union = 0
                for fund in FUNDS:
                    strict = comparison["strict", fund, signal]
                    bridged = comparison["bridge_reconciliation", fund, signal]
                    strict_union |= strict
                    alternatives[mode, "bridge_reconciliation", fund, signal].update(
                        added=(bridged & ~strict).bit_count(), lost=(strict & ~bridged).bit_count())
                    for label, before, after in (
                        ("bridge_reconciliation", ("strict", STUDY_GAP), ("bridge_reconciliation", STUDY_GAP)),
                        ("strict_gap_15_to_60", ("strict", 15), ("strict", 60)),
                    ):
                        base = comparison_values[(*before, fund, signal)]
                        variant = comparison_values[(*after, fund, signal)]
                        shared = base.keys() & variant.keys()
                        alternatives[mode, label, fund, signal].update(
                            comparable=len(shared), changed=sum(not isclose(base[i], variant[i], rel_tol=1e-12,
                                                                            abs_tol=1e-12) for i in shared))
                pooled = comparison["pool_funding", "ALL", signal]
                alternatives[mode, "pool_vs_funding_union", "ALL", signal].update(
                    added=(pooled & ~strict_union).bit_count(), lost=(strict_union & ~pooled).bit_count(),
                    strict_cells=strict_union.bit_count(), pooled_cells=pooled.bit_count())

    weighting = {key: {"compared": len(values), "changed_abs_gt_1e-12": sum(
        not isclose(value, 0, abs_tol=1e-12) for value in values),
        "median_absolute_difference": median(values), "max_absolute_difference": max(values)}
        for key, values in weighting_values.items() if values}

    def flatten(values):
        return {"|".join(map(str, key)): value for key, value in values.items()}

    print(json.dumps({"python": sys.version.split()[0], "pycatch22": version("pycatch22"),
                      "ordered_sample_content_digest": sample_digest.hexdigest(),
                      "sample": inventory, "observation_activity": participation,
                      "coverage_by_setting": flatten(settings), "topology": flatten(topology),
                      "highest_block_length": flatten(highest_block_length),
                      "overall_and_stratified": flatten(weights), "alternative_cell_changes": flatten(alternatives),
                      "weighting": flatten(weighting), "backend_sweep_finite_length_ranges": backend_sweep(names)},
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
