"""Independent scalar audit of persisted F1 on the exact locked Training pilot."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from itertools import pairwise
import argparse
import csv
import io
import json
from math import isclose
from pathlib import Path
from time import monotonic
import tomllib

import pyarrow as pa

from audit.f0_session_oracle import (
    COMMON, COMMON_SHA, FX_PATH, FX_SHA, FUNDINGS, LOCK, LOCK_SHA, RESTRICTED,
    ROOT, ROSTER_SHA, Source, _aggregate_distribution, checked_bytes, policy,
    read_json, require, rounded, sample_selected, verified_table,
)

FAMILY = RESTRICTED / "f1-pilot-v1"
FAMILY_SHA = "0de6e8ec7743be1889b5b318d5b7399b9e4dce04348fcc506fab0bf9d506efaf"
F0_SHA = "a1f942f9327cabbab69e399023f50110ceee3cb9aff192f0de283844ba8a0e64"
NS = 10**9
FIELDS = {"states": ("session_id", 156), "transitions": ("transition_id", 213),
          "state_coverage": ("session_id", 103), "transition_coverage": ("transition_id", 20)}
FINANCIAL = {"deposit": ("deposit_after_loss", "loss_deposit_links", "loss_deposit_links_beyond_gap",
                         "mean_loss_to_deposit_seconds", "deposit"),
             "bonus_credit": ("bonus_credit_after_loss", "bonus_credit_after_loss_count",
                              "bonus_credit_after_loss_beyond_gap_count", "mean_loss_to_bonus_credit_seconds", "credit")}
GROUPS = {"loss_deposit": 78, "win_response": 42}


def verified_inputs():
    directory = (FAMILY / ".current").resolve(strict=True)
    manifest = read_json(directory / "provenance.json", FAMILY_SHA)
    require((directory / "provenance.sha256").read_text().strip() == FAMILY_SHA
            and manifest["generation_id"] == directory.name
            and (manifest["family"], manifest["family_version"]) == ("F1", "session-behavior-v1"), "Family identity")
    common_dir = (COMMON / ".current").resolve(strict=True)
    common_manifest = read_json(common_dir / "provenance.json", COMMON_SHA)
    lock = read_json(LOCK / "manifest.json", LOCK_SHA)
    accounts = {row["player_id"]: row for row in read_json(LOCK / "roster.json",
                lock["artifacts_sha256"]["roster.json"])["accounts"]}
    train = {row["player_id"] for row in verified_table(LOCK, "splits", lock).to_pylist() if row["split"] == "train"}
    roster = RESTRICTED / "pilot-v1/pilot_roster.json"
    selected = read_json(roster, ROSTER_SHA)["selected_player_ids"]
    common = {name: verified_table(common_dir, name, common_manifest).to_pylist()
              for name in ("players", "sessions", "gaming_blocks", "context", "session_links", "splits")}
    require(manifest["common_generation"] == {"id": common_dir.name, "sha256": COMMON_SHA}
            and manifest["locked_split_sha256"] == LOCK_SHA
            and manifest["scope"] == common_manifest["scope"]
            and manifest["scope"]["kind"] == "training_only_pilot"
            and len(set(selected)) == 240 and set(selected) <= train
            and selected == [row["player_id"] for row in common["players"]]
            == [row["player_id"] for row in common["splits"]]
            and all(row["split"] == "train" for row in common["splits"]), "Training/common binding")
    legacy = ROOT / "data/processed/features/feature_dictionary.json"
    alias = {"legacy_feature_dictionary": legacy, "training_roster": roster,
             "accepted_f0_checkpoint": RESTRICTED / "f0-pilot-v1-verified/.current/provenance.json"}
    for key, expected in manifest["source_fingerprints"].items():
        checked_bytes(alias.get(key, ROOT / key), expected)

    payloads = manifest["artifacts_sha256"]
    require(set(payloads) == {"analysis.json", "feature_dictionary.json", "legacy_mapping.json",
                             *(f"{name}.parquet" for name in FIELDS)}, "Family artifact inventory")
    dictionary = read_json(directory / "feature_dictionary.json", payloads["feature_dictionary.json"])
    require(dictionary["family"] == "F1" and dictionary["family_version"] == manifest["family_version"],
            "Family dictionary identity")
    tables = {name: verified_table(directory, name, manifest) for name in FIELDS}
    eligible = [row for row in common["session_links"] if row["structurally_eligible"]]
    for name, (second, width) in FIELDS.items():
        table = tables[name]
        key = ["player_id", second]
        rows = common["sessions"] if second == "session_id" else eligible
        require(table.num_rows == (2083 if second == "session_id" else 1807)
                and table.num_rows == manifest["row_counts"][name]
                and table.num_columns == width + 2
                and table.select(key).to_pylist() == [{field: row[field] for field in key} for row in rows],
                f"Ordered authenticated keys: {name}")
        spec = dictionary["tables"][name]
        require(spec["primary_key"] == key and [field["name"] for field in spec["fields"]] == table.column_names,
                f"Dictionary columns: {name}")
        for index, (arrow, item) in enumerate(zip(table.schema, spec["fields"], strict=True)):
            require(str(arrow.type) == item["physical_type"] and arrow.nullable == item["nullable"],
                    f"Physical type: {name}")
            if index >= 2 and name in {"states", "transitions"}:
                require(item["role"] == "predictor"
                        and (pa.types.is_int64(arrow.type) or pa.types.is_float64(arrow.type)
                             or arrow.type == pa.decimal128(38, 2))
                        and all(item[k] for k in ("definition", "unit", "null_rule", "zero_rule", "denominator"))
                        and not any(word in arrow.name.lower() for word in ("selfexcl", "outcome", "player_id", "split")),
                        f"Isolated, typed predictor: {name}")
            elif index >= 2:
                require(item["role"] == "diagnostic", "Diagnostics role")
    mapping = read_json(directory / "legacy_mapping.json", payloads["legacy_mapping.json"])
    expected = {field for field in read_json(legacy)["features"] if field.split("__")[0] in GROUPS}
    require(set(mapping["definitions"]) == expected and len(expected) == 120
            and Counter(name.split("__")[0] for name in expected) == GROUPS
            and mapping["legacy_dictionary_sha256"] == sha256(legacy.read_bytes()).hexdigest(), "Complete legacy mapping")
    for entries in mapping["definitions"].values():
        require(entries and all(item["destination_feature"] in tables[item["destination_table"]].column_names[2:]
                                for item in entries), "Mapping destinations")
    require(manifest["configuration"]["fx_sha256"] == FX_SHA, "Fixed FX binding")
    require(manifest["source_fingerprints"]["accepted_f0_checkpoint"] == F0_SHA, "F0 dependency identity")
    config = manifest["configuration"]["behavior"]
    require(config["response_horizon_rounds"] == 10
            and Decimal(config["large_win_gross_stake_multiple"]) == 10, "Approved behavioral configuration")
    return tables, common, selected, accounts, read_json(directory / "analysis.json", payloads["analysis.json"]), manifest


def avg(values):
    return sum(values, Fraction()) / len(values) if values else None


def deposit(source, pos):
    return source.kind[pos] == "DepositWithdraw" and (source.amount[pos] or 0) > 0


def credit(source, pos):
    return source.kind[pos] == "UpdateBonusBalance" and (source.amount[pos] or 0) > 0


def elapsed(source, left, right):
    return Fraction(source.clock[right] - source.clock[left], NS)


def frac_delta(value, baseline):
    return value / baseline - 1


def scope_state(source, session, blocks, fx_rate):
    begin, end = session["first_event_position"], session["last_event_position"]
    posts = [pos for pos in range(begin, end+1) if deposit(source, pos)]
    span_rounds = [pos for pos in source.rounds if begin <= pos <= end]
    block_positions = [[pos for pos in span_rounds if row["first_round_position"] <= pos <= row["last_round_position"]]
                       for row in blocks]
    flat = [pos for group in block_positions for pos in group]
    require(flat == span_rounds and all(len(group) == row["round_count"] for group, row in zip(block_positions, blocks)),
            "Common blocks partition independent admitted rounds")
    block_numbers = {pos: idx for idx, group in enumerate(block_positions) for pos in group}
    runs, prefix_at, measures, grouped_rounds = defaultdict(list), {}, defaultdict(list), defaultdict(list)
    counts = defaultdict(Counter)
    for group in block_positions:
        fund = source.rounds[group[0]][0]
        require(all(source.rounds[pos][0] == fund for pos in group), "Funding boundaries")
        grouped_rounds[fund].extend(group)
        run = []
        stakes = [source.rounds[pos][2] for pos in group]
        for idx, pos in enumerate(group):
            _, _, stake, payout = source.rounds[pos]
            if payout < stake:
                if (idx == 0 or not run
                        or bisect_right(posts, group[idx-1]) != bisect_left(posts, pos)):
                    run = []
                    runs[fund].append(run)
                run.append(pos)
                length, loss = prefix_at[run[-2]][:2] if len(run) > 1 else (0, Fraction())
                prefix_at[pos] = (length + 1, loss + stake - payout)
            else:
                run = []
            if stake <= 0:
                counts[fund]["zero_stake_rounds"] += 1
                continue
            kind = "loss" if payout < stake else "win" if payout >= 10 * stake else None
            if kind is None:
                continue
            counts[fund][f"{kind}_triggers"] += 1
            forward = stakes[idx+1:idx+11]
            good = len(forward) == 10
            scope = "complete" if good else "truncated"
            counts[fund][f"{kind}_{scope}"] += 1
            if not forward:
                counts[fund][f"{kind}_zero_followup"] += 1
                continue
            measures[fund, f"{kind}_mean_stake_change_{scope}"].append(frac_delta(avg(forward), stake))
            if not good:
                counts[fund][f"{kind}_truncated_observed"] += 1
                continue
            selected = bisect_right(posts, pos)
            if selected < len(posts) and posts[selected] < group[idx+10]:
                counts[fund][f"{kind}_deposit_in_complete_response"] += 1
                measures[fund, f"{kind}_mean_seconds_to_deposit_complete"].append(elapsed(source, pos, posts[selected]))
            if idx >= 10:
                previous = sum(stakes[idx-10:idx])
                if previous > 0:
                    counts[fund][f"{kind}_prepost_pairs"] += 1
                    measures[fund, f"{kind}_mean_prepost_stake_change"].append(frac_delta(sum(forward), previous))
                before, after = elapsed(source, group[idx-10], pos), elapsed(source, pos, group[idx+10])
                if before > 0 and after > 0:
                    counts[fund][f"{kind}_intensity_pairs"] += 1
                    measures[fund, f"{kind}_mean_prepost_intensity_change"].append(frac_delta(before, after))

    output, coverage, samples = {}, {}, []
    assoc = defaultdict(list)
    for pos in range(begin, end+1):
        kind = "deposit" if deposit(source, pos) else "bonus_credit" if credit(source, pos) else None
        if kind is None:
            continue
        idx = bisect_left(span_rounds, pos)
        if idx == 0:
            continue
        last = span_rounds[idx-1]
        if (last not in prefix_at or source.continuity[last] != source.continuity[pos]
                or bisect_right(posts, last) != bisect_left(posts, pos)):
            continue
        fund = source.rounds[last][0]
        following = span_rounds[idx] if idx < len(span_rounds) and source.continuity[span_rounds[idx]] == source.continuity[pos] else None
        assoc[fund, kind].append((last, pos, following))
        samples.append((kind, fund, elapsed(source, last, pos),
                        elapsed(source, pos, following) if following is not None else None))

    for fund in FUNDINGS:
        counts[fund]["losing_rounds"] = len([pos for group in runs[fund] for pos in group])
        counts[fund]["loss_runs"] = len(runs[fund])
        counts[fund]["loss_run_rounds"] = counts[fund]["losing_rounds"]
        counts[fund]["max_observed_loss_run"] = max(map(len, runs[fund]), default=0)
        core = {name: counts[fund][name] for name in ("losing_rounds", "loss_runs", "loss_run_rounds", "max_observed_loss_run")}
        core["mean_observed_loss_run_length"] = avg(list(map(len, runs[fund])))
        core["observed_run_losses_eur"] = sum(prefix_at[group[-1]][1] for group in runs[fund]) * fx_rate
        core["max_gross_payout_to_stake_multiple"] = max((source.rounds[pos][3] / source.rounds[pos][2]
            for pos in grouped_rounds[fund] if source.rounds[pos][2] > 0), default=None)
        for kind in ("loss", "win"):
            for suffix in ("triggers", "complete", "truncated", "zero_followup", "truncated_observed",
                           "prepost_pairs", "intensity_pairs", "deposit_in_complete_response"):
                name = f"{kind}_{suffix}"
                core[name] = counts[fund][name]
            for suffix in ("mean_stake_change_complete", "mean_stake_change_truncated", "mean_prepost_stake_change",
                           "mean_prepost_intensity_change", "mean_seconds_to_deposit_complete"):
                name = f"{kind}_{suffix}"
                core[name] = avg(measures[fund, name])
        for kind, names in FINANCIAL.items():
            prefix, count, gap_count, delay, subject = names
            relations = assoc[fund, kind]
            observed = [(last, event, nxt) for last, event, nxt in relations if nxt is not None]
            pairs = [(last, nxt) for last, _, nxt in observed if block_numbers[last] == block_numbers[nxt]]
            core.update({
                count: len(relations),
                gap_count: sum(elapsed(source, last, event) > 3600 for last, event, _ in relations),
                delay: avg([elapsed(source, last, event) for last, event, _ in relations]),
                f"{prefix}_compatible_followup_count": len(observed),
                f"{prefix}_same_block_followup_count": len(pairs),
                f"{prefix}_mean_loss_run_length": avg([prefix_at[last][0] for last, _, _ in relations]),
                f"{prefix}_mean_observed_loss_eur": avg([prefix_at[last][1] * fx_rate for last, _, _ in relations]),
                f"{prefix}_mean_{subject}_eur": avg([source.amount[event] * fx_rate for _, event, _ in relations]),
                f"{prefix}_mean_{subject}_to_round_seconds": avg([elapsed(source, event, nxt) for _, event, nxt in observed]),
            })
            if kind == "deposit":
                core["mean_first_stake_change_after_deposit"] = avg([
                    frac_delta(source.rounds[nxt][2], source.rounds[last][2]) for last, nxt in pairs])
        output.update({f"{fund}_{name}": value for name, value in core.items()})
        coverage.update({f"{fund}_eligible_rounds": len(grouped_rounds[fund]),
                         f"{fund}_zero_stake_rounds": counts[fund]["zero_stake_rounds"]})
    last = flat[-1] if flat else None
    terminal = ("no_rounds", None, None)
    if last is not None:
        terminal = ("last_round_nonloss", source.rounds[last][0], None)
        if last in prefix_at:
            status = "eligible"
            for pos in range(last+1, end+1):
                if source.continuity[pos] != source.continuity[last]:
                    status = "origin_continuity_break"
                    break
                if deposit(source, pos):
                    status = "origin_deposit_reset"
                    break
            terminal = (status, source.rounds[last][0], (last, *prefix_at[last]) if status == "eligible" else None)
    coverage.update(financial_only=not flat, confirmed_bonus_award_available=False)
    return output, coverage, terminal, samples


def cross(source, origin, destination, terminal, ctx, fx_rate, fields):
    status, fund, evidence = terminal
    output = dict.fromkeys(name for name in fields if "_cross_" in name)
    if fund is None:
        return output, []
    prefix = {kind: f"{fund}_cross_{kind}_after_loss_" for kind in FINANCIAL}
    if evidence is None:
        if status in {"last_round_nonloss", "origin_deposit_reset"}:
            output.update({name + "count": 0 for name in prefix.values()})
        return output, []
    last, length, loss = evidence
    begin, end = destination["first_event_position"], destination["last_event_position"]
    first_round = next((pos for pos in source.rounds if begin <= pos <= end), None)
    end_of_search = end + 1 if first_round is None else first_round
    prefix_positions = list(ctx) + list(range(begin, end_of_search))
    require(all(origin["last_event_position"] < pos < end_of_search for pos in prefix_positions),
            "Cross candidates within exact adjacent prefix")
    selected = defaultdict(list)
    obstructed = False
    for pos in prefix_positions:
        if source.continuity[pos] != source.continuity[last]:
            obstructed = True
            break
        if deposit(source, pos):
            selected["deposit"].append(pos)
            break
        if credit(source, pos):
            selected["bonus_credit"].append(pos)
    else:
        obstructed = source.continuity[first_round if first_round is not None else end] != source.continuity[last]
    if first_round is not None and source.continuity[first_round] != source.continuity[last]:
        first_round = None
    timings = []
    for kind, name in prefix.items():
        events = selected[kind]
        if not events:
            output[name + "count"] = None if obstructed else 0
            continue
        size = len(events)
        followfund = source.rounds[first_round][0] if first_round is not None else None
        cols = {"count": size, "origin_loss_run_length": length, "origin_loss_amount_eur": loss * fx_rate,
                "total_amount_eur": sum(source.amount[pos] for pos in events) * fx_rate,
                "mean_loss_to_event_seconds": avg([elapsed(source, last, pos) for pos in events]),
                "followup_count": size if first_round is not None else 0,
                "mean_event_to_round_seconds": avg([elapsed(source, pos, first_round) for pos in events])
                if first_round is not None else None,
                "mean_first_stake_change": frac_delta(source.rounds[first_round][2], source.rounds[last][2])
                if followfund == fund else None}
        cols.update({f"followup_{dest.lower()}_count": size if followfund == dest else 0 for dest in FUNDINGS})
        output.update({name + key: value for key, value in cols.items()})
        timings.extend((kind, fund, elapsed(source, last, pos),
                        elapsed(source, pos, first_round) if first_round is not None else None) for pos in events)
    return output, timings


def equal(value, expected):
    if value is None or expected is None:
        return value is expected
    if isinstance(value, Decimal):
        return Fraction(value) == rounded(expected, "ordinary")
    if isinstance(value, float):
        return isclose(value, float(expected), rel_tol=5e-11, abs_tol=2e-13)
    return value == expected


def verify_values(expected, observed):
    for name, value in expected.items():
        require(equal(observed[name], value), f"Independent value mismatch in {name}")
    return len(expected)


def group(rows, field):
    result = defaultdict(list)
    for row in rows:
        result[row[field]].append(row)
    return result


def audit_real(tables, common, selected, accounts, rates):
    reference = {name: group(table.to_pylist(), "player_id") for name, table in tables.items()}
    scopes = {name: group(common[name], "player_id") for name in ("sessions", "gaming_blocks", "session_links", "context")}
    # Two packages and deliberately diverse financial-only, MIXED and non-EUR histories.
    chosen = sample_selected(common, selected, accounts)
    known, barriers = policy()
    result = Counter(accounts=len(chosen))
    for key in chosen:
        account = accounts[key]
        package = account["source_package"]
        base = (ROOT / "data/raw" / package).resolve()
        path = (base / account["relative_path"]).resolve(strict=True)
        require(key in selected and path.is_relative_to(base / "csv"), "Audit source containment")
        rows = list(csv.DictReader(io.StringIO(checked_bytes(path, account["source_sha256"]).decode("utf-8-sig"))))
        require(all(row["player_id"] == account["provider_id"] for row in rows), "Audit source ownership")
        source = Source.parse(rows, known, barriers)
        rate = rates[account["currency"]]
        blocks = group(scopes["gaming_blocks"][key], "session_id")
        inter = group([row for row in scopes["context"][key] if row["assignment"] == "intersession"], "transition_id")
        sessions = {row["session_id"]: row for row in scopes["sessions"][key]}
        values, terminals = {}, {}
        for row, sampled, diagnostics in zip(sessions.values(), reference["states"][key],
                                              reference["state_coverage"][key], strict=True):
            sid = row["session_id"]
            values[sid], coverage, terminals[sid], timing = scope_state(source, row, blocks[sid], rate)
            require(set(values[sid]) == set(sampled) - {"player_id", "session_id"}, "Independent state membership")
            result.update(state_cells=verify_values(values[sid], sampled), state_coverage_cells=verify_values(coverage, diagnostics),
                          within_relations=len(timing), sessions=1)
        allowed = (row for row in scopes["session_links"][key] if row["structurally_eligible"])
        for link, observed, coverage in zip(allowed, reference["transitions"][key],
                                           reference["transition_coverage"][key], strict=True):
            left, right = link["from_session_id"], link["to_session_id"]
            scope = [row["source_position"] for row in inter[link["transition_id"]]]
            expected, timing = cross(source, sessions[left], sessions[right], terminals[left], scope, rate, observed)
            for name in observed:
                if name.startswith("abs_change__"):
                    field = name.removeprefix("abs_change__")
                    origin, dest = values[left][field], values[right][field]
                    expected[name] = None if origin is None or dest is None else dest - origin
                    if isinstance(observed[name], Decimal):
                        result["money_endpoint_rounding_distinguishers"] += (
                            rounded(expected[name], "ordinary") != rounded(dest, "ordinary") - rounded(origin, "ordinary"))
            require(set(expected) == set(observed) - {"player_id", "transition_id"}, "Independent transition membership")
            require(coverage["terminal_status"] == terminals[left][0], "Independent terminal status")
            result.update(transition_cells=verify_values(expected, observed), cross_relations=len(timing), transitions=1)
        result.update(source_events=len(rows), eligible_rounds=len(source.rounds),
                      timestamp_ties=sum(a == b for a, b in pairwise(source.clock)),
                      financial_only=sum(row["financial_only"] for row in sessions.values()))
    return dict(result)


def audit_analysis(tables, analysis):
    counts = Counter()
    for name in ("states", "transitions"):
        table = tables[name]
        key = set(FIELDS[name][:1]) | {"player_id"}
        for field in (x for x in table.column_names if x not in key):
            raw = table[field].to_pylist()
            cooked = analysis[name][field]
            for statistic, expected in _aggregate_distribution(raw).items():
                require(equal(cooked[statistic], expected), f"Independent analytical statistic: {statistic}")
                counts["distribution_cells"] += 1
            counts["predictor_fields"] += 1
    # Reconstruct event-total, prevalence and opportunity denominators for all 12 scopes.
    for scope_key, report in analysis["relation_prevalence"].items():
        scope, kind_and_funding = scope_key.split("_", 1)
        kind, funding = kind_and_funding.rsplit("_", 1)
        table = tables["transitions" if scope == "cross" else "states"]
        name = (f"{funding}_cross_{kind}_after_loss_count" if scope == "cross" else
                f"{funding}_{FINANCIAL[kind][1]}")
        values = table[name].to_pylist()
        quotas = [x is not None for x in values] if scope == "cross" else [x > 0 for x in table[f"{funding}_loss_runs"].to_pylist()]
        keys = table["player_id"].to_pylist()
        grouped = defaultdict(list)
        for key, value, has_opportunity in zip(keys, values, quotas, strict=True):
            if has_opportunity:
                grouped[key].append(bool(value))
        require(sum(value or 0 for value in values) == report["association_events"]
                == analysis["relation_elapsed"][scope_key]["association_events"]
                and sum(bool(value) for value in values) == report["positive_rows"]
                and sum(quotas) == report["opportunity_rows"]
                and sum(any(bucket) for bucket in grouped.values()) == report["positive_accounts"]
                and equal(report["equal_account_positive_share"], avg([Fraction(sum(bucket), len(bucket))
                     for bucket in grouped.values()])), "Relation report derives from published observations")
        if scope == "cross":
            prefix = f"{funding}_cross_{kind}_after_loss_"
            delay, following_count, followup = (prefix + "mean_loss_to_event_seconds", prefix + "followup_count",
                                                prefix + "mean_event_to_round_seconds")
        else:
            prefix, _, _, delay_name, subject = FINANCIAL[kind]
            delay = f"{funding}_{delay_name}"
            following_count = f"{funding}_{prefix}_compatible_followup_count"
            followup = f"{funding}_{prefix}_mean_{subject}_to_round_seconds"
        timing = analysis["relation_elapsed"][scope_key]
        followed = table[following_count].to_pylist()
        require(sum(value or 0 for value in followed) == timing["events_with_compatible_gaming"], "Follow-up parity")
        for count, feature, result in ((values, delay, "loss_to_event_seconds"),
                                       (followed, followup, "event_to_compatible_round_seconds")):
            durations = table[feature].to_pylist()
            n = sum(value or 0 for value in count)
            expected = (sum((value or 0) * (time or 0) for value, time in zip(count, durations, strict=True)) / n
                        if n else None)
            require(equal(timing[result]["event_weighted"]["mean"], expected), "Event-weighted elapsed mean parity")
            counts["event_weighted_means"] += 1
        counts["relation_scopes"] += 1
    return dict(counts)


def audit_synthetic():
    # Synthetic inputs use production common preparation to supply compatible
    # keys. The expectations below are manually derived from the source rows.
    import pandas as pd

    from audit.f1_session_pilot import TABLE_SPECS, calculate_account
    from gambling_research.behavioral.config import BehavioralConfig
    from gambling_research.config import ValidationConfig
    from gambling_research.eda.config import EDAConfig
    from gambling_research.eda.coverage import prepare_player_view
    from gambling_research.features.common_data import ACCOUNT_NAMESPACE, ResearchIdentity, prepare_common_account
    from gambling_research.features.family_publication import encode_table
    from gambling_research.features.fixed_fx import FixedFXSnapshot
    from gambling_research.normalization import normalize

    validation = ValidationConfig.load(ROOT / "config/validation_v4.toml")
    eda = EDAConfig.load(ROOT / "config/eda_v4.toml")
    config = BehavioralConfig.load(ROOT / "config/behavioral.toml")
    fx = FixedFXSnapshot.load(FX_PATH)
    epoch = pd.Timestamp("2026-03-01T00:00:00Z")
    cases = Counter()

    def event(time, kind, amount="", stake="", payout="", fund=""):
        return time, kind, amount, stake, payout, fund

    def play(time, stake, payout, fund="REAL"):
        return event(time, "ROUND", "", stake, payout, fund)

    def calculate(events):
        records = [{"player_id": "synthetic-independent-f1", "event_id": f"synthetic-event-{index}",
                    "timestamp": (epoch + pd.Timedelta(int(time * NS), unit="ns")).isoformat(),
                    "event_order": str(index), "event_type": kind, "amount": amount,
                    "bet_amount": stake, "win_amount": payout, "funding_source": fund,
                    "game_id": "g" if fund else "", "balance_after": ""}
                   for index, (time, kind, amount, stake, payout, fund) in enumerate(events, 1)]
        view = prepare_player_view("synthetic.csv", "synthetic-independent-f1", "EUR",
                                   normalize(pd.DataFrame(records)), validation, eda)
        accepted = prepare_common_account(view, source_package="p1", namespace=ACCOUNT_NAMESPACE,
                                          currency_status="known", fx=fx, identity=ResearchIdentity(b"I" * 32))
        return calculate_account(view, accepted.tables, fx=fx, config=config, gaming_gap_ns=3600 * NS)

    result = calculate([
        play(0, "1", "0"), event(1, "UpdateBonusBalance", "0.05"), event(1, "DepositWithdraw", "0.015"),
        play(1, "2", "0"), event(2, "UpdateBonusBalance", "-1"), event(2, "FreeRound", payout="5"),
        play(3, "3", "2"), event(4, "UpdateBonusBalance", "0.4"), event(5, "selfexclusevOn"),
        event(10_000, "DepositWithdraw", "5"), event(10_000, "UpdateBonusBalance", "0.5"),
        play(10_001, "5", "5"), play(10_001, "0", "20"),
    ])
    require(len(result["states"]) == 2 and len(result["transitions"]) == 1, "Synthetic adjacent scopes")
    state, edge = result["states"][0], result["transitions"][0]
    cases["manual_behavior_cells"] += verify_values({
        "REAL_loss_runs": 2, "REAL_losing_rounds": 3, "REAL_bonus_credit_after_loss_count": 1,
        "REAL_loss_deposit_links": 1, "REAL_mean_first_stake_change_after_deposit": 1,
        "REAL_deposit_after_loss_mean_deposit_to_round_seconds": 0,
        "REAL_observed_run_losses_eur": 4,
    }, state)
    require(state["REAL_deposit_after_loss_mean_deposit_eur"] == Decimal("0.015"), "Exact pre-serialization amount")
    encoded = encode_table(*TABLE_SPECS["states"], result["states"])["REAL_deposit_after_loss_mean_deposit_eur"]
    require(encoded[0].as_py() == Decimal("0.02"), "Final signed Decimal export boundary")
    cases["manual_behavior_cells"] += verify_values({
        "REAL_cross_deposit_after_loss_count": 1, "REAL_cross_bonus_credit_after_loss_count": 1,
        "REAL_cross_deposit_after_loss_origin_loss_run_length": 2,
        "REAL_cross_deposit_after_loss_origin_loss_amount_eur": 3,
        "REAL_cross_deposit_after_loss_mean_loss_to_event_seconds": 9997,
        "REAL_cross_deposit_after_loss_mean_event_to_round_seconds": 1,
        "REAL_cross_deposit_after_loss_mean_first_stake_change": Fraction(2, 3),
        "REAL_cross_bonus_credit_after_loss_total_amount_eur": Fraction(2, 5),
        "REAL_cross_bonus_credit_after_loss_mean_loss_to_event_seconds": 1,
        "abs_change__REAL_observed_run_losses_eur": -4,
    }, edge)
    require(result["states"][1]["REAL_win_triggers"] == 0, "Zero-stake payout exclusion")

    boundary = calculate([play(0, "2", "0"), event(20, "BalanceCorrection", "1"),
                          event(5000, "DepositWithdraw", "8")])
    require(len(boundary["states"]) == 2 and not boundary["transitions"], "Synthetic blocked continuity link")
    cases["barrier_controls"] += 1

    # Ten prior stakes of 2 at one-second intervals, then ten future stakes of
    # 4 at two-second intervals. The deposit ties the tenth future round.
    success = calculate([play(n, "2", "2") for n in range(10)] + [play(10, "2", "20")]
                        + [play(10+2*n, "4", "4") for n in range(1, 10)]
                        + [event(30, "DepositWithdraw", "1"), play(30, "4", "4")])
    cases["manual_behavior_cells"] += verify_values({
        "REAL_win_triggers": 1, "REAL_win_complete": 1, "REAL_win_deposit_in_complete_response": 1,
        "REAL_win_mean_stake_change_complete": 1, "REAL_win_mean_prepost_stake_change": 1,
        "REAL_win_mean_prepost_intensity_change": Fraction(-1, 2),
        "REAL_win_mean_seconds_to_deposit_complete": 20,
    }, success["states"][0])
    return dict(cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    require(not args.out.resolve().is_relative_to(ROOT / "data/raw"), "Evidence must be outside raw data")
    start = monotonic()
    tables, common, selected, accounts, analysis, manifest = verified_inputs()
    rates = {name: Fraction(value) for name, value in tomllib.loads(checked_bytes(FX_PATH, FX_SHA).decode())["rates"].items()}
    synthetic = audit_synthetic()
    raw = audit_real(tables, common, selected, accounts, rates)
    analytical = audit_analysis(tables, analysis)
    evidence = {"status": "independently_verified", "manifest_sha256": FAMILY_SHA, "common_manifest_sha256": COMMON_SHA,
                "locked_split_sha256": LOCK_SHA, "artifact_count": len(manifest["artifacts_sha256"]),
                "sampled_training_sources": raw, "analytical_evidence": analytical, "synthetic_evidence": synthetic,
                "training_accounts": len(selected), "legacy_features": 120,
                "state_rows": 2083, "transition_rows": 1807, "wall_seconds": monotonic() - start,
                "signals": "Independent raw source-order calculations and exact rational native money",
                "audit_source_sha256": sha256(Path(__file__).read_bytes()).hexdigest()}
    with args.out.open("x") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps(evidence, sort_keys=True))


if __name__ == "__main__":
    main()
