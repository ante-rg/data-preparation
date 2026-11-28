"""Single-scan, aggregate-only preflight on the admitted p1/p2 v4 snapshot."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import io
import json
from pathlib import Path
import resource
import sys
import time
import tomllib

from gambling_research.eda.coverage import ContinuityBreak, blocking_errors
from gambling_research.eda.sessions import _elapsed_nanoseconds
from gambling_research.normalization import money, timestamp

from audit.session_preflight_topology import build_topology, GAP_NS


ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/raw"
PROCESSED = ROOT / "data/processed"
BASELINE = PROCESSED / "features/provenance.json"
PACKAGES = ("p1", "p2")
NS = 1_000_000_000
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
OUTCOME = "selfexclusevOn"
AMBIGUOUS = {
    "WithdrawalReserved", "WithdrawalCancelled", "WithdrawalCorrection",
    "UnattributedWithdrawalCorrection", "LockedWithdrawals",
    "TournamentFee", "TournamentPrize", "FreeRound", "BetRefund",
}


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        stream.write(json_text(value))
    temporary.replace(path)


@dataclass
class History:
    times: list[int] = field(default_factory=list)
    types: list[str] = field(default_factory=list)
    orders: list[int] = field(default_factory=list)
    funding: list[str | None] = field(default_factory=list)
    financial: list[int] = field(default_factory=list)
    stakes: list[int | None] = field(default_factory=list)
    payouts: list[int | None] = field(default_factory=list)
    outcomes: list[int] = field(default_factory=list)
    kind_counts: Counter = field(default_factory=Counter)


@dataclass
class Aggregates:
    counts: Counter = field(default_factory=Counter)
    histograms: dict = field(default_factory=lambda: defaultdict(Counter))

    def add(self, key, value):
        self.histograms[key][value] += 1

    def merge(self, other):
        self.counts.update(other.counts)
        for name, histogram in other.histograms.items():
            self.histograms[name].update(histogram)

    def raw(self):
        return {"counts": self.counts, "histograms": self.histograms}

    @classmethod
    def from_raw(cls, raw):
        result = cls()
        result.counts.update(raw["counts"])
        for name, values in raw["histograms"].items():
            result.histograms[name].update({int(k): n for k, n in values.items()})
        return result


def native_cents(text):
    """Require exactly represented nonnegative v4 cents for structural signals."""
    integer, dot, fraction = text.partition(".")
    if not integer.isascii() or not integer.isdigit() or (
        dot and (not fraction.isascii() or not fraction.isdigit() or len(fraction) > 2)
    ):
        raise ValueError("Expected a nonnegative monetary amount with at most two fractional digits")
    value = 100 * int(integer) + (int(fraction.ljust(2, "0")) if dot else 0)
    if value > 2**51:
        raise ValueError("Round money exceeds the structural scanner's exact cent range")
    return value


def read_history(content, expected_id, columns, funding_sources):
    history = History()
    records = csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
    if next(records, []) != columns:
        raise ValueError("Unexpected history header")
    for index, row in enumerate(records):
        player, event_id, order, clock, kind, game, stake, payout, amount, _, funding = row
        if player != expected_id or not event_id.strip():
            raise ValueError("Mismatch in admitted history identity")
        instant = timestamp(clock)
        if instant is None:
            raise ValueError("Invalid admitted timestamp")
        history.times.append(_elapsed_nanoseconds(EPOCH, instant))
        history.types.append(kind)
        history.orders.append(int(order))
        history.kind_counts[kind] += 1
        if kind == "ROUND":
            if not game.strip() or funding not in funding_sources:
                raise ValueError("Mismatch in admitted ROUND eligibility")
            history.funding.append(funding)
            history.stakes.append(native_cents(stake))
            history.payouts.append(native_cents(payout))
        else:
            history.funding.append(None)
            history.stakes.append(None)
            history.payouts.append(None)
        sign = 0
        if kind == "DepositWithdraw":
            value = money(amount)
            if value is not None:
                sign = (value > 0) - (value < 0)
        if kind == OUTCOME:
            history.outcomes.append(index)
        history.financial.append(sign)
    return history


def count_topology(a, history, topology, known):
    counts = a.counts
    times = history.times
    sessions, round_sessions, blocks = topology.sessions, topology.round_sessions, topology.blocks
    counts["population/players"] += 1
    counts["population/source_events"] += len(times)
    counts["population/eligible_rounds"] += sum(s.rounds for s in round_sessions)
    counts["activity/sessions"] += len(sessions)
    counts["round_based/sessions"] += len(round_sessions)
    counts["blocks/continuous"] += len(blocks)
    counts["round_based/continuous_blocks"] += len(blocks)
    a.add("activity/sessions_per_player", len(sessions))
    a.add("round_based/sessions_per_player", len(round_sessions))
    a.add("comparison/activity_minus_round_sessions_per_player", len(sessions) - len(round_sessions))
    counts["population/players_with_activity_sessions"] += bool(sessions)
    counts["population/players_with_round_sessions"] += bool(round_sessions)
    counts["transitions/players_with_fewer_than_two_sessions"] += len(sessions) < 2
    counts["activity/first_source_order_not_one"] += bool(times and history.orders[0] != 1)
    for kind, n in history.kind_counts.items():
        counts[f"events/{kind}"] += n
    for position, mask in topology.barrier_reasons.items():
        counts["continuity/barrier_rows"] += 1
        counts[f"continuity/event_type/{history.types[position]}"] += 1
        for bit in ContinuityBreak:
            if mask & bit.value:
                counts[f"continuity/reason/{bit.name}"] += 1
    for session in round_sessions:
        a.add("round_based/duration_ns", times[session.last] - times[session.first])
        a.add("round_based/rounds_per_session", session.rounds)
    for block in blocks:
        length = len(block.round_indices)
        counts[f"blocks/{block.funding}/blocks"] += 1
        counts[f"blocks/{block.funding}/rounds"] += length
        a.add(f"blocks/{block.funding}/length", length)
    ambiguous = [
        i for i, kind in enumerate(history.types)
        if kind != "ROUND" and (kind in AMBIGUOUS or kind not in known or kind.startswith("GameAction:"))
    ]
    barriers = sorted(topology.barrier_reasons)
    outcome_times = [times[i] for i in history.outcomes]
    total_rounds = 0
    valid_links = 0
    previous = previous_funding = None
    for session in sessions:
        first, last = session.first, session.last
        duration = times[last] - times[first]
        funding = {blocks[i].funding for i in session.blocks}
        total_rounds += session.rounds
        a.add("activity/duration_ns", duration)
        a.add("activity/qualifying_events_per_session", session.rounds + session.financial)
        a.add("activity/source_rows_in_span_per_session", last - first + 1)
        a.add("activity/non_outcome_rows_in_span_per_session", last - first + 1
              - (bisect_right(history.outcomes, last) - bisect_left(history.outcomes, first)))
        a.add("activity/rounds_per_session", session.rounds)
        a.add("activity/blocks_per_session", len(session.blocks))
        a.add("activity/round_based_sessions_per_activity_session", len(session.round_sessions))
        counts["activity/qualifying_financial_events"] += session.financial
        counts["activity/financial_only"] += session.rounds == 0
        counts["activity/single_qualifying_event"] += session.rounds + session.financial == 1
        counts["activity/single_source_row_in_span"] += first == last
        counts["activity/multiple_funding"] += len(funding) > 1
        counts["activity/with_finance_and_rounds"] += bool(session.financial and session.rounds)
        counts[f"activity/left_boundary/{session.left_boundary}"] += 1
        counts[f"activity/right_boundary/{session.right_boundary}"] += 1
        counts["activity/both_inactivity_witnesses"] += (
            session.left_witness is not None and session.right_witness is not None)
        counts["activity/possible_censor_either_side"] += (
            session.left_witness is None or session.right_witness is None)
        boundary_rows = tuple(
            index for index in (session.left_barrier, session.right_barrier) if index is not None
        )
        counts["activity/adjacent_to_barrier"] += bool(boundary_rows)
        counts["activity/contains_barrier_row"] += bisect_left(barriers, first) < bisect_right(barriers, last)
        counts["activity/contains_ambiguous_row"] += bisect_left(ambiguous, first) < bisect_right(ambiguous, last)
        counts["activity/adjacent_to_ambiguous_barrier"] += any(
            history.types[i] in AMBIGUOUS or history.types[i] not in known
            or history.types[i].startswith("GameAction:") for i in boundary_rows
        )
        if session.rounds:
            first_round = round_sessions[session.round_sessions[0]].first
            last_round = round_sessions[session.round_sessions[-1]].last
            a.add("comparison/activity_duration_with_rounds_ns", duration)
            a.add("comparison/activity_round_span_ns", times[last_round] - times[first_round])
            a.add("comparison/activity_minus_round_span_ns", duration - (times[last_round] - times[first_round]))
        if len(session.round_sessions) > 1:
            counts["comparison/financially_merged_activity_sessions"] += 1
            counts["comparison/round_sessions_in_financial_merges"] += len(session.round_sessions)
            for p, q in zip(session.round_sessions, session.round_sessions[1:]):
                a.add("comparison/long_gaming_inactivity_in_activity_ns",
                      times[round_sessions[q].first] - times[round_sessions[p].last])
                counts["comparison/bridged_gaming_gaps_over_60m"] += 1
        for p, q in zip(session.blocks, session.blocks[1:]):
            left, right = blocks[p], blocks[q]
            if left.funding != right.funding:
                scope = "within_gaming_session" if left.round_session == right.round_session else "across_gaming_gap"
                counts[f"funding_changes/{scope}/{left.funding}_to_{right.funding}"] += 1
        if previous is not None:
            counts["transitions/potential_adjacent_pairs"] += 1
            if previous.segment == session.segment and previous.right_witness is not None:
                valid_links += 1
                counts["transitions/valid_recorded_pairs"] += 1
                a.add("transitions/end_to_start_gap_ns", times[first] - times[previous.last])
                counts["transitions/both_have_rounds"] += bool(previous.rounds and session.rounds)
                counts["transitions/shared_round_funding"] += bool(funding & previous_funding)
                counts["transitions/equal_nonempty_funding_sets"] += bool(funding and funding == previous_funding)
                counts["transitions/both_positive_duration"] += bool(
                    duration and times[previous.last] > times[previous.first])
                counts["transitions/destination_recorded_end_witness"] += session.right_witness is not None
                counts["transitions/both_recorded_end_witnesses"] += session.right_witness is not None
                counts["transitions/intervening_or_endpoint_timestamp_outcome"] += (
                    bisect_left(outcome_times, times[previous.last]) < bisect_right(outcome_times, times[first])
                )
            else:
                counts["transitions/unavailable_cross_continuity"] += 1
        previous, previous_funding = session, funding
    counts["continuity/players_with_barriers"] += bool(barriers)
    counts["transitions/players_without_valid_recorded_pair"] += not valid_links
    counts["transitions/players_with_two_or_more_but_no_valid_pair"] += len(sessions) >= 2 and not valid_links
    a.add("transitions/valid_pairs_per_player", valid_links)
    assert total_rounds == sum(len(block.round_indices) for block in blocks)
    assert all(topology.sessions[b.session].rounds for b in blocks)
    counts["activity/positive_deposit_events"] += history.financial.count(1)
    counts["activity/negative_withdrawal_events"] += history.financial.count(-1)
    counts["activity/nonextending_depositwithdraw_events"] += (
        history.kind_counts["DepositWithdraw"] - sum(s.financial for s in sessions)
    )


def count_outcomes(a, history, topology, filename_se):
    counts = a.counts
    times, events, outcomes = history.times, history.types, history.outcomes
    counts["outcomes/filename_se_players"] += filename_se
    counts["outcomes/players_with_recorded_activation"] += bool(outcomes)
    counts["outcomes/activation_rows"] += len(outcomes)
    counts["outcomes/filename_se_without_activation"] += filename_se and not outcomes
    counts["outcomes/activation_without_filename_se"] += bool(outcomes) and not filename_se
    if not outcomes:
        return
    counts["outcomes/players_with_multiple_activations"] += len(outcomes) > 1
    a.add("outcomes/activations_per_recorded_player", len(outcomes))
    first = outcomes[0]
    origin = times[first]
    a.add("outcomes/recorded_span_to_first_activation_ns", origin - times[0])
    a.add("outcomes/source_rows_before_first_activation", first)
    a.add("outcomes/recorded_span_after_first_activation_ns", times[-1] - origin)
    counts["outcomes/players_with_no_prior_source_rows"] += first == 0
    counts["outcomes/source_rows_tied_with_first_activation"] += (
        bisect_right(times, origin) - bisect_left(times, origin) - 1
    )
    earlier = confirmed_earlier = strictly_preconfirmed = later = on_same_clock = before_rounds = after_rounds = 0
    after_qualifying = 0
    for position in range(len(times)):
        if position < first:
            before_rounds += history.funding[position] is not None
        elif position > first:
            after_rounds += history.funding[position] is not None
            after_qualifying += bool(history.funding[position] is not None or history.financial[position])
            if events[position] != OUTCOME:
                counts["outcomes/source_rows_after_first_activation_excluding_activations"] += 1
    outcome_times = [times[i] for i in outcomes]
    for session in topology.sessions:
        start, end = session.first, session.last
        if end < first:
            earlier += 1
            confirmed_earlier += session.right_witness is not None and session.right_witness < first
            strictly_preconfirmed += session.right_witness is not None and times[session.right_witness] < origin
        elif start > first:
            later += 1
        else:
            counts["outcomes/sessions_straddling_first_activation_by_source"] += 1
        on_same_clock += times[start] <= origin <= times[end]
        lo, hi = bisect_left(outcomes, start), bisect_right(outcomes, end)
        counts["outcomes/sessions_straddling_any_activation_by_source"] += lo < hi
        counts["outcomes/activations_inside_session_by_source"] += hi - lo
        lo, hi = bisect_left(outcome_times, times[start]), bisect_right(outcome_times, times[end])
        counts["outcomes/sessions_intersecting_any_activation_utc"] += lo < hi
        counts["outcomes/activation_utc_session_intersections"] += hi - lo
    a.add("outcomes/prior_sessions_by_source", earlier)
    strictly_prior = sum(times[s.last] < origin for s in topology.sessions)
    a.add("outcomes/strictly_prior_sessions_by_utc", strictly_prior)
    a.add("outcomes/prior_sessions_with_pre_activation_end_witness_by_source", confirmed_earlier)
    a.add("outcomes/prior_sessions_with_strictly_earlier_end_witness_by_utc", strictly_preconfirmed)
    a.add("outcomes/post_sessions_by_source", later)
    a.add("outcomes/rounds_before_first_activation_by_source", before_rounds)
    a.add("outcomes/rounds_after_first_activation_by_source", after_rounds)
    a.add("outcomes/qualifying_events_after_first_activation_by_source", after_qualifying)
    counts["outcomes/prior_sessions_without_prior_end_witness"] += earlier - confirmed_earlier
    counts["outcomes/sessions_intersecting_first_activation_utc"] += on_same_clock
    counts["outcomes/players_with_no_prior_sessions"] += earlier == 0
    counts["outcomes/players_with_priors_but_no_prior_end_witness"] += earlier > 0 and confirmed_earlier == 0
    counts["outcomes/players_with_qualifying_activity_after_first_activation"] += after_qualifying > 0
    counts["outcomes/players_with_rounds_after_first_activation"] += after_rounds > 0
    counts["outcomes/qualifying_rows_after_first_activation"] += after_qualifying


def fixed_quantiles(values, seconds=False):
    if not values:
        return {"n": 0, "unit": "seconds" if seconds else "count"}
    n = sum(values.values())
    total = sum(v * c for v, c in values.items())
    points = {key: divmod((n - 1) * percent, 100) for key, percent in (
        ("p25", 25), ("median", 50), ("p75", 75), ("p90", 90), ("p95", 95), ("p99", 99)
    )}
    ranks = sorted({r + offset for r, frac in points.values() for offset in range(1 + bool(frac))})
    ordered = sorted(values)
    found = {}
    last = index = 0
    for value in ordered:
        last += values[value]
        while index < len(ranks) and ranks[index] < last:
            found[ranks[index]] = value
            index += 1
        if index == len(ranks):
            break
    scale = NS if seconds else 1
    result = {"n": n, "unit": "seconds" if seconds else "count", "min": ordered[0] / scale,
              "max": ordered[-1] / scale, "mean": total / n / scale, "sum": total / scale}
    for key, (rank, frac) in points.items():
        numerator = found[rank] * (100 - frac) + (found[rank + 1] * frac if frac else 0)
        result[key] = numerator / (100 * scale)
    return result


def exposure_rosters(lookup):
    """Collect traceable dedicated pilot histories. No player-level data is written."""
    from audit.f2_coverage_sensitivity import candidates
    from audit.sequence_topology_checks import deterministic_files
    from gambling_research.eda.report import select_plot_files

    f2 = {path.relative_to(RAW).as_posix() for _, _, _, _, path in candidates()}
    sources = {"F2 coverage sensitivity": f2}
    for package in PACKAGES:
        root = RAW / package
        catalog = [item for (pkg, _), item in lookup.items() if pkg == package]
        sizes = {item["file"]: item["path"].stat().st_size for item in catalog}
        by_name = sorted(catalog, key=lambda r: r["file"])
        by_size = sorted(catalog, key=lambda r: (sizes[r["file"]], r["file"]))
        def include(label, rows):
            sources.setdefault(label, set()).update(f"{package}/{row['file']}" for row in rows)

        include("F2 topology audit", deterministic_files(root))
        for condition in (True, False):
            include("Cutoff smoke audit", [r for r in by_name if r["file"].endswith("SE.csv") == condition][:3])
        quarter = len(by_size) // 4
        for ix in range(4):
            stratum = by_size[ix * quarter:(ix + 1) * quarter if ix < 3 else len(by_size)]
            for euro in (True, False):
                subset = [r for r in stratum if (r["currency"] == "EUR") == euro]
                first = sorted(subset, key=lambda r: sha256(f"f0f1-nov24/{package}/{r['file']}".encode()).digest())[:2]
                include("F0 F1 sampled audit", first)
        bands = [(low, high, euro) for low, high in ((60_000, 200_000), (200_000, 600_000),
                                                    (600_000, 1_500_000)) for euro in (True, False)]
        bands.append((1_500_000, 3_000_000, True))
        if package == "p2":
            bands.append((0, 60_000, False))
        for low, high, euro in bands:
            subset = (r for r in by_name if (r["currency"] == "EUR") == euro
                      and low <= sizes[r["file"]] < high)
            include("F2 smoke audit", [min(subset, key=lambda r: sha256(r["file"].encode()).digest())])
        validated = read_json(ROOT / f"reports/v4/{package}/validation.json")
        plotted = select_plot_files(validated, 20)
        include("EDA individual timelines", ({"file": file} for file in plotted))
    by_observation = {}
    for name, folder in (("F3 v1", "f3_pilot"), ("F3 v2", "f3_v2"), ("F4", "f4")):
        with (PROCESSED / folder / "observation_index.csv").open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        sources[name] = set()
        for row in rows:
            key = row["observation_id"]
            if "player_id" in row:
                package = row["source_package"]
                by_observation[key] = package + "/" + lookup[package, row["player_id"]]["file"]
            sources[name].add(by_observation[key])
    verified_f3 = read_json(PROCESSED / "f3_pilot/provenance.json")["raw_input_sha256"]
    if sources["F3 v1"] != set(verified_f3) or sources["F3 v2"] != sources["F4"]:
        raise ValueError("Traceable pilot rosters do not reconcile")
    return sources


def package_inputs(package, snapshot, lookup):
    report_path = ROOT / f"reports/v4/{package}/validation.json"
    validated = read_json(report_path)
    overall = validated["overall"]
    if (validated["metadata_issues"] or overall["duplicate_event_ids_across_dataset"]
            or overall["players_in_multiple_files"]):
        raise ValueError(f"Existing validation admission is inconclusive for {package}")
    catalog = {item["file"]: (player, item) for (pkg, player), item in lookup.items() if pkg == package}
    known = {name.removeprefix(f"{package}/") for name in snapshot if name.startswith(f"{package}/csv/")}
    reports = {item["file"]: item for item in validated["players"]}
    if set(reports) != known or set(catalog) != known:
        raise ValueError(f"Population roster differs from the validated snapshot for {package}")
    for name, report in reports.items():
        player, item = catalog[name]
        if (report["metadata_issues"] or report["structural_issues"] or blocking_errors(report)
                or report["player_ids"] != [player] or report["currency"] != item["currency"]
                or report["sha256"] != snapshot[f"{package}/{name}"]
                or report["complete_rounds"] != report["event_types"].get("ROUND", 0)):
            raise ValueError(f"Input validation and baseline admission differ for {package}")
    return reports, catalog


def scan_package(package):
    from gambling_research.features.export import package_catalog
    from audit.session_preflight_structural import accumulate_structural

    started = time.monotonic()
    cpu_started = time.process_time()
    snapshot = read_json(BASELINE)["raw_input_sha256"]
    _, lookup = package_catalog(RAW, PACKAGES)
    unique_players = {player for _, player in lookup}
    if len(unique_players) != len(lookup):
        raise ValueError("Provider account IDs are not unique across these observed histories")
    for pkg in PACKAGES:
        for name in ("README.md", "account_currency.csv"):
            if digest(RAW / pkg / name) != snapshot[f"{pkg}/{name}"]:
                raise ValueError(f"The prior admission no longer applies to {pkg}/{name}")
    reports, catalog = package_inputs(package, snapshot, lookup)
    validation = tomllib.loads((ROOT / "config/validation_v4.toml").read_text(encoding="utf-8"))
    eda = tomllib.loads((ROOT / "config/eda_v4.toml").read_text(encoding="utf-8"))
    known = set(validation["known_event_types"])
    breaks = set(eda["additional_continuity_break_types"])
    funding_sources = set(validation["funding_sources"])
    if OUTCOME not in known or OUTCOME in breaks or eda["observation_start"] or eda["observation_end"]:
        raise ValueError("Preflight requires full histories and self-exclusion kept out of continuity rules")
    rosters = exposure_rosters(lookup)
    dedicated = set().union(*rosters.values())
    totals = Aggregates()
    stage = set()

    for index, (name, report) in enumerate(sorted(reports.items()), 1):
        player, item = catalog[name]
        content = item["path"].read_bytes()
        if sha256(content).hexdigest() != report["sha256"]:
            raise ValueError(f"Input changed since verified corpus admission in {package}")
        history = read_history(content, player, validation["required_columns"], funding_sources)
        del content
        if (len(history.times) != report["rows"] or sum(history.kind_counts.values()) != report["rows"]
                or history.kind_counts != report["event_types"]):
            raise ValueError(f"Event count mismatch against admitted corpus in {package}")
        topology = build_topology(history.times, history.types, history.orders, history.funding,
                                  history.financial, known, breaks)
        count_topology(totals, history, topology, known)
        count_outcomes(totals, history, topology, filename_se=Path(name).stem.endswith("SE"))
        f4_counts = accumulate_structural(
            totals.counts, totals.histograms, times_ns=history.times, stakes=history.stakes,
            payouts=history.payouts, blocks=topology.blocks, n_sessions=len(topology.sessions),
        )
        outcome = "activation_recorded" if history.outcomes else "no_activation_recorded"
        currency = item["currency"]
        totals.counts[f"currencies/{currency}/players"] += 1
        totals.counts[f"currencies/{currency}/players_with_positive_round_stake"] += any(history.stakes)
        for key, value in f4_counts.items():
            if "/all/" in key:
                totals.counts[f"currencies/{currency}/{key}"] += value
        key = f"{package}/{name}"
        for pilot, roster in rosters.items():
            if key in roster:
                totals.counts[f"exposure/{pilot}/accounts"] += 1
        stage.add(key)
        totals.counts[f"split/{outcome}/players"] += 1
        totals.counts[f"split/{outcome}/dedicated_pilot_exposed"] += key in dedicated
        if index % 500 == 0:
            print(f"{package}: {index:,} verified histories, "
                  f"{totals.counts['population/source_events']:,} events", flush=True)
    if stage != {f"{package}/{name}" for name in reports}:
        raise ValueError("Incomplete package scan")
    if totals.counts["population/source_events"] != sum(r["rows"] for r in reports.values()):
        raise ValueError("Corpus event totals do not reconcile")
    if totals.counts["population/eligible_rounds"] != sum(r["complete_rounds"] for r in reports.values()):
        raise ValueError("Corpus ROUND totals do not reconcile")
    performance = {"wall_seconds": time.monotonic() - started, "cpu_seconds": time.process_time() - cpu_started,
                   "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}
    print(f"{package}: {len(reports):,} histories complete, {performance['wall_seconds']:.2f}s", flush=True)
    return totals, performance


def source_snapshot():
    paths = (
        "audit/session_architecture_preflight.py", "audit/session_preflight_topology.py",
        "audit/session_preflight_structural.py", "audit/f2_coverage_sensitivity.py",
        "audit/sequence_topology_checks.py", "audit/prior_findings.py", "audit/real_cutoff_smoke.py",
        "audit/time_series_smoke.py", "src/gambling_research/eda/report.py",
        "config/eda_v4.toml", "config/validation_v4.toml",
        "reports/v4/p1/validation.json", "reports/v4/p2/validation.json",
        "data/processed/features/provenance.json",
        "data/processed/f3_pilot/provenance.json", "data/processed/f3_v2/provenance.json",
        "data/processed/f3_pilot/observation_index.csv", "data/processed/f3_v2/observation_index.csv",
        "data/processed/f4/provenance.json", "data/processed/f4/observation_index.csv",
        "src/gambling_research/normalization.py", "src/gambling_research/eda/sessions.py",
        "src/gambling_research/eda/coverage.py", "src/gambling_research/features/export.py",
        "src/gambling_research/features/time_series.py", "src/gambling_research/features/f4_data.py",
    )
    return {name: digest(ROOT / name) for name in paths}


def metric_description(aggregates):
    c = aggregates.counts
    session_count = c["activity/sessions"]
    attributes = (
        "financial_only", "single_qualifying_event", "multiple_funding", "with_finance_and_rounds",
        "adjacent_to_barrier", "contains_barrier_row", "contains_ambiguous_row",
        "adjacent_to_ambiguous_barrier", "possible_censor_either_side", "both_inactivity_witnesses",
    )
    proportions = {name: c[f"activity/{name}"] / session_count for name in attributes}
    return {
        "counts": dict(c),
        "distributions": {name.removesuffix("_ns") + ("_seconds" if name.endswith("_ns") else ""):
                          fixed_quantiles(values, seconds=name.endswith("_ns"))
                          for name, values in aggregates.histograms.items()},
        "session_proportions": proportions,
    }


def check_reconciliation(a):
    c = a.counts
    h = a.histograms
    n = c["activity/sessions"]
    if (c["activity/sessions"] != c["round_based/sessions"] + c["activity/financial_only"]
            - c["comparison/bridged_gaming_gaps_over_60m"]):
        raise ValueError("Activity and round session counts do not reconcile")
    if (c["transitions/potential_adjacent_pairs"] != n - c["population/players_with_activity_sessions"]
            or c["transitions/potential_adjacent_pairs"] != c["transitions/valid_recorded_pairs"]
            + c["transitions/unavailable_cross_continuity"]):
        raise ValueError("Recorded transitions do not reconcile")
    if (sum(h["activity/duration_ns"].values()) != n
            or sum(h["round_based/duration_ns"].values()) != c["round_based/sessions"]
            or sum(k * v for k, v in h["activity/rounds_per_session"].items()) != c["population/eligible_rounds"]):
        raise ValueError("Session distributions do not reconcile")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan")
    scan.add_argument("--package", choices=PACKAGES, required=True)
    scan.add_argument("--checkpoint", type=Path, required=True)
    merge = sub.add_parser("merge")
    merge.add_argument("--checkpoints", type=Path, required=True)
    merge.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    output = (args.checkpoint if args.command == "scan" else args.out).resolve()
    if output.is_relative_to(RAW.resolve()) or output.exists():
        parser.error("Output must be new and outside the raw-data directory")
    snapshot = source_snapshot()
    if args.command == "scan":
        aggregated, performance = scan_package(args.package)
        check_reconciliation(aggregated)
        write_json(output, {"package": args.package, "snapshot": snapshot, "performance": performance,
                            **aggregated.raw()})
        return
    total = Aggregates()
    packages = {}
    checkpoint_hashes = {}
    for package in PACKAGES:
        checkpoint = args.checkpoints / f"{package}.json"
        partial = read_json(checkpoint)
        if partial["package"] != package or partial["snapshot"] != snapshot:
            raise ValueError(f"Invalid or incompatible intermediate package checkpoint for {package}")
        checkpoint_hashes[package] = digest(checkpoint)
        a = Aggregates.from_raw(partial)
        check_reconciliation(a)
        total.merge(a)
        packages[package] = metric_description(a) | {"performance": partial["performance"]}
    check_reconciliation(total)
    write_json(output, {
        "schema_version": 1,
        "scope": "aggregate-only full-population descriptive architecture preflight",
        "timing_policy": {
            "activity_gap_seconds": GAP_NS // NS, "gaming_gap_seconds": GAP_NS // NS,
            "gaming_compatibility_sensitivity_seconds": 1800, "split_on_strictly_greater_gap": True,
            "extend": ["complete ROUND", "nonzero signed DepositWithdraw"],
            "retain_existing_continuity_barriers": True, "coverage": "unverified",
            "activation_order": "source position including UTC ties",
            "quantile_method": "linear rank (n-1)*p evaluated on exact integer histograms",
            "f2": "structural eligibility and backend-length ceilings only, no calls to catch22",
            "f4": "structural eligibility given fitted currency support, no fit or inference",
        },
        "population": metric_description(total),
        "packages": packages,
        "provenance": {"source_and_evidence_sha256": snapshot, "package_checkpoint_sha256": checkpoint_hashes,
                       "runtime": sys.version.split()[0],
                       "raw_snapshot_verified_against": "data/processed/features/provenance.json",
                       "individual_raw_digests_emitted": False},
    })


if __name__ == "__main__":
    main()
