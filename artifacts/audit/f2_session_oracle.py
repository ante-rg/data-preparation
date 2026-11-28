"""Independently verify F2 session artifacts and replay a small locked Training subset."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import replace
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
from importlib.metadata import distribution
import io
from itertools import combinations, groupby, pairwise
import json
import math
from shutil import copytree
from pathlib import Path
from statistics import fmean, stdev
import struct
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pyarrow as pa
from pycatch22 import catch22_all

from audit.f0_session_oracle import (
    COMMON, COMMON_SHA, FUNDINGS, LOCK, LOCK_SHA, RESTRICTED, ROOT, ROSTER_SHA,
    Source, checked_bytes, policy, read_json, require, verified_table,
)


FAMILIES = {"F0": ("f0-pilot-v1-verified", "a1f942f9327cabbab69e399023f50110ceee3cb9aff192f0de283844ba8a0e64"),
            "F1": ("f1-pilot-v1", "0de6e8ec7743be1889b5b318d5b7399b9e4dce04348fcc506fab0bf9d506efaf")}
POLICIES = {"A": "game-independent-v1", "B": "game-aware-v1"}
METHODS = ("unweighted", "sample_count", "sqrt_count")
VARIANTS = {f"{name}{n}": (name, method) for name in POLICIES for n, method in enumerate(METHODS, 1)}
SIGNALS = ("stake", "net_result", "stake_change", "inter_round_seconds", "payout_ratio")
CHARACTERISTICS = (
    "DN_HistogramMode_5", "DN_HistogramMode_10", "DN_OutlierInclude_p_001_mdrmd",
    "DN_OutlierInclude_n_001_mdrmd", "CO_FirstCrossing_acf_1e_pointOfCrossing", "CO_FirstMin_ac",
    "SP_Summaries_fft_area_5_1", "SP_Summaries_fft_wq_50", "FC_LocalSimple_mean3_stde",
    "FC_LocalSimple_mean1_taurat", "MD_pNN_pnn40", "SB_BinaryStats_mean_longstretch1",
    "SB_BinaryStats_diff_longstretch0", "SB_MotifThree_quantile_hh", "CO_HistogramAMI_even_5bin_ami2",
    "CO_trev_1_num", "IN_AutoMutualInfoStats_40_gaussian_fmmi", "SB_TransitionMatrix_quantile_3_ac_sumdiagcov",
    "PD_PeriodicityWang_th0_01", "CO_Embed2_Dist_tau_d_expfit_meandiff",
    "SC_FluctAnal_2_rsrangefit_50_1_logi_prop_r1", "SC_FluctAnal_2_dfa_50_1_2_logi_prop_r1",
)
FLOORS = dict(zip(CHARACTERISTICS[-2:], (40, 79), strict=True))
LENGTHS = (8, 24, 40, 48, 79)
RUN_IDENTITY = ("player_id", "session_id", "block_id", "funding_source", "signal", "first_position", "last_position",
                "first_source_order", "last_source_order", "predecessor_position", "finite_samples",
                "source_sha256", "samples_sha256", "configuration_sha256", "backend_sha256")
CHANNELS = tuple((fund, signal) for fund in FUNDINGS for signal in SIGNALS)
STATE_FIELDS = [f"{fund}_{signal}__{characteristic}" for fund, signal in CHANNELS for characteristic in CHARACTERISTICS]
STATE_COVERAGE = [f"contributing_runs__{name}" for name in STATE_FIELDS]
TRANSITION = [f"abs_change__{name}" for name in STATE_FIELDS]
TRANSITION_COVERAGE = [f"availability__{name}" for name in STATE_FIELDS]
TABLES = {
    "states": ("session_id", STATE_FIELDS), "state_coverage": ("session_id", STATE_COVERAGE + [
        "financial_only", "available_characteristics"]),
    "transitions": ("transition_id", TRANSITION),
    "transition_coverage": ("transition_id", TRANSITION_COVERAGE + ["available_characteristics"]),
}


def sha_payload(payload):
    return sha256(payload).hexdigest()


def canonical(value, *, indented):
    options = {"indent": 2} if indented else {"separators": (",", ":"), "ensure_ascii": True}
    return (json.dumps(value, sort_keys=True, allow_nan=False, **options) + "\n").encode()


def equal(actual, expected, detail, *, exact=False):
    if isinstance(expected, dict):
        require(isinstance(actual, dict) and set(actual) >= set(expected), detail)
        for key, value in expected.items():
            equal(actual[key], value, f"{detail}.{key}", exact=exact)
    elif isinstance(expected, float) and not exact:
        require(actual is not None and math.isclose(actual, expected, rel_tol=3e-13, abs_tol=3e-14), detail)
    else:
        require(actual == expected, detail)


def verify_inputs():
    common_dir = (COMMON / ".current").resolve(strict=True)
    common_manifest = read_json(common_dir / "provenance.json", COMMON_SHA)
    lock = read_json(LOCK / "manifest.json", LOCK_SHA)
    roster_path = RESTRICTED / "pilot-v1/pilot_roster.json"
    roster = read_json(roster_path, ROSTER_SHA)
    accounts = {row["player_id"]: row for row in read_json(LOCK / "roster.json",
                lock["artifacts_sha256"]["roster.json"])["accounts"]}
    locked = {row["player_id"]: row for row in verified_table(LOCK, "splits", lock).to_pylist()}
    selected = roster["selected_player_ids"]
    common = {name: verified_table(common_dir, name, common_manifest).to_pylist()
              for name in ("players", "sessions", "gaming_blocks", "session_links", "splits")}
    require(len(selected) == len(set(selected)) == 240 and len(accounts) == len(locked) == 10_000,
            "Roster counts or duplicate identities")
    require(selected == [row["player_id"] for row in common["players"]] ==
            [row["player_id"] for row in common["splits"]]
            and all(row["split"] == "train" and locked[row["player_id"]] == row for row in common["splits"])
            and roster["split_manifest_sha256"] == common_manifest["split_manifest"]["sha256"] == LOCK_SHA,
            "Exact ordered Training membership")
    require((len(common["sessions"]), len(common["gaming_blocks"]), len(common["session_links"]),
             sum(row["structurally_eligible"] for row in common["session_links"]),
             sum(row["source_event_count"] for row in common["players"]),
             sum(row["eligible_round_count"] for row in common["players"]),
             sum(row["financial_only"] for row in common["sessions"]))
            == (2083, 3231, 1843, 1807, 697402, 693343, 19), "Common pilot counts")
    preserved = 0
    for family, (name, fingerprint) in FAMILIES.items():
        directory = (RESTRICTED / name / ".current").resolve(strict=True)
        manifest = read_json(directory / "provenance.json", fingerprint)
        require(manifest["family"] == family, "Accepted family identifier")
        for artifact, expected in manifest["artifacts_sha256"].items():
            checked_bytes(directory / artifact, expected)
            preserved += 1
    source_set = [[key, accounts[key]["source_sha256"]] for key in selected]
    return common, common_manifest, selected, accounts, locked, sha_payload(canonical(source_set, indented=False)), preserved


def verify_cache(directory, digest, common, common_manifest, selected, accounts, source_digest):
    cache_dir = directory / "cache"
    require(not cache_dir.is_symlink() and cache_dir.is_dir(), "Cache uses an immutable directory")
    manifest = read_json(cache_dir / "provenance.json", digest)
    require((cache_dir / "provenance.sha256").read_text().strip() == digest
            and manifest["format_version"] == "f2-session-run-cache-v1", "Cache identity and pin")
    binding = manifest["input_binding"]
    equal(binding, {
        "common_generation": {"id": common_manifest["generation_id"], "sha256": COMMON_SHA},
        "locked_split_sha256": LOCK_SHA, "training_roster_sha256": ROSTER_SHA,
        "ordered_training_source_sha256": source_digest, "training_account_count": 240,
        "scope": "training_only_pilot", "accepted_family_sha256": {key: value[1] for key, value in FAMILIES.items()},
        "segmentation_policies": POLICIES, "minimum_finite_run_length": 24, "backend_version": "1.0.2",
    }, "Cache source binding")
    artifacts = manifest["artifacts_sha256"]
    require(set(artifacts) == {"runs.parquet", "extraction.json", "block_diagnostics.json", "game_switching.json",
                               "schema_dictionary.json"}, "Cache complete artifact inventory")
    checks = Counter(cache_artifacts=len(artifacts))
    for path, fingerprint in manifest["source_fingerprints"].items():
        checked_bytes(ROOT / path, fingerprint)
        checks["cache_source_fingerprints"] += 1
    calculations = manifest["calculation"]
    backend = distribution("pycatch22")
    require(backend.version == "1.0.2" and calculations["backend"]["version"] == backend.version,
            "Installed and recorded catch22 versions")
    for path, fingerprint in calculations["backend"]["artifacts_sha256"].items():
        checked_bytes(backend.locate_file(path), fingerprint)
        checks["backend_files"] += 1
    for name in ("configuration", "backend"):
        require(sha_payload(canonical(calculations[name], indented=True)) == calculations[f"{name}_sha256"],
                "Cache sub-fingerprint")
    equal(calculations["configuration"], {"catch24": False, "mask_nans": False, "minimum_run_length": 24,
          "structural_length_thresholds": list(LENGTHS), "minimum_characteristic_lengths": FLOORS,
          "characteristics": list(CHARACTERISTICS)}, "Pinned catch22 configuration")
    checked_bytes(ROOT / "src/gambling_research/features/time_series.py",
                  calculations["configuration"]["legacy_wrapper_sha256"])
    table = verified_table(cache_dir, "runs", manifest)
    dictionary = read_json(cache_dir / "schema_dictionary.json", artifacts["schema_dictionary.json"])
    require(dictionary["identity_fields"] == list(RUN_IDENTITY)
            and table.column_names == [item["name"] for item in dictionary["fields"]]
            and table.column_names[-22:] == list(CHARACTERISTICS), "Cache schema and signal definitions")
    by_block = {row["block_id"]: row for row in common["gaming_blocks"]}
    by_key = defaultdict(list)
    buffer = table.to_pylist()
    ids = set()
    counts = Counter()
    for row in buffer:
        pid, bid = row["player_id"], row["block_id"]
        block = by_block[bid]
        precedes = row["predecessor_position"]
        require(pid in selected and row["source_sha256"] == accounts[pid]["source_sha256"]
                and all(row[field] == block[field] for field in ("player_id", "session_id", "funding_source"))
                and block["first_round_position"] <= row["first_position"] <= row["last_position"] <= block["last_round_position"]
                and block["first_round_source_order"] <= row["first_source_order"] <= row["last_source_order"] <= block["last_round_source_order"]
                and (precedes is None or block["first_round_position"] <= precedes < row["first_position"])
                and ((precedes is not None) == (row["signal"] in {"stake_change", "inter_round_seconds"}))
                and row["policies"] in (["A"], ["B"], ["A", "B"]), "Run source, range or policy binding")
        require(row["signal"] != "inter_round_seconds" or row["policies"] == ["A", "B"], "Pace cache reuse")
        id_material = [manifest["format_version"], *(row[field] for field in RUN_IDENTITY)]
        require(row["run_id"] not in ids and row["run_id"] == sha_payload(canonical(id_material, indented=True))
                and all(row[f"{field}_sha256"] == calculations[f"{field}_sha256"]
                        for field in ("configuration", "backend")), "Unique semantic cache identity")
        ids.add(row["run_id"])
        status = row["status"]
        n = row["finite_samples"]
        require(status in {"short", "constant", "evaluated"} and (status == "short") == (n < 24)
                and 0 < n <= min(block["round_count"], row["last_position"] - row["first_position"] + 1),
                "Run size or eligibility")
        finite = length_unavailable = backend_nonfinite = 0
        for name in CHARACTERISTICS:
            value = row[name]
            if status != "evaluated" or n < FLOORS.get(name, 24):
                require(value is None, "Ineligible feature estimate")
                length_unavailable += status == "evaluated"
            elif value is None:
                backend_nonfinite += 1
            else:
                require(math.isfinite(value), "Nonfinite value in cache")
                finite += 1
        equal(row, {"finite_estimates": finite, "length_unavailable_estimates": length_unavailable,
                    "backend_nonfinite_estimates": backend_nonfinite}, "Cache diagnostic accounting")
        by_key[bid].append(row)
        counts.update(total_requests=len(row["policies"]), repeated_runs=len(row["policies"]) - 1,
                      catch22_calls=int(status == "evaluated"), unique_runs=1, length_unavailable_estimates=length_unavailable,
                      backend_nonfinite_estimates=backend_nonfinite,
                      reused_catch22_calls=int(status == "evaluated" and len(row["policies"]) > 1),
                      constant_runs=int(status == "constant"), short_runs=int(status == "short"))
    require(len(buffer) == manifest["row_count"] == counts["unique_runs"], "Cache run count")
    extraction = read_json(cache_dir / "extraction.json", artifacts["extraction.json"])
    equal(extraction["cache"], dict(counts), "Reported run reuse counts", exact=True)
    block_rows = read_json(cache_dir / "block_diagnostics.json", artifacts["block_diagnostics.json"])
    by_diagnostic = {}
    for diagnostic in block_rows:
        block = by_block[diagnostic["block_id"]]
        signal, segmentation = diagnostic["signal"], diagnostic["policy"]
        key = (block["block_id"], segmentation, signal)
        require(key not in by_diagnostic and signal in SIGNALS and segmentation in POLICIES
                and all(block[field] == diagnostic[field] for field in ("player_id", "session_id", "funding_source"))
                and diagnostic["sequences"] == diagnostic["game_boundaries"] + 1
                and diagnostic["observed_samples"] + diagnostic["missing_samples"] == block["round_count"]
                and diagnostic["missing_samples"] == diagnostic["undefined_samples"] + diagnostic["invalid_samples"],
                "Block diagnostics identity and finite/missing sequence accounting")
        require(sum(row["finite_samples"] for row in by_key[block["block_id"]]
                    if row["signal"] == signal and segmentation in row["policies"]) == diagnostic["observed_samples"],
                "Cache runs cover every observed block sample")
        if segmentation == "A" or signal == "inter_round_seconds":
            require(diagnostic["game_boundaries"] == 0, "Control and pace have no game reset")
        by_diagnostic[key] = diagnostic
    require(len(by_diagnostic) == len(by_block) * len(SIGNALS) * len(POLICIES), "Complete block diagnostics")
    games = read_json(cache_dir / "game_switching.json", artifacts["game_switching.json"])
    checks.update(cache_rows=len(buffer), block_diagnostics=len(block_rows))
    return manifest, buffer, by_key, by_diagnostic, games, counts, checks


def expected_signals(source, positions, mode, signal):
    # Derive each sample from the observed round, the preceding compatible round
    # and exact rational money. A missing sample does not remove the source round.
    samples = []
    predecessor = None
    game_boundaries = 0
    for pos in positions:
        _, game, stake, payout = source.rounds[pos]
        if predecessor is not None and mode == "B" and signal != "inter_round_seconds":
            if source.rounds[predecessor][1] != game:
                game_boundaries += 1
                samples.append(("break", None, None, None))
                predecessor = None
        prev_stake = None if predecessor is None else source.rounds[predecessor][2]
        leads = None
        if signal == "stake":
            value = stake
        elif signal == "net_result":
            value = payout - stake
        elif signal == "payout_ratio":
            value = payout / stake if stake > 0 else None
        elif signal == "stake_change":
            value = stake / prev_stake - 1 if prev_stake is not None and prev_stake > 0 else None
            leads = predecessor
        else:
            value = Fraction(source.clock[pos] - source.clock[predecessor], 10**9) if predecessor is not None else None
            leads = predecessor
        predecessor = pos
        if value is None:
            samples.append(("undefined", pos, leads, None))
            continue
        try:
            result = float(value)
        except OverflowError:
            result = math.inf
        if math.isfinite(result) and (result != 0 or value == 0):
            samples.append(("finite", pos, leads, result))
        else:
            samples.append(("invalid", pos, leads, None))

    runs = [list(group) for kind, group in groupby(samples, key=lambda item: item[0] == "finite") if kind]
    counts = Counter(row[0] for row in samples)
    diagnostic = {"policy": mode, "signal": signal, "observed_samples": counts["finite"],
                  "missing_samples": counts["invalid"] + counts["undefined"], "invalid_samples": counts["invalid"],
                  "undefined_samples": counts["undefined"], "sequences": game_boundaries + 1,
                  "game_boundaries": game_boundaries}
    return runs, diagnostic


def numerical_run(source, run):
    values = [row[3] for row in run]
    return {
        "first_position": run[0][1], "last_position": run[-1][1], "predecessor_position": run[0][2],
        "first_source_order": source.order[run[0][1]], "last_source_order": source.order[run[-1][1]],
        "finite_samples": len(run), "samples_sha256": sha_payload(struct.pack(f">{len(run)}d", *values)),
        "status": "short" if len(run) < 24 else "constant" if len(set(values)) == 1 else "evaluated",
    }, values


def estimate_direct(values):
    peak = max(map(abs, values))
    if peak < 1e-100 or peak > 1e100:
        shift = math.frexp(peak)[1]
        values = [math.ldexp(value, -shift) for value in values]
    observed = catch22_all(values, catch24=False, mask_nans=False)
    require(observed["names"] == list(CHARACTERISTICS), "Independent backend characteristic identity")
    return {name: value if math.isfinite(value) else None
            for name, value in zip(CHARACTERISTICS, observed["values"], strict=True)}


def sample_selected(common, selected, accounts):
    players = {row["player_id"]: row for row in common["players"]}
    finance = Counter(row["player_id"] for row in common["sessions"] if row["financial_only"])
    mixed = Counter()
    for row in common["sessions"]:
        mixed[row["player_id"]] += row["mixed_round_count"]
    chosen = []
    for package in ("p1", "p2"):
        candidates = [key for key in selected if accounts[key]["source_package"] == package
                      and players[key]["source_event_count"] <= 12_000]
        for rank in (lambda key: (-finance[key], players[key]["source_event_count"]),
                     lambda key: (-mixed[key], -players[key]["source_event_count"]),
                     lambda key: (accounts[key]["currency"] == "EUR", -players[key]["source_event_count"])):
            chosen.append(min((key for key in candidates if key not in chosen), key=lambda key: (*rank(key), key)))
    return chosen


def verify_sample_game_distributions(actual, pairs):
    count = 0
    for funding in FUNDINGS:
        for switched, name in ((False, "same_game"), (True, "game_change")):
            accepted = [pair for pair in pairs if pair[2] == funding and pair[3] == switched]
            by_account = defaultdict(list)
            for player, currency, fund, change, prior, delta, seconds in accepted:
                by_account[player].append((currency, prior, delta, seconds))
            stats = actual["funding"][funding]["adjacent_pair_groups"][name]
            changes = sum(pair[5] != 0 for pair in accepted)
            equal_account = fmean(sum(delta != 0 for _, _, delta, _ in records) / len(records)
                                  for records in by_account.values()) if by_account else None
            equal(stats, {"pairs": len(accepted), "stake_changes": changes,
                          "accounts_with_pairs": len(by_account),
                          "zero_denominator_exclusions": sum(pair[4] <= 0 for pair in accepted),
                          "stake_change_fraction": changes / len(accepted) if accepted else None,
                          "equal_account_stake_change_fraction": equal_account},
                  "Raw independent game-group rates and denominator")
            observed = stats["distributions"]
            metrics = {
                "elapsed_seconds": (lambda record: record[3]),
                "relative_stake_change": (lambda record: record[2] / record[1] if record[1] > 0 else None),
                "absolute_relative_stake_change": (lambda record: abs(record[2]) / record[1] if record[1] > 0 else None),
            }
            summaries = [(observed[metric], extract) for metric, extract in metrics.items()]
            for currency, report in observed["absolute_native_stake_change_by_currency"].items():
                summaries.append((report, lambda record, currency=currency: abs(record[2]) if record[0] == currency else None))
            for report, extract in summaries:
                clusters = [[float(value) for record in records if (value := extract(record)) is not None]
                            for records in by_account.values()]
                clusters = [cluster for cluster in clusters if cluster]
                stream = [value for cluster in clusters for value in cluster]
                equal(report, {"observations": len(stream), "accounts": len(clusters)}, "Independent game distribution denominators")
                if not clusters:
                    equal(report, {"record_weighted": None, "equal_account_weighted": None}, "Empty game distribution")
                else:
                    quantities = independently_distribute(stream)
                    weights = defaultdict(Fraction)
                    for cluster in clusters:
                        mass = Fraction(1, len(cluster))
                        for value in cluster:
                            weights[value] += mass
                    cumulative = Fraction()
                    targets = {label: Fraction(fraction) * len(clusters)
                               for label, fraction in (("p25", ".25"), ("median", ".5"), ("p75", ".75"),
                                                       ("p90", ".9"), ("p95", ".95"), ("p99", ".99"))}
                    empirical = {"min": min(weights), "max": max(weights), "mean": fmean(fmean(group) for group in clusters)}
                    for value, weight in sorted(weights.items()):
                        cumulative += weight
                        for label, target in targets.items():
                            if cumulative >= target and label not in empirical:
                                empirical[label] = value
                    equal(report, {
                        "record_weighted": {key: quantities[key] for key in empirical},
                        "equal_account_weighted": empirical,
                    }, "Independent game quantiles and mean by weighting")
                count += 1
    return count


def replay_sample(common, selected, accounts, locked, run_groups, diagnostics):
    from gambling_research.features.f2_game_analysis import GameSwitchAnalysis
    from gambling_research.features.f2_session_signals import Round

    known, barriers = policy()
    counts = Counter()
    game_implementation = GameSwitchAnalysis()
    game_pairs = []
    for key in sample_selected(common, selected, accounts):
        require(key in selected and locked[key]["split"] == "train", "Raw replay is locked Training only")
        account = accounts[key]
        package = account["source_package"]
        require(package in {"p1", "p2"}, "Provider contract")
        package_path = ROOT / "data/raw" / package
        path = (package_path / account["relative_path"]).resolve(strict=True)
        require(path.is_relative_to((package_path / "csv").resolve(strict=True)), "History within admitted provider scope")
        payload = checked_bytes(path, account["source_sha256"])
        rows = list(csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))))
        require(all(row["player_id"] == account["provider_id"] for row in rows), "Sampled source ownership")
        source = Source.parse(rows, known, barriers)
        sessions = {row["session_id"]: row for row in common["sessions"] if row["player_id"] == key}
        blocks = [row for row in common["gaming_blocks"] if row["player_id"] == key]
        covered = []
        replayed = {}
        counts.update(accounts=1, source_events=len(rows), eligible_rounds=len(source.rounds), sessions=len(sessions),
                      gaming_blocks=len(blocks))
        counts[f"accounts_{package}"] += 1
        for block in blocks:
            bid = block["block_id"]
            begin, end = block["first_round_position"], block["last_round_position"]
            positions = [i for i in range(begin, end + 1) if i in source.rounds]
            owning = sessions[block["session_id"]]
            require(owning["first_event_position"] <= begin <= end <= owning["last_event_position"]
                    and positions[0] == begin and positions[-1] == end and len(positions) == block["round_count"]
                    and source.order[begin] == block["first_round_source_order"]
                    and source.order[end] == block["last_round_source_order"]
                    and all(source.rounds[i][0] == block["funding_source"] for i in positions)
                    and source.continuity[begin] == source.continuity[end]
                    and all(source.clock[b] - source.clock[a] <= 3600 * 10**9 for a, b in pairwise(positions)),
                    "Independent raw-to-block linkage")
            covered.extend(positions)
            game_implementation.observe_block(account["currency"], block, [
                Round(pos, source.order[pos], source.clock[pos], source.rounds[pos][1],
                      Decimal(rows[pos]["bet_amount"]), Decimal(rows[pos]["win_amount"]))
                for pos in positions
            ])
            for left, right in pairwise(positions):
                _, first_game, first_stake, _ = source.rounds[left]
                _, next_game, next_stake, _ = source.rounds[right]
                game_pairs.append((key, account["currency"], block["funding_source"], first_game != next_game,
                                   first_stake, next_stake - first_stake,
                                   Fraction(source.clock[right] - source.clock[left], 10**9)))
            counts.update(compatible_adjacent_pairs=len(positions) - 1,
                          adjacent_timestamp_ties=sum(source.clock[a] == source.clock[b] for a, b in pairwise(positions)),
                          adjacent_game_changes=sum(source.rounds[a][1] != source.rounds[b][1]
                                                    for a, b in pairwise(positions)))
            for mode in POLICIES:
                for signal in SIGNALS:
                    runs, expected = expected_signals(source, positions, mode, signal)
                    equal(diagnostics[bid, mode, signal], expected, "Independent raw missingness and segmentation")
                    cached = [row for row in run_groups[bid] if row["signal"] == signal and mode in row["policies"]]
                    cached.sort(key=lambda row: row["first_position"])
                    require(len(cached) == len(runs), "Independent source run count")
                    counts["block_signal_diagnostics"] += 1
                    for run, actual in zip(runs, cached, strict=True):
                        identity, values = numerical_run(source, run)
                        equal(actual, identity, f"Source-to-signal sample SHA for {mode}.{signal}", exact=True)
                        counts["source_aligned_run_memberships"] += 1
                        counts["source_signal_samples"] += len(run)
                        rid = actual["run_id"]
                        if identity["status"] == "evaluated":
                            if rid not in replayed:
                                replayed[rid] = estimate_direct(values)
                            equal(actual, replayed[rid], "Direct catch22 estimate")
                            counts["direct_estimate_comparisons"] += len(CHARACTERISTICS)
                            counts["direct_unavailable_estimates"] += sum(v is None for v in replayed[rid].values())
        counts["unique_direct_catch22_calls"] += len(replayed)
        game_implementation.finish_account(list(sessions.values()))
        require(covered == list(source.rounds), "Sampled accepted blocks partition all eligible rounds")
    counts["independent_game_distributions"] = verify_sample_game_distributions(game_implementation.report(), game_pairs)
    return dict(counts)


def squarefree_root(lengths):
    """Return the square-free basis coefficients, factoring only the approved sample counts."""
    result = Counter()
    for length in lengths:
        for coefficient in range(math.isqrt(length), 0, -1):
            factor, remainder = divmod(length, coefficient ** 2)
            if remainder == 0:
                result[factor] += coefficient
                break
    return result


def independently_weighted(ordered, method):
    """Use exact integer weights and independent Decimal radical comparisons."""
    if not ordered:
        return None
    if len(ordered) == 1:
        return ordered[0][0]
    with localcontext() as arithmetic:
        arithmetic.prec = 75
        values, lengths = zip(*sorted(ordered), strict=True)
        if method == "sqrt_count":
            weights = [Decimal(length).sqrt() for length in lengths]
        elif method == "sample_count":
            weights = lengths
        else:
            weights = [1] * len(values)
        total, cumulative = sum(weights), 0
        for index, (value, weight) in enumerate(zip(values, weights, strict=True), 1):
            cumulative += weight
            comparison = 2 * cumulative - total
            if method == "sqrt_count" and abs(comparison) < Decimal("1e-60"):
                if squarefree_root(lengths[:index]) == squarefree_root(lengths[index:]):
                    comparison = 0
                else:
                    # The pilot sample-count comparisons are well within this precision.
                    require(comparison != 0, "Independent radical weights require more precision")
            if comparison > 0:
                return value
            if comparison == 0:
                return float((Fraction(value) + Fraction(values[index])) / 2)
    raise AssertionError("Independent median never reached half-weight")


def verify_synthetic():
    from audit.common_session_pilot import _load_training_view
    from gambling_research.features.f2_session_cache import RunCache, aggregate_estimates
    from gambling_research.features.f2_session_signals import Round, segment_block

    def run_lookup(runs, mode, signal):
        return [run for run in runs if run.policy == mode and run.signal == signal]

    source = [Round(i, i + 1, nanos, game, Decimal(stake), Decimal(payout))
              for i, (game, stake, payout, nanos) in enumerate(
                  [("a", 2, 2, 0), ("a", 4, 0, 0), ("b", 1, 3, 4), ("b", 0, 0, 15),
                   ("b", 5, 0, 20), ("a", 10, 20, 21), ("a", 8, 5, 22)])]
    runs, coverage = segment_block(source)
    expected = {
        ("A", "stake"): [(2, 4, 1, 0, 5, 10, 8)],
        ("B", "stake"): [(2, 4), (1, 0, 5), (10, 8)],
        ("B", "net_result"): [(0, -4), (2, 0, -5), (10, -3)],
        ("A", "stake_change"): [(1, -.75, -1), (1, -.2)],
        ("B", "stake_change"): [(1,), (-1,), (-.2,)],
        ("A", "inter_round_seconds"): [(0, 4e-9, 11e-9, 5e-9, 1e-9, 1e-9)],
        ("B", "inter_round_seconds"): [(0, 4e-9, 11e-9, 5e-9, 1e-9, 1e-9)],
        ("B", "payout_ratio"): [(1, 0), (3,), (0,), (2, .625)],
    }
    for (mode, signal), want in expected.items():
        require([run.values for run in run_lookup(runs, mode, signal)] == want,
                "Hand-derived zero, ties, reset or A–B–A values")
    reset = next(row for row in coverage if row["policy"] == "B" and row["signal"] == "stake_change")
    equal(reset, {"game_boundaries": 2, "undefined_samples": 4, "observed_samples": 3}, "Hand-derived reset coverage")
    require([run.predecessor_position for run in run_lookup(runs, "B", "stake_change")] == [0, 2, 5],
            "No cross-game stake comparison")
    monetary = {"unweighted": 4., "sample_count": 10., "sqrt_count": 10.}
    for method in METHODS:
        require(aggregate_estimates([(2., 24), (4., 36), (10., 124), (None, 300)], method) == monetary[method]
                and aggregate_estimates([(9., 40)], method) == 9.
                and aggregate_estimates([], method) is None
                and aggregate_estimates([(4., 32), (10., 32)], method) == 7., "Hand-derived median decisions")
    require(aggregate_estimates([(2., 32), (4., 72), (10., 200)], "sqrt_count") == 7.,
            "Exact half-total square-root tie with unequal weights")
    require(aggregate_estimates([(2., 24), (4., 36), (10., 60)], "sample_count") == 7.,
            "Exact half-total integer tie with unequal weights")
    synthetic = [Round(i, i + 1, i * 1000, "a", Decimal(i + 1), Decimal((i * i) % 50)) for i in range(84)]
    scaled = [replace(row, stake=row.stake * 8, payout=row.payout * 8) for row in synthetic]
    normal, _ = segment_block(synthetic)
    amplified, _ = segment_block(scaled)
    for signal in SIGNALS:
        left, = run_lookup(normal, "A", signal)
        right, = run_lookup(amplified, "A", signal)
        equal(estimate_direct(list(left.values)), estimate_direct(list(right.values)), "Positive-scale catch22 invariance")
    block = dict(player_id="synthetic", session_id="fixture", block_id="block", funding_source="REAL")
    cache = RunCache()
    for count in (24, 40, 79):
        for mode in ("A", "B"):
            run = SimpleNamespace(policy=mode, signal="stake", first_position=count, last_position=2 * count - 1,
                                  first_source_order=count + 1, last_source_order=2 * count, predecessor_position=None,
                                  values=tuple(float(i) for i in range(1, count + 1)))
            cache.add(block, run, source_sha256="a" * 64)
    for row in cache.rows():
        length = row["finite_samples"]
        require(row["policies"] == ["A", "B"] and
                (row[CHARACTERISTICS[-1]] is not None) == (length == 79) and
                (row[CHARACTERISTICS[-2]] is not None) == (length >= 40), "Characteristic-specific length contracts")
        if length == 24:
            require(row["PD_PeriodicityWang_th0_01"] == 0
                    and row["IN_AutoMutualInfoStats_40_gaussian_fmmi"] == 12, "Finite backend fallbacks retained")
    require(cache.statistics()["catch22_calls"] == cache.statistics()["reused_catch22_calls"] == 3,
            "Synthetic one backend evaluation per semantic input")
    for split in ("validation", "internal_test"):
        with patch("audit.common_session_pilot.load_file") as sentinel:
            try:
                _load_training_view(SimpleNamespace(rows={"fixture": {"player_id": "fixture", "split": split}}),
                                    "fixture", None, None, None)
            except ValueError:
                require(not sentinel.called, "Held-out membership checked before raw source access")
            else:
                raise AssertionError("Held-out history admitted")
    return {"signal_group_assertions": len(expected), "independent_weight_cases": 14,
            "positive_scale_signals": len(SIGNALS), "direct_length_cases": 3, "heldout_access_rejections": 2}


def verify_families(directory, manifest_pins, analysis, analysis_digest, cache_manifest, cache_digest,
                    common, common_manifest, source_digest):
    tables_by_family = {}
    source_checks = family_artifacts = dictionary_fields = ordered_rows = 0
    eligible_links = [row for row in common["session_links"] if row["structurally_eligible"]]
    for variant, (mode, method) in VARIANTS.items():
        root = (directory / f"F2-{variant}").resolve(strict=True)
        variant_dir = (root / ".current").resolve(strict=True)
        require(variant_dir.parent == root / ".generations", "Family generation directory")
        manifest_sha = manifest_pins[f"F2-{variant}"]["manifest_sha256"]
        manifest = read_json(variant_dir / "provenance.json", manifest_sha)
        require((variant_dir / "provenance.sha256").read_text().strip() == manifest_sha
                and manifest["format_version"] == "session-feature-family-v1"
                and manifest["generation_id"] == variant_dir.name and manifest["family"] == "F2"
                and manifest["family_version"] == f"session-catch22-v1-{variant}", "Family generation identity")
        require(manifest["common_generation"] == cache_manifest["input_binding"]["common_generation"]
                and manifest["locked_split_sha256"] == LOCK_SHA and manifest["scope"] == common_manifest["scope"]
                and manifest["training_input_binding"] == cache_manifest["input_binding"],
                "Family verifies common, locked split, source and roster consistency with cache")
        equal(manifest["configuration"], {
            "representation": f"F2-{variant}", "segmentation": POLICIES[mode], "aggregation": method,
            "minimum_finite_run_length": 24, "structural_length_thresholds": list(LENGTHS),
            "backend": "pycatch22", "backend_version": "1.0.2", "catch24": False, "mask_nans": False,
        }, "Approved family configuration")
        require(manifest["training_cache_dependency"] == {
            "format": cache_manifest["format_version"], "relative_path": "../cache",
            "manifest_sha256": cache_digest, "runs_sha256": cache_manifest["artifacts_sha256"]["runs.parquet"],
        }, "Exact verified run cache dependency")
        for fingerprint, digest in manifest["source_fingerprints"].items():
            if fingerprint == "ordered_training_histories":
                require(digest == source_digest, "Published source history fingerprint")
            elif fingerprint == "training_roster":
                require(digest == ROSTER_SHA, "Published roster fingerprint")
            else:
                checked_bytes(ROOT / fingerprint, digest)
            source_checks += 1
        artifacts = manifest["artifacts_sha256"]
        require(set(artifacts) == {"analysis.json", "feature_dictionary.json", *(name + ".parquet" for name in TABLES)},
                "Family verified artifact inventory")
        family_artifacts += len(artifacts)
        report = read_json(variant_dir / "analysis.json", artifacts["analysis.json"])
        require(report["representation"] == f"F2-{variant}" and report["comparison_report"] == "../analysis.json"
                and report["comparison_report_sha256"] == analysis_digest and report["readiness"] == analysis["readiness"][variant],
                "Variant analytical report and verified comparison identity")
        dictionary = read_json(variant_dir / "feature_dictionary.json", artifacts["feature_dictionary.json"])
        require(dictionary["family"] == manifest["family"] and dictionary["family_version"] == manifest["family_version"]
                and set(dictionary["tables"]) == set(TABLES), "Family dictionary identity")

        tables = {}
        for table_name, (key, features) in TABLES.items():
            key_columns = ["player_id", key]
            rows = common["sessions"] if key == "session_id" else eligible_links
            table = verified_table(variant_dir, table_name, manifest)
            tables[table_name] = table
            require(table.column_names == key_columns + features
                    and table.num_rows == manifest["row_counts"][table_name] == len(rows)
                    and table.select(key_columns).to_pylist() == [{name: row[name] for name in key_columns} for row in rows],
                    f"Exhaustive ordered common-key alignment in {variant}.{table_name}")
            ordered_rows += len(rows)
            spec = dictionary["tables"][table_name]
            require(spec["primary_key"] == key_columns and [item["name"] for item in spec["fields"]] == table.column_names,
                    "Exact dictionary field alignment")
            for arrow, item in zip(table.schema, spec["fields"], strict=True):
                name = arrow.name
                expected_role = "key" if name in key_columns else "diagnostic" if table_name.endswith("_coverage") else "predictor"
                expected_type = {"key": pa.string(), "diagnostic": pa.int64(), "predictor": pa.float64()}[expected_role]
                if name == "financial_only":
                    expected_type = pa.bool_()
                require(arrow.type == expected_type and arrow.nullable == (expected_role == "predictor")
                        and (item["physical_type"], item["nullable"]) == (str(arrow.type), arrow.nullable)
                        and item["role"] == expected_role and item["unit"] and item["definition"],
                        "Feature dictionary physical type and role")
                if expected_role == "predictor":
                    state = name.removeprefix("abs_change__")
                    prefix, characteristic = state.split("__")
                    funding, signal = prefix.split("_", 1)
                    require(item["null_rule"] and item["zero_rule"] and item["characteristic"] == characteristic
                            and item["signal"] == signal and item["funding"] == funding
                            and item["clock"] == "eligible_round_index" and item["segmentation"] == POLICIES[mode]
                            and item["aggregation"] == method, "Each characteristic bound to its representation")
                    if key == "transition_id":
                        require(item["state_feature"] == state and "Destination minus origin" in item["definition"],
                                "Signed endpoint-change semantics")
                dictionary_fields += 1
        tables_by_family[variant] = tables
    return tables_by_family, {"family_artifacts": family_artifacts, "family_source_fingerprints": source_checks,
                              "dictionary_fields": dictionary_fields, "ordered_table_rows": ordered_rows}


def matrix(table, columns):
    return np.column_stack([table[column].to_numpy(zero_copy_only=False) for column in columns])


def verify_medians_and_transitions(tables, common, cache_rows):
    sessions = common["sessions"]
    session_index = {row["session_id"]: i for i, row in enumerate(sessions)}
    links = [row for row in common["session_links"] if row["structurally_eligible"]]
    origin = np.array([session_index[row["from_session_id"]] for row in links], dtype=np.intp)
    dest = np.array([session_index[row["to_session_id"]] for row in links], dtype=np.intp)
    require((dest == origin + 1).all(), "Accepted eligible links are adjacent")
    groups = defaultdict(list)
    field_index = {pair: i for i, pair in enumerate(CHANNELS)}
    for row in cache_rows:
        if row["status"] == "evaluated":
            for mode in row["policies"]:
                groups[mode, session_index[row["session_id"]], field_index[row["funding_source"], row["signal"]]].append(row)
    matrices, code_sets = {}, {}
    counts = Counter()
    for variant, (mode, method) in VARIANTS.items():
        family = tables[variant]
        shape = (len(sessions), len(STATE_FIELDS))
        state = np.full(shape, np.nan)
        contributors = np.zeros(shape, dtype=np.int64)
        for (cached_mode, session, channel), runs in groups.items():
            if cached_mode != mode:
                continue
            for offset, characteristic in enumerate(CHARACTERISTICS):
                samples = [(row[characteristic], row["finite_samples"]) for row in runs if row[characteristic] is not None]
                if samples:
                    estimate = independently_weighted(samples, method)
                    column = channel * len(CHARACTERISTICS) + offset
                    state[session, column] = estimate
                    contributors[session, column] = len(samples)

        def check_matrix(table_name, headers, expected):
            table = family[table_name]
            actual = matrix(table, headers)
            require(np.array_equal(actual, expected, equal_nan=True), f"Independent matrix mismatch in {variant}.{table_name}")
            if table_name in ("states", "transitions"):
                require(sum(table[name].null_count for name in headers) == int(np.count_nonzero(np.isnan(expected))),
                        "Null as missingness instead of serialized NaN")
            counts[f"{table_name}_cells"] += expected.size
            return actual

        observed_state = check_matrix("states", STATE_FIELDS, state)
        check_matrix("state_coverage", STATE_COVERAGE, contributors)
        require(family["state_coverage"]["financial_only"].to_pylist() == [row["financial_only"] for row in sessions]
                and family["state_coverage"]["available_characteristics"].to_pylist() == (contributors > 0).sum(axis=1).tolist()
                and not np.isfinite(state[[i for i, row in enumerate(sessions) if row["financial_only"]]]).any(),
                "Financial-only preservation and state coverage")

        left, right = state[origin], state[dest]
        both = (contributors[origin] != 0) & (contributors[dest] != 0)
        code = (contributors[origin] != 0).astype(int) + 2 * (contributors[dest] != 0)
        difference = np.full(right.shape, np.nan)
        for index in zip(*np.where(both), strict=True):
            actual = float(right[index]) - float(left[index])
            if math.isfinite(actual) and (actual != 0 or right[index] == left[index]):
                difference[index] = actual
            else:
                code[index] = 4
        observed_transitions = check_matrix("transitions", TRANSITION, difference)
        code_sets[variant] = check_matrix("transition_coverage", TRANSITION_COVERAGE, code)
        require(family["transition_coverage"]["available_characteristics"].to_pylist() == (code == 3).sum(axis=1).tolist(),
                "Transition finite endpoint coverage")
        matrices[variant] = {"states": observed_state, "transitions": observed_transitions}
        counts["single_contributing_run_state_cells"] += int(np.count_nonzero(contributors == 1))
        counts["multiple_contributing_run_state_cells"] += int(np.count_nonzero(contributors > 1))

    for n in range(1, 4):
        pace = [i for i, name in enumerate(STATE_FIELDS) if "_inter_round_seconds__" in name]
        a, b = f"A{n}", f"B{n}"
        for table, (_, fields) in TABLES.items():
            selected = [fields[i] for i in pace]
            require(tables[a][table].select(selected).equals(tables[b][table].select(selected)),
                    f"Pace values and coverage identical: {table}")
            counts["pace_cells"] += len(pace) * tables[a][table].num_rows
    return matrices, code_sets, dict(counts)


def independently_distribute(values):
    observed = sorted(value for value in values if math.isfinite(value))
    size = len(observed)
    result = {"available": size, "null": len(values) - size, "nonfinite": 0, "zero": observed.count(0),
              "distinct": len(set(observed)), "constant": len(set(observed)) == 1, "all_null": size == 0}
    if not observed:
        return result | dict.fromkeys(("min", "max", "mean", "std_sample", "p25", "median", "p75", "p90", "p95", "p99"))
    quantiles = {}
    for name, p in {"p25": .25, "median": .5, "p75": .75, "p90": .9, "p95": .95, "p99": .99}.items():
        target = p * (size - 1)
        lo, hi = math.floor(target), math.ceil(target)
        quantiles[name] = observed[lo] + (target - lo) * (observed[hi] - observed[lo])
    return result | {"min": observed[0], "max": observed[-1], "mean": fmean(observed),
                     "std_sample": stdev(observed) if len(observed) > 1 else None} | quantiles


def comparison_counts(left, right):
    a, b = np.isfinite(left), np.isfinite(right)
    pair = a & b
    count = int(np.count_nonzero(pair))
    changed = int(np.count_nonzero(pair & (left != right)))
    return {"jointly_available": count, "changed": changed, "changed_share": changed / count if count else None,
            "retained_equal": count - changed, "left_available_only": int(np.count_nonzero(a & ~b)),
            "right_available_only": int(np.count_nonzero(b & ~a)), "neither_available": int(np.count_nonzero(~(a | b)))}


def verify_analysis(analysis, matrices, code_sets, common, cache_rows, block_diagnostics, games):
    counter = Counter()
    require(analysis["pace_invariance"]["same_values_and_coverage_for_all_three_weights"] is True
            and analysis["game_switching"] == games, "Shared report states verified pace and game artifact")
    groups = defaultdict(list)
    diagnostics = defaultdict(list)
    for row in cache_rows:
        for mode in row["policies"]:
            groups[mode, row["funding_source"], row["signal"]].append(row)
    for row in block_diagnostics.values():
        diagnostics[row["policy"], row["funding_source"], row["signal"]].append(row)
    for mode in POLICIES:
        reports = analysis["structural_and_finite"][mode]
        for channel_index, (funding, signal) in enumerate(CHANNELS):
            key = f"{funding}_{signal}"
            runs = groups[mode, funding, signal]
            blocks = diagnostics[mode, funding, signal]
            evaluated = [row for row in runs if row["status"] == "evaluated"]
            report = reports["groups"][key]
            lengths = Counter(row["finite_samples"] for row in runs)
            equal(report, {"gaming_blocks": len(blocks), "signal_sequences": sum(row["sequences"] for row in blocks),
                           "game_boundaries": sum(row["game_boundaries"] for row in blocks),
                           "runs_at_least_length": {str(n): sum(freq for length, freq in lengths.items() if length >= n)
                                                    for n in LENGTHS},
                           "eligible_nonconstant_runs": len(evaluated),
                           "constant_runs": sum(row["status"] == "constant" for row in runs),
                           "short_runs": sum(row["status"] == "short" for row in runs),
                           "finite_estimates": sum(row["finite_estimates"] for row in runs),
                           **{name: sum(row[name] for row in blocks)
                              for name in ("observed_samples", "missing_samples", "undefined_samples", "invalid_samples")}},
                  "Structural run coverage")
            for characteristic_index, characteristic in enumerate(CHARACTERISTICS):
                threshold = FLOORS.get(characteristic, 24)
                code = code_sets[f"{mode}1"][:, channel_index * 22 + characteristic_index]
                has = [row for row in evaluated if row[characteristic] is not None]
                equal(report["characteristics"][characteristic], {
                    "finite_estimates": len(has),
                    "length_unavailable_estimates": sum(row["finite_samples"] < threshold for row in evaluated),
                    "backend_nonfinite_estimates": sum(row["finite_samples"] >= threshold and row[characteristic] is None
                                                      for row in evaluated),
                    "finite_estimates_by_minimum_run_length": {str(n): sum(row["finite_samples"] >= n for row in has)
                                                              for n in LENGTHS},
                    "transition_endpoint_availability": {
                        "neither": int(np.count_nonzero(code == 0)), "origin_only": int(np.count_nonzero(code == 1)),
                        "destination_only": int(np.count_nonzero(code == 2)),
                        "both_finite_difference": int(np.count_nonzero(code == 3)),
                        "both_invalid_difference": int(np.count_nonzero(code == 4)),
                    },
                }, "Finite characteristic coverage")
                counter["characteristic_coverage_rows"] += 1
            counter["structural_channel_rows"] += 1

    sampled = sorted(set(range(0, len(STATE_FIELDS), 11)) | {20, 21, 110, 219, 329})
    for variant, family in matrices.items():
        for table_name, columns in (("states", STATE_FIELDS), ("transitions", TRANSITION)):
            values = family[table_name]
            report = analysis["readiness"][variant][table_name]
            available = int(np.count_nonzero(np.isfinite(values)))
            equal(report["cells"], {"available": available, "null": values.size - available,
                                    "zero": int(np.count_nonzero(values == 0)), "nonfinite": 0}, "Exhaustive matrix totals")
            for index in sampled:
                equal(report["fields"][columns[index]], independently_distribute(values[:, index].tolist()),
                      "Independently recomputed readiness moments and quantiles")
                counter["readiness_distributions"] += 1
            positions = {name: i for i, name in enumerate(columns)}
            for pair in report["redundant_pairs"]:
                left, right = (values[:, positions[pair[name]]] for name in ("left", "right"))
                paired = np.isfinite(left) & np.isfinite(right)
                x, y = left[paired], right[paired]
                n = len(x)
                pearson = float(np.corrcoef(x, y)[0, 1]) if np.ptp(x) and np.ptp(y) else None
                agreement = float(np.mean(x == y))
                require(n >= 30 and (agreement >= .99 or pearson is not None and abs(pearson) >= .98),
                        "Exploratory redundancy thresholds")
                equal(pair, {"paired": n, "pearson_r": pearson, "numerically_equal_fraction": agreement},
                      "Descriptive redundancy correlation denominator")
                counter["redundancy_pairs"] += 1

    comparisons = []
    for mode in POLICIES:
        for a, b in combinations((mode + "1", mode + "2", mode + "3"), 2):
            comparisons.append((a, b, analysis["aggregation_sensitivity"][mode][f"{a}_vs_{b}"]))
    for n in range(1, 4):
        a, b = f"A{n}", f"B{n}"
        comparisons.append((a, b, analysis["segmentation_sensitivity"][f"{a}_vs_{b}"]))
    for a, b, comparison in comparisons:
        for table_name, columns in (("states", STATE_FIELDS), ("transitions", TRANSITION)):
            x, y = matrices[a][table_name], matrices[b][table_name]
            report = comparison[table_name]
            equal(report, comparison_counts(x, y), "Whole-matrix sensitivity counts and denominator")
            for index in sampled:
                left, right = x[:, index], y[:, index]
                paired = np.isfinite(left) & np.isfinite(right)
                xval, yval = left[paired], right[paired]
                difference = [abs(float(bval) - float(aval)) for aval, bval in zip(xval, yval, strict=True)]
                distribution = independently_distribute(difference)
                distribution.pop("all_null")
                pearson = float(np.corrcoef(xval, yval)[0, 1]) if len(xval) > 1 and np.ptp(xval) and np.ptp(yval) else None
                equal(report["fields"][columns[index]], comparison_counts(left, right) | {
                    "absolute_difference": distribution,
                    "paired_pearson_denominator": len(xval), "pearson_r": pearson,
                }, "Independent per-characteristic sensitivity distribution and correlation")
                counter["sensitivity_distributions"] += 1
            counter["sensitivity_matrix_totals"] += 1

    overall = games["overall_counts"]
    equal(overall, {"adjacent_pairs": sum(row["round_count"] - 1 for row in common["gaming_blocks"]),
                    "game_changes": sum(row["game_boundaries"] for row in block_diagnostics.values()
                                        if row["policy"] == "B" and row["signal"] == "stake")}, "Game switch totals")
    for funding in FUNDINGS:
        all_blocks = diagnostics["B", funding, "stake"]
        switches = [row for row in all_blocks if row["game_boundaries"]]
        pairs = sum(row["round_count"] - 1 for row in common["gaming_blocks"] if row["funding_source"] == funding)
        number = sum(row["game_boundaries"] for row in switches)
        report = games["funding"][funding]
        round_count_by_block = {block["block_id"]: block["round_count"] for block in common["gaming_blocks"]}
        account_pairs, account_switches = Counter(), Counter()
        for block in all_blocks:
            account = block["player_id"]
            account_pairs[account] += round_count_by_block[block["block_id"]] - 1
            account_switches[account] += block["game_boundaries"]
        with_pairs = [key for key, count in account_pairs.items() if count]
        equal(report, {"adjacent_pairs": pairs, "game_changes": number, "game_change_fraction": number / pairs if pairs else None,
                       "accounts_with_adjacent_pairs": len(with_pairs),
                       "equal_account_game_change_fraction": fmean(account_switches[key] / account_pairs[key] for key in with_pairs)
                       if with_pairs else None,
                       "affected_sessions": len({row["session_id"] for row in switches}),
                       "affected_accounts": len({row["player_id"] for row in switches})}, "Funding-specific switch prevalence")
        for pair, expected in (("game_change", number), ("same_game", pairs - number)):
            equal(report["adjacent_pair_groups"][pair], {"pairs": expected}, "Game pair denominator")
        counter["funding_game_switch_summaries"] += 1
    return dict(counter)



def verify_dependency_faults(directory, cache_digest, common_manifest):
    """Test the verified reader against independently corrupted copies."""
    import pandas as pd
    from audit.f2_session_pilot import read_f2_family
    from gambling_research.features.f2_session_cache import read_cache

    def rejects(operation, reason, detail):
        try:
            operation()
        except ValueError as exc:
            require(reason in str(exc), detail)
            return
        raise AssertionError(detail)

    rejects(lambda: read_cache(directory / "cache", expected_manifest_sha256="0" * 64),
            "manifest SHA-256 mismatch", "Wrong cache pin was accepted")
    with TemporaryDirectory(prefix="f2-audit-private-") as scratch:
        work = Path(scratch)
        cache_copy = copytree(directory / "cache", work / "cache")
        artifact = cache_copy / "runs.parquet"
        with artifact.open("r+b") as file:
            file.seek(128)
            value = file.read(1)
            file.seek(128)
            file.write(bytes([value[0] ^ 1]))
        rejects(lambda: read_cache(cache_copy, expected_manifest_sha256=cache_digest),
                "artifact SHA-256 mismatch: runs.parquet", "Reader did not reject the corrupted Parquet by digest")
        # Restore the original run bytes for a distinct valid-cache/forged-family test.
        artifact.write_bytes((directory / "cache" / "runs.parquet").read_bytes())
        variant = copytree(directory / "F2-A1", work / "F2-A1", symlinks=True)
        active = (variant / ".current").resolve(strict=True)
        family = read_json(active / "provenance.json")
        require(family["common_generation"]["id"] == common_manifest["generation_id"], "Selected family common identity")
        family["training_cache_dependency"]["manifest_sha256"] = "0" * 64
        payload = canonical(family, indented=True)
        (active / "provenance.json").write_bytes(payload)
        (active / "provenance.sha256").write_text(sha_payload(payload) + "\n", encoding="ascii")
        with pd.option_context("mode.string_storage", "python"):
            rejects(lambda: read_f2_family(variant, "A1", expected_cache_sha256=cache_digest),
                    "verified cache dependency", "Incorrect cache dependency admitted by the feature reader")
    return 3

def run(directory, cache_digest, derivation_digest):
    started = monotonic()
    common, common_manifest, selected, accounts, locked, source_digest, preserved = verify_inputs()
    derivation = read_json(directory / "derivation_statistics.json", derivation_digest)
    require(derivation["cache_manifest_sha256"] == cache_digest, "Run statistics cache dependency")
    cache, runs, groups, diagnostics, games, cache_counts, cache_checks = verify_cache(
        directory, cache_digest, common, common_manifest, selected, accounts, source_digest)
    synthetic = verify_synthetic()
    sampled = replay_sample(common, selected, accounts, locked, groups, diagnostics)
    analysis_digest = derivation["analysis_sha256"]
    report = read_json(directory / "analysis.json", analysis_digest)
    tables, evidence = verify_families(directory, derivation["representations"], report, analysis_digest,
                                       cache, cache_digest, common, common_manifest, source_digest)
    matrices, endpoint_codes, cells = verify_medians_and_transitions(tables, common, runs)
    analytics = verify_analysis(report, matrices, endpoint_codes, common, runs, diagnostics, games)
    fault_checks = verify_dependency_faults(directory, cache_digest, common_manifest)
    return {
        "status": "independently_verified",
        "material_findings": [],
        "audit_source_sha256": sha_payload(Path(__file__).read_bytes()),
        "elapsed_seconds": monotonic() - started,
        "fingerprints": {
            "common": COMMON_SHA, "split": LOCK_SHA, "roster": ROSTER_SHA,
            "ordered_training_sources": source_digest, "cache": cache_digest, "analysis": analysis_digest,
            "derivation": derivation_digest, **{name: sha for name, (_, sha) in FAMILIES.items()},
            **{name: value["manifest_sha256"] for name, value in derivation["representations"].items()},
        },
        "artifact_and_schema_checks": {"preserved_f0_f1_artifacts": preserved, **cache_checks, **evidence},
        "sampled_raw_reconstruction": sampled,
        "synthetic": synthetic | {"dependency_fault_rejections": fault_checks},
        "cache_accounting": dict(cache_counts),
        "independent_matrix_checks": cells,
        "comparative_analysis_checks": analytics,
        "limitations": [
            "Direct raw and catch22 replay used six deterministic Training histories. Full-pilot verification used "
            "the authenticated common data and persisted runs and did not repeat full-pilot signal extraction.",
            "Full game switch counts and pair denominators were reconciled from common blocks and cache diagnostics. "
            "Direct game distribution verification and native-money arithmetic apply to the sampled histories.",
            "F2 represents retrospective supplied histories. AUD-01, AUD-02 and AUD-11 remain open.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, default=RESTRICTED / "f2-pilot-v1")
    parser.add_argument("--cache-sha256", required=True)
    parser.add_argument("--derivation-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    result = run(options.pilot, options.cache_sha256, options.derivation_sha256)
    payload = canonical(result, indented=True)
    with options.out.open("xb") as handle:
        handle.write(payload)
    print(f"Verified F2 audit evidence SHA-256 {sha_payload(payload)}")


if __name__ == "__main__":
    main()
