"""Independent arithmetic, integrity and lineage audit of the bounded F0 pilot."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import io
from itertools import combinations, pairwise
import json
from math import ceil, floor, isclose, isfinite
from pathlib import Path
from statistics import fmean, stdev
from tempfile import TemporaryDirectory
from time import monotonic
import tomllib
from unittest.mock import patch

import pandas as pd
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq


ROOT = Path(__file__).resolve().parents[1]
RESTRICTED = ROOT / "data/processed/session_common"
COMMON = RESTRICTED / "pilot-v1/common"
FAMILY = RESTRICTED / "f0-pilot-v1-verified"
FAMILY_SHA = "a1f942f9327cabbab69e399023f50110ceee3cb9aff192f0de283844ba8a0e64"
INITIAL_SHA = "1b2b7795bb15a3f36690cc17b939117f78962b29f4bc3ab8367fa95ca97630d5"
LOCK = RESTRICTED / "split-v1"
COMMON_SHA = "3be7c4088b64cdd0121662113b99e6789756a687bc8ac7d9c6a52cfbd0108cec"
LOCK_SHA = "d97d005609a6cdf2617f9fab9da5dec4062a19d4d54a7f19f59c57d9a2aa72c6"
ROSTER_SHA = "8f7ad96a0ba742050cc575afa6e7444d087cb2206857f1c9c9afdbcaaae0b46d"
FX_SHA = "e4b5e238cdbd4c9f6d64b73ab8fd33b9a68047a1190d18d17f12781ba165e02b"
FX_PATH = ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml"
EDACONFIG = ROOT / "config/eda_v4.toml"
VALIDATION = ROOT / "config/validation_v4.toml"
FUNDINGS = ("REAL", "BONUS", "MIXED")
SECOND = 1_000_000_000

FINANCIAL = ("deposit_count", "deposit_amount_eur", "withdrawal_count", "withdrawal_amount_eur",
             "mean_deposit_gap_seconds", "bonus_credit_eur", "bonus_debit_eur", "free_round_payout_eur",
             "session_duration_seconds")
GAME = ("rounds", "total_wagered_eur", "total_winnings_eur", "net_gambling_result_eur", "mean_stake_eur",
        "min_stake_eur", "max_stake_eur", "median_stake_eur", "std_stake_sample_eur", "observed_games",
        "losing_rounds", "winning_rounds", "break_even_rounds", "rounds_per_minute", "mean_round_gap_seconds",
        "stake_cv", "loss_round_ratio", "payout_to_stake_ratio", "unique_games_ratio")
GAME_FRACTIONS = {"stake_cv", "loss_round_ratio", "payout_to_stake_ratio", "unique_games_ratio"}
STATES = FINANCIAL + tuple(f"{fund}_{name}" for fund in FUNDINGS for name in GAME)
RELATIVE = frozenset(FINANCIAL) | {f"{fund}_{name}" for fund in FUNDINGS for name in GAME
                                   if name not in GAME_FRACTIONS | {"net_gambling_result_eur"}}
TRANSITIONS = {f"abs_change__{name}" for name in STATES} | {f"rel_change__{name}" for name in RELATIVE}
COVERAGE = ("financial_only", "fx_available", "invalid_numeric_features", "deposit_gap_pair_count",
            "zero_transaction_count", "missing_bonus_amount_count", "bonus_credit_observed_eur",
            "bonus_debit_observed_eur", "free_round_payout_record_count", "missing_free_round_payout_count",
            "withdrawal_reserved_count", "withdrawal_reserved_amount_eur", "withdrawal_cancelled_count",
            "withdrawal_cancelled_amount_eur") + tuple(f"{fund}_{name}" for fund in FUNDINGS
                                                      for name in ("round_gap_pair_count", "positive_stake_round_count"))
LINK_COVERAGE = ("unavailable_origin_features", "unavailable_destination_features", "zero_origin_relative_features")
STATE_COUNTS = {"deposit_count", "withdrawal_count"} | {f"{fund}_{name}" for fund in FUNDINGS
    for name in ("rounds", "observed_games", "losing_rounds", "winning_rounds", "break_even_rounds")}


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def checked_bytes(path, expected=None):
    content = path.read_bytes()
    require(expected is None or sha256(content).hexdigest() == expected, "Pinned artifact digest")
    return content


def read_json(path, expected=None):
    return json.loads(checked_bytes(path, expected))


def verified_table(directory, name, manifest):
    filename = f"{name}.parquet"
    payload = checked_bytes(directory / filename, manifest["artifacts_sha256"][filename])
    return pq.read_table(pa.BufferReader(payload))


def expected_type(table, name):
    if name in {"player_id", "session_id", "transition_id"}:
        return pa.string()
    if name in LINK_COVERAGE or name == "invalid_numeric_features":
        return pa.list_(pa.field("element", pa.string(), nullable=False))
    if name in {"financial_only", "fx_available"}:
        return pa.bool_()
    if name.startswith("rel_change__"):
        return pa.float64()
    base = name.removeprefix("abs_change__")
    if base.endswith("_eur"):
        return pa.decimal128(38, 2)
    if table == "state_coverage" or base in STATE_COUNTS:
        return pa.int64()
    return pa.float64()


def verify_structure(family_path, expected_sha):
    directory = (family_path / ".current").resolve(strict=True)
    require(directory.parent == family_path.resolve() / ".generations", "Family active generation boundary")
    manifest = read_json(directory / "provenance.json", expected_sha)
    require((directory / "provenance.sha256").read_text().strip() == expected_sha
            and manifest["generation_id"] == directory.name
            and manifest["format_version"] == "session-feature-family-v1"
            and (manifest["family"], manifest["family_version"]) == ("F0", "session-aggregates-v1"), "Family identity")
    common_path = (COMMON / ".current").resolve(strict=True)
    common_manifest = read_json(common_path / "provenance.json", COMMON_SHA)
    require(manifest["common_generation"] == {"id": common_path.name, "sha256": COMMON_SHA}
            and manifest["locked_split_sha256"] == common_manifest["split_manifest"]["sha256"] == LOCK_SHA,
            "Common and locked split binding")
    lock_manifest = read_json(LOCK / "manifest.json", LOCK_SHA)
    roster = read_json(LOCK / "roster.json", lock_manifest["artifacts_sha256"]["roster.json"])
    accounts = {row["player_id"]: row for row in roster["accounts"]}
    membership = {row["player_id"]: row["split"] for row in verified_table(LOCK, "splits", lock_manifest).to_pylist()}
    pilot_roster_path = RESTRICTED / "pilot-v1/pilot_roster.json"
    selected = read_json(pilot_roster_path, ROSTER_SHA)["selected_player_ids"]
    require(len(membership) == len(accounts) == 10_000 and len(set(selected)) == 240
            and all(membership[key] == "train" for key in selected), "Locked Training membership")
    common = {name: verified_table(common_path, name, common_manifest).to_pylist()
              for name in ("players", "sessions", "session_links", "gaming_blocks", "context", "splits")}
    require(manifest["scope"] == common_manifest["scope"]
            and manifest["scope"]["kind"] == "training_only_pilot"
            and selected == [row["player_id"] for row in common["players"]] == [row["player_id"] for row in common["splits"]]
            and all(row["split"] == "train" for row in common["splits"]), "Ordered pilot Training roster")
    require(sum(row["source_event_count"] for row in common["players"]) == 697_402, "Accepted event count")
    legacy_path = (ROOT / "data/processed/features").resolve()
    aliases = {"legacy_feature_dictionary": legacy_path / "feature_dictionary.json", "common_pilot_roster": pilot_roster_path}
    for name, digest in manifest["source_fingerprints"].items():
        checked_bytes(aliases.get(name, ROOT / name), digest)
    checked_bytes(FX_PATH, FX_SHA)
    require(manifest["configuration"]["fx_snapshot_sha256"] == FX_SHA, "FX identity")
    expected = {"states": STATES, "state_coverage": COVERAGE,
                "transitions": TRANSITIONS, "transition_coverage": LINK_COVERAGE}
    names = {f"{key}.parquet" for key in expected} | {"feature_dictionary.json", "analysis.json", "legacy_mapping.json"}
    require(set(manifest["artifacts_sha256"]) == names, "Artifact inventory")
    dictionary = read_json(directory / "feature_dictionary.json", manifest["artifacts_sha256"]["feature_dictionary.json"])
    require((dictionary["family"], dictionary["family_version"]) == ("F0", "session-aggregates-v1"), "Dictionary version")
    ordered_links = [row for row in common["session_links"] if row["structurally_eligible"]]
    tables = {}
    for name, columns in expected.items():
        table = verified_table(directory, name, manifest)
        tables[name] = table
        is_state = name.startswith("state")
        key = "session_id" if is_state else "transition_id"
        keys = ["player_id", key]
        require(table.column_names[:2] == keys and set(table.column_names[2:]) == set(columns)
                and table.num_columns == len(columns) + 2, f"Independent exact field membership for {name}")
        require(table.select(keys).to_pylist() == [{column: row[column] for column in keys} for row in
                (common["sessions"] if is_state else ordered_links)], f"Ordered common key alignment for {name}")
        require(table.num_rows == manifest["row_counts"][name] == (2083 if is_state else 1807), "Row count")
        description = dictionary["tables"][name]
        fields = description["fields"]
        require(description["primary_key"] == keys and [f["name"] for f in fields] == table.column_names, "Dictionary key or order")
        for column, field in zip(table.schema, fields, strict=True):
            column_name = column.name
            require(column.type == expected_type(name, column_name) and str(column.type) == field["physical_type"]
                    and column.nullable == field["nullable"] and field["unit"] and field["definition"], "Physical type or semantics")
            role = "key" if column_name in keys else "diagnostic" if name.endswith("coverage") else "predictor"
            require(field["role"] == role, "Predictor isolation")
            if role != "predictor":
                continue
            require(field["null_rule"] and field["zero_rule"], "Missing predictor semantics")
            if is_state:
                require(field["relative_change"] == (column_name in RELATIVE), "Relative applicability")
                if column_name.endswith("_eur"):
                    require(field["rounding"] == state_rounding(column_name), "State rounding dictionary")
            else:
                modifier, feature = column_name.split("__", 1)
                require(field["source_feature"] == feature and field["endpoint_comparability"] and field["operator"] == (
                    "destination - origin" if modifier == "abs_change" else "(destination - origin) / origin"), "Change dictionary")
                if pa.types.is_decimal(column.type):
                    require(field["rounding"] == "ordinary", "Signed change rounding dictionary")

    mapping = read_json(directory / "legacy_mapping.json", manifest["artifacts_sha256"]["legacy_mapping.json"])
    old = (legacy_path / "feature_dictionary.json").read_bytes()
    legacy_names = {name for name in json.loads(old)["features"] if name.startswith("baseline__")}
    require(sha256(old).hexdigest() == mapping["legacy_dictionary_sha256"] and len(legacy_names) == 63
            and set(mapping["definitions"]) == legacy_names, "Complete legacy mapping")
    expected_moved = {"zero_transaction_count", "bonus_credit_observed", "bonus_debit_observed",
                     "missing_bonus_amount_count", "withdrawal_reserved_count", "withdrawal_reserved_amount",
                     "withdrawal_cancelled_count", "withdrawal_cancelled_amount"}
    expected_removed = {"deposit_active_days", "sessions", "mean_session_elapsed_seconds", "median_session_elapsed_seconds",
                        "total_session_elapsed_seconds", "recorded_active_days", "rounds_per_recorded_active_day"}
    destinations = {"free_round_bonus_credit": "free_round_payout_eur", "bonus_credit_observed": "bonus_credit_observed_eur",
                    "bonus_debit_observed": "bonus_debit_observed_eur"}
    for name, row in mapping["definitions"].items():
        namespace, suffix = name.removeprefix("baseline__").split("_", 1)
        if suffix in expected_removed:
            require(row["disposition"] == "removed" and row["destination_table"] is None
                    and row["destination_feature"] is None, "Historical scope mapping")
            continue
        target_table = "state_coverage" if suffix in expected_moved else "states"
        prefix = "" if namespace == "account" else namespace + "_"
        target = prefix + destinations.get(suffix, suffix)
        if target not in expected[target_table]:
            target += "_eur"
        require(target in expected[target_table] and row["destination_table"] == target_table
                and row["destination_feature"] == target and row["reason"]
                and row["disposition"] == ("moved_to_diagnostics" if suffix in expected_moved
                                           else "adapted_to_activity_session_scope"), "Legacy semantic mapping")
    read_json(directory / "analysis.json", manifest["artifacts_sha256"]["analysis.json"])
    evidence = {"family_manifest_sha256": expected_sha, "common_manifest_sha256": COMMON_SHA, "locked_split_sha256": LOCK_SHA,
                "pilot_roster_sha256": ROSTER_SHA, "source_fingerprints": len(manifest["source_fingerprints"]),
                "verified_artifacts": len(names), "verified_dictionary_fields": sum(table.num_columns for table in tables.values()),
                "row_counts": manifest["row_counts"], "legacy_mappings": len(legacy_names), "training_accounts": len(selected)}
    return tables, common, selected, accounts, evidence


def state_rounding(name):
    if name.endswith("total_wagered_eur"):
        return "total_stake"
    if name.endswith("total_winnings_eur"):
        return "total_gross_payout"
    if name.endswith("net_gambling_result_eur"):
        return "net_result"
    return {"deposit_amount_eur": "total_deposits", "withdrawal_amount_eur": "total_withdrawals"}.get(name, "ordinary")


def rounded(value, rule):
    if value is None:
        return None
    scaled = 100 * value
    if rule == "total_stake":
        cent = ceil(scaled)
    elif rule == "total_gross_payout":
        cent = floor(scaled)
    else:
        cent = floor(abs(scaled) + Fraction(1, 2)) * (-1 if scaled < 0 else 1)
    return Fraction(cent, 100)


def native(text):
    if not text.strip():
        return None
    value = Decimal(text)
    return Fraction(value) if value.is_finite() else None


@dataclass
class Source:
    clock: list
    order: list
    kind: list
    amount: list
    payout: list
    rounds: dict
    continuity: list

    @classmethod
    def parse(cls, rows, known, barriers):
        timestamps = [pd.Timestamp(row["timestamp"]) for row in rows]
        require(all(value.tzinfo is not None for value in timestamps), "Naive source clock")
        clock = [value.value for value in timestamps]
        order = [int(row["event_order"]) for row in rows]
        require(all(a <= b for a, b in pairwise(clock)) and all(a < b for a, b in pairwise(order)), "Source chronology")
        kind = [row["event_type"] for row in rows]
        amount = [native(row["amount"]) for row in rows]
        payout = [native(row["win_amount"]) for row in rows]
        rounds = {}
        continuity = []
        segment = 0
        for index, row in enumerate(rows):
            category = kind[index]
            if category == "ROUND":
                stake, win = native(row["bet_amount"]), payout[index]
                if (stake is not None and win is not None and min(stake, win) >= 0
                        and row["game_id"].strip() and row["funding_source"] in FUNDINGS):
                    rounds[index] = (row["funding_source"], row["game_id"], stake, win)
            segment += (category not in known or category in barriers or category.startswith("GameAction:")
                        or (index > 0 and order[index] - order[index-1] != 1)
                        or (category == "ROUND" and index not in rounds))
            continuity.append(segment)
        return cls(clock, order, kind, amount, payout, rounds, continuity)


def rational_sqrt(value):
    with localcontext() as context:
        context.prec = 110
        return Fraction((Decimal(value.numerator) / Decimal(value.denominator)).sqrt())


def funding_features(source, positions, gaps, duration, rate):
    values = [source.rounds[index] for index in positions]
    count = len(values)
    stakes = sorted(row[2] for row in values)
    stake_sum = sum(stakes)
    returned = sum(row[3] for row in values)
    games = len({row[1] for row in values})
    losses = sum(row[3] < row[2] for row in values)
    wins = sum(row[3] > row[2] for row in values)
    mean = Fraction(stake_sum, count) if count else None
    median = (stakes[(count - 1) // 2] + stakes[count // 2]) / 2 if count else None
    deviation = (rational_sqrt(sum((stake - mean) ** 2 for stake in stakes) / (count - 1))
                 if count >= 2 else None)

    def eur(native_value):
        return native_value * rate if rate is not None and native_value is not None else None

    return dict(rounds=count, total_wagered_eur=eur(stake_sum), total_winnings_eur=eur(returned),
                net_gambling_result_eur=eur(returned-stake_sum), mean_stake_eur=eur(mean), min_stake_eur=eur(min(stakes, default=None)),
                max_stake_eur=eur(max(stakes, default=None)), median_stake_eur=eur(median), std_stake_sample_eur=eur(deviation),
                observed_games=games, losing_rounds=losses, winning_rounds=wins, break_even_rounds=count-losses-wins,
                rounds_per_minute=float(Fraction(count * 60 * SECOND, duration)) if duration else None,
                mean_round_gap_seconds=float(Fraction(sum(gaps), len(gaps) * SECOND)) if gaps else None,
                stake_cv=float(deviation / mean) if deviation is not None and mean else None,
                loss_round_ratio=float(Fraction(losses, count)) if count else None,
                payout_to_stake_ratio=float(Fraction(returned, stake_sum)) if stake_sum else None,
                unique_games_ratio=float(Fraction(games, count)) if count else None)


def finance_features(source, first, last, context, rate):
    def of_type(positions, kind):
        return [index for index in positions if source.kind[index] == kind]

    transactions = of_type(range(first, last + 1), "DepositWithdraw")
    deposits = [index for index in transactions if source.amount[index] is not None and source.amount[index] > 0]
    withdrawals = [index for index in transactions if source.amount[index] is not None and source.amount[index] < 0]
    pairs = [source.clock[b] - source.clock[a] for a, b in pairwise(deposits)
             if source.continuity[a] == source.continuity[b]]
    bonuses = [source.amount[p] for p in of_type(context, "UpdateBonusBalance")]
    free_rounds = [source.payout[p] for p in of_type(context, "FreeRound")]
    reserved = [source.amount[p] for p in of_type(context, "WithdrawalReserved")]
    cancelled = [source.amount[p] for p in of_type(context, "WithdrawalCancelled")]
    good_free = [amount for amount in free_rounds if amount is not None and amount >= 0]
    missing = bonuses.count(None)
    credit = sum(x for x in bonuses if x is not None and x > 0)
    debit = -sum(x for x in bonuses if x is not None and x < 0)

    def eur(native_value):
        return native_value * rate if rate is not None and native_value is not None else None

    states = dict(deposit_count=len(deposits), deposit_amount_eur=eur(sum(source.amount[i] for i in deposits)),
                  withdrawal_count=len(withdrawals), withdrawal_amount_eur=eur(-sum(source.amount[i] for i in withdrawals)),
                  mean_deposit_gap_seconds=float(Fraction(sum(pairs), len(pairs) * SECOND)) if pairs else None,
                  bonus_credit_eur=eur(credit) if not missing else None, bonus_debit_eur=eur(debit) if not missing else None,
                  free_round_payout_eur=eur(sum(good_free)) if len(good_free) == len(free_rounds) else None,
                  session_duration_seconds=float(Fraction(source.clock[last] - source.clock[first], SECOND)))
    coverage = dict(fx_available=(rate is not None), invalid_numeric_features=[], deposit_gap_pair_count=len(pairs),
                    zero_transaction_count=sum(source.amount[i] == 0 for i in context if source.kind[i] == "DepositWithdraw"),
                    missing_bonus_amount_count=missing, bonus_credit_observed_eur=eur(credit), bonus_debit_observed_eur=eur(debit),
                    free_round_payout_record_count=len(free_rounds), missing_free_round_payout_count=len(free_rounds) - len(good_free),
                    withdrawal_reserved_count=len(reserved), withdrawal_cancelled_count=len(cancelled),
                    withdrawal_reserved_amount_eur=eur(-sum(reserved)) if all(x is not None and x <= 0 for x in reserved) else None,
                    withdrawal_cancelled_amount_eur=eur(sum(cancelled)) if all(x is not None and x >= 0 for x in cancelled) else None)
    return states, coverage


def reconstruct_states(source, sessions, blocks, context_rows, rate):
    blocks_by_session = defaultdict(list)
    context_by_session = defaultdict(list)
    for row in blocks:
        blocks_by_session[row["session_id"]].append(row)
    for row in context_rows:
        position = row["source_position"]
        require(source.kind[position] == row["event_type"] and source.order[position] == row["source_order"], "Context source linkage")
        if row["assignment"] == "in_session":
            context_by_session[row["session_id"]].append(position)
    covered = []
    outputs, coverage = [], []
    for session in sessions:
        session_id = session["session_id"]
        first, last = session["first_event_position"], session["last_event_position"]
        duration = source.clock[last] - source.clock[first]
        require(duration == session["duration_ns"] and source.order[first] == session["first_source_order"]
                and source.order[last] == session["last_source_order"], "Session source linkage")
        positions_by_fund = defaultdict(list)
        gaps_by_fund = defaultdict(list)
        contexts = context_by_session[session_id]
        require(all(first < index < last for index in contexts), "Context escaped state boundaries")
        state, support = finance_features(source, first, last, contexts, rate)
        require(state["deposit_count"] == session["deposit_count"] and state["withdrawal_count"] == session["withdrawal_count"],
                "Session transaction counts")
        for block in blocks_by_session[session_id]:
            start, end = block["first_round_position"], block["last_round_position"]
            positions = [index for index in range(start, end + 1) if index in source.rounds]
            category = block["funding_source"]
            require(first <= start <= end <= last and len(positions) == block["round_count"]
                    and positions[0] == start and positions[-1] == end
                    and all(source.rounds[index][0] == category for index in positions)
                    and source.continuity[start] == source.continuity[end], "Round block source linkage")
            positions_by_fund[category].extend(positions)
            gaps_by_fund[category].extend(source.clock[b] - source.clock[a] for a, b in pairwise(positions))
            covered.extend(positions)
        support["financial_only"] = not any(positions_by_fund.values())
        for category in FUNDINGS:
            positions = positions_by_fund[category]
            gaps = gaps_by_fund[category]
            require(len(positions) == session[f"{category.lower()}_round_count"], "State funding count")
            state.update({f"{category}_{name}": value for name, value in
                          funding_features(source, positions, gaps, duration, rate).items()})
            support[f"{category}_round_gap_pair_count"] = len(gaps)
            support[f"{category}_positive_stake_round_count"] = sum(source.rounds[index][2] > 0 for index in positions)
        ids = {"player_id": session["player_id"], "session_id": session_id}
        outputs.append(ids | state)
        coverage.append(ids | support)
    require(covered == list(source.rounds), "Common blocks failed to partition sampled eligible rounds")
    return outputs, coverage


def reconstruct_changes(states, links, field_order):
    states_by_key = {(row["player_id"], row["session_id"]): row for row in states}
    outputs, coverage = [], []
    for link in links:
        if not link["structurally_eligible"]:
            continue
        player = link["player_id"]
        origin = states_by_key[player, link["from_session_id"]]
        destination = states_by_key[player, link["to_session_id"]]
        ids = {"player_id": player, "transition_id": link["transition_id"]}
        changes, origin_unavailable, destination_unavailable, zero = {}, [], [], []
        for name in field_order:
            left, right = origin[name], destination[name]
            if left is None:
                origin_unavailable.append(name)
            if right is None:
                destination_unavailable.append(name)
            present = left is not None and right is not None
            changes[f"abs_change__{name}"] = right - left if present else None
            if name in RELATIVE:
                if present and left == 0:
                    zero.append(name)
                changes[f"rel_change__{name}"] = float((Fraction(right) - Fraction(left)) / Fraction(left)) if present and left > 0 else None
        outputs.append(ids | changes)
        coverage.append(ids | dict(unavailable_origin_features=origin_unavailable,
                                 unavailable_destination_features=destination_unavailable, zero_origin_relative_features=zero))
    return outputs, coverage


def verify_values(expected, observed, *, table, exported=True):
    checks = Counter()
    require(len(expected) == len(observed), "Raw sample row count")
    for want, got in zip(expected, observed, strict=True):
        require(set(want) == set(got), "Raw sample field identities")
        for name, value in want.items():
            actual = got[name]
            if name in {"player_id", "session_id", "transition_id"}:
                require(actual == value, "Raw sample key alignment")
                continue
            checks["cells"] += 1
            if value is None:
                checks["nulls"] += 1
                same = actual is None
            elif isinstance(value, Fraction):
                checks["monetary"] += 1
                if not isinstance(actual, Decimal):
                    same = False
                elif exported:
                    rule = state_rounding(name) if table == "states" else "ordinary"
                    same = Fraction(actual) == rounded(value, rule)
                else:
                    same = abs(Fraction(actual) - value) <= max(abs(value), 1) * Fraction(1, 10 ** 74)
            elif isinstance(value, float):
                same = actual is not None and isclose(value, actual, rel_tol=2e-13, abs_tol=3e-14)
            else:
                same = actual == value
            require(same, f"Independent scalar mismatch in {table}.{name}")
    return checks


def policy():
    known = tomllib.loads(VALIDATION.read_text())["known_event_types"]
    barriers = tomllib.loads(EDACONFIG.read_text())["additional_continuity_break_types"]
    return set(known), set(barriers)


def sample_selected(common, selected, accounts):
    players = {row["player_id"]: row for row in common["players"]}
    financial, mixed, links = Counter(), Counter(), Counter()
    for row in common["sessions"]:
        financial[row["player_id"]] += row["financial_only"]
        mixed[row["player_id"]] += row["mixed_round_count"]
    for row in common["session_links"]:
        links[row["player_id"]] += row["structurally_eligible"]
    result = []
    for package in ("p1", "p2"):
        candidates = [key for key in selected if accounts[key]["source_package"] == package
                      and players[key]["source_event_count"] <= 12_000]
        rankings = (lambda key: (-financial[key], players[key]["source_event_count"]),
                    lambda key: (-mixed[key], accounts[key]["currency"] == "EUR"),
                    lambda key: (accounts[key]["currency"] == "EUR", -links[key], players[key]["source_event_count"]))
        for rank in rankings:
            result.append(min((key for key in candidates if key not in result), key=lambda key: (rank(key), key)))
    return result


def replay_sample(tables, common, selected, accounts, rates):
    observed = {}
    for name, table in tables.items():
        by_account = defaultdict(list)
        for row in table.to_pylist():
            by_account[row["player_id"]].append(row)
        observed[name] = by_account
    field_order = tables["states"].column_names[2:]
    counts, packages, currencies, comparisons = Counter(), Counter(), Counter(), defaultdict(Counter)
    known, barriers = policy()
    for key in sample_selected(common, selected, accounts):
        require(key in selected, "Raw replay escaped accepted Training roster")
        account = accounts[key]
        package = account["source_package"]
        directory = (ROOT / f"data/raw/{package}/csv").resolve()
        path = (ROOT / f"data/raw/{package}" / account["relative_path"]).resolve(strict=True)
        require(path.is_relative_to(directory), "Raw replay escaped admitted package boundary")
        content = checked_bytes(path, account["source_sha256"])
        rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
        require(all(row["player_id"] == account["provider_id"] for row in rows), "Raw account ownership")
        source = Source.parse(rows, known, barriers)
        named = {name: [row for row in common[name] if row["player_id"] == key]
                 for name in ("sessions", "gaming_blocks", "context", "session_links")}
        rate = rates.get(account["currency"])
        states, coverage = reconstruct_states(source, named["sessions"], named["gaming_blocks"], named["context"], rate)
        transitions, edge_coverage = reconstruct_changes(states, named["session_links"], field_order)
        for name, expected in (("states", states), ("state_coverage", coverage),
                               ("transitions", transitions), ("transition_coverage", edge_coverage)):
            comparisons[name].update(verify_values(expected, observed[name][key], table=name))
            counts[name] += len(expected)
        counts.update(source_events=len(rows), eligible_rounds=len(source.rounds), timestamp_ties=sum(a == b for a, b in pairwise(source.clock)),
                      financial_only_states=sum(row["financial_only"] for row in coverage),
                      mixed_rounds=sum(row["MIXED_rounds"] for row in states),
                      unavailable_links=sum(not row["structurally_eligible"] for row in named["session_links"]))
        for edge, unrounded in zip((edge for edge in named["session_links"] if edge["structurally_eligible"]), transitions, strict=True):
            for column in (name for name in STATES if name.endswith("_eur")):
                origin = next(row for row in states if row["session_id"] == edge["from_session_id"])[column]
                destination = next(row for row in states if row["session_id"] == edge["to_session_id"])[column]
                if origin is not None and destination is not None:
                    pre = rounded(unrounded[f"abs_change__{column}"], "ordinary")
                    post = rounded(destination, state_rounding(column)) - rounded(origin, state_rounding(column))
                    counts["money_changes_distinguished_from_rounded_endpoints"] += pre != post
        packages[package] += 1
        currencies[account["currency"]] += 1
    require(counts["money_changes_distinguished_from_rounded_endpoints"] > 0, "Sample must distinguish transition rounding timing")
    return {"sample_accounts": sum(packages.values()), "packages": packages, "currencies": currencies,
            "counts": counts, "comparisons": comparisons}


def synthetic_events():
    rows = []
    start = pd.Timestamp("2026-03-03T00:00:00Z")

    def add(second, kind, *, amount="", payout="", stake="", funding="", game="", ns=0):
        ordinal = len(rows) + 1
        rows.append({"player_id": "synthetic-f0-audit", "event_id": str(ordinal), "event_order": str(ordinal),
                     "event_type": kind, "timestamp": (start + pd.Timedelta(second*SECOND + ns, unit="ns")).isoformat(),
                     "amount": amount, "win_amount": payout, "bet_amount": stake, "game_id": game,
                     "funding_source": funding, "balance_after": ""})

    def round_at(second, stake, payout, *, funding="REAL", game="a", ns=0):
        add(second, "ROUND", stake=stake, payout=payout, funding=funding, game=game, ns=ns)

    add(0, "DepositWithdraw", amount="10")
    add(0, "DepositWithdraw", amount="2")
    round_at(0, "1", "1")
    round_at(0, "2", "0", game="b", ns=1)
    round_at(2, "3", "4")
    add(3, "BalanceCorrection", amount="1")
    round_at(4, "4", "5")
    round_at(8, "5", "0")
    round_at(9, "0", "1", funding="BONUS")
    round_at(9, "1.000003", "1.000004", funding="MIXED")
    add(10, "UpdateBonusBalance", amount="9")
    add(11, "UpdateBonusBalance")
    add(12, "FreeRound", payout="2")
    add(13, "WithdrawalReserved", amount="-8")
    add(14, "WithdrawalCancelled", amount="8")
    add(15, "DepositWithdraw", amount="0")
    add(16, "DepositWithdraw", amount="-3")
    add(20, "UpdateBonusBalance", amount="60")
    round_at(7200, "0.1", "0.2")
    round_at(7200, "0", "0", funding="BONUS")
    add(7201, "DepositWithdraw", amount="-1")
    add(9000, "BalanceCorrection", amount="1")
    add(16000, "DepositWithdraw", amount="2")
    return rows


def verify_synthetic(rates):
    from audit.f0_session_pilot import TABLE_SPECS
    from gambling_research.config import ValidationConfig
    from gambling_research.eda.config import EDAConfig
    from gambling_research.eda.coverage import prepare_player_view
    from gambling_research.features.common_data import ACCOUNT_NAMESPACE, ResearchIdentity, prepare_common_account
    from gambling_research.features.f0_state import extract_account
    from gambling_research.features.f0_transition import extract_transitions
    from gambling_research.features.family_publication import encode_table
    from gambling_research.features.fixed_fx import FixedFXSnapshot
    from gambling_research.normalization import normalize

    fixture = synthetic_events()
    known, barriers = policy()
    source = Source.parse(fixture, known, barriers)
    fx = FixedFXSnapshot.load(FX_PATH)
    validation, eda = ValidationConfig.load(VALIDATION), EDAConfig.load(EDACONFIG)
    cells = Counter()
    for currency in ("KZT", "ZZZ"):
        view = prepare_player_view("synthetic.csv", "synthetic-f0-audit", currency, normalize(pd.DataFrame(fixture)), validation, eda)
        common = prepare_common_account(view, source_package="p1", namespace=ACCOUNT_NAMESPACE,
                                        currency_status="known", fx=fx, identity=ResearchIdentity(b"f"*32)).tables
        names = ["sessions", "gaming_blocks", "context"]
        arguments = [common[name] for name in names]
        rate = rates.get(currency)
        states, coverage = reconstruct_states(source, *arguments, rate)
        changes, link_coverage = reconstruct_changes(states, common["session_links"], STATES)
        require([row["structurally_eligible"] for row in common["session_links"]] == [True, False], "Synthetic link opportunities")
        first, next_session, singleton = states
        first_support, _, last_support = coverage
        require((first["session_duration_seconds"], first["deposit_count"], first["withdrawal_count"],
                 first["mean_deposit_gap_seconds"], first["REAL_mean_round_gap_seconds"], first_support["REAL_round_gap_pair_count"],
                 first["REAL_losing_rounds"], first["REAL_winning_rounds"], first["REAL_break_even_rounds"],
                 first["MIXED_winning_rounds"], first_support["missing_bonus_amount_count"], first_support["free_round_payout_record_count"],
                 first_support["withdrawal_reserved_count"], first_support["withdrawal_cancelled_count"], first_support["zero_transaction_count"],
                 last_support["financial_only"], singleton["session_duration_seconds"]) ==
                (16.0, 2, 1, 0.0, 2.0, 3, 2, 2, 1, 1, 1, 1, 1, 1, 1, True, 0.0), "Hand-computed synthetic count, gap and duration cases")
        require(first["bonus_credit_eur"] is None and first["bonus_debit_eur"] is None
                and singleton["REAL_rounds_per_minute"] is None and first["BONUS_payout_to_stake_ratio"] is None,
                "Hand-computed incomplete monetary and numeric opportunities")
        if rate:
            require((first["REAL_total_wagered_eur"], first["REAL_total_winnings_eur"], first["REAL_net_gambling_result_eur"],
                     first["REAL_median_stake_eur"], first_support["bonus_credit_observed_eur"]) ==
                    (15*rate, 10*rate, -5*rate, 3*rate, 9*rate), "Hand-computed monetary state fixture")
            column = "REAL_total_wagered_eur"
            require(rounded(first[column], "total_stake") == Fraction(3, 100)
                    and rounded(next_session[column], "total_stake") == Fraction(1, 100)
                    and rounded(changes[0][f"abs_change__{column}"], "ordinary") == Fraction(-3, 100)
                    and isclose(changes[0][f"rel_change__{column}"], -149/150), "Hand-computed change uses unrounded values")
        else:
            require(first["REAL_total_wagered_eur"] is None and first["REAL_rounds"] == 5
                    and first["REAL_payout_to_stake_ratio"] == 2/3, "Unsupported FX preserves nonmonetary values")
        actual, actual_coverage = extract_account(view, *arguments, fx)
        actual_changes, actual_link_coverage = extract_transitions(actual, common["session_links"])
        expected = dict(states=states, state_coverage=coverage, transitions=changes, transition_coverage=link_coverage)
        observed = dict(states=actual, state_coverage=actual_coverage, transitions=actual_changes, transition_coverage=actual_link_coverage)
        for name in expected:
            result = verify_values(expected[name], observed[name], table=name, exported=False)
            cells["unrounded_checks"] += result["cells"]
            result = verify_values(expected[name], encode_table(*TABLE_SPECS[name], observed[name]).to_pylist(), table=name)
            cells["serialized_checks"] += result["cells"]
    return {"fixture_currencies": ["KZT", "unsupported"], "sessions_per_fixture": 3, "eligible_links_per_fixture": 1,
            "tested_cases": ["tied deposit", "nanosecond clock", "unequal gaming blocks", "funding switch", "zero stake",
                             "exact sub-cent outcome", "missing bonus", "financial-only singleton", "ineligible link",
                             "unsupported FX", "difference before export rounding"], **cells}


def rejects(action, exception_type, fragment):
    try:
        action()
    except exception_type as exc:
        require(fragment in str(exc), "Failure differs from expected validation")
    else:
        raise AssertionError("Family failed to reject independent fault injection")


def replace_first(table, column, value):
    i = table.column_names.index(column)
    values = table[column].to_pylist()
    values[0] = value
    return table.set_column(i, table.schema.field(i), pa.array(values, type=table.schema.field(i).type))


def verify_publication(scratch, final_path, tables):
    from audit.f0_session_pilot import TABLE_SPECS
    from gambling_research.features.common_parquet import read_common
    from gambling_research.features import family_publication as publication

    common = read_common(COMMON)
    family = publication.read_family(final_path, common, TABLE_SPECS)
    require(all(table.equals(family.tables[name]) for name, table in tables.items()), "Corrected production read equality")
    metadata = {key: family.manifest[key] for key in ("family", "family_version", "configuration", "source_fingerprints")}
    faults = []

    def publish(path, binding, payload):
        return publication.publish_family(path, binding, TABLE_SPECS, payload, metadata=metadata, documents=family.documents)

    for table_name, column, altered_value in (("sessions", "session_id", "independent-forged-session"),
                                              ("players", "player_id", "independent-forged-player"),
                                              ("splits", "split", "test"),
                                              ("session_links", "structurally_eligible",
                                               not common.tables["session_links"]["structurally_eligible"][0].as_py())):
        modified = replace(common, tables=common.tables | {table_name: replace_first(common.tables[table_name], column, altered_value)})
        changed_payload = tables
        if table_name == "sessions":
            changed_payload = tables | {name: replace_first(tables[name], column, altered_value)
                                        for name in ("states", "state_coverage")}
        message = f"Cached common {table_name} projection differs"
        target = scratch / "altered-common"
        rejects(lambda: publish(target, modified, changed_payload), ValueError, message)
        require(not (target / ".current").exists(), "Mismatched binding must not activate")
        rejects(lambda: publication.read_family(final_path, modified, TABLE_SPECS), ValueError, message)
        faults.append(f"writer_and_reader_reject_cached_{table_name}_substitution")

    target = scratch / "round-trip"
    first = publish(target, common, tables)
    checksum = sha256((first / "provenance.json").read_bytes()).hexdigest()
    with patch.object(publication, "_replace_link", side_effect=OSError("independent activation interruption")):
        rejects(lambda: publish(target, common, tables), OSError, "activation interruption")
    require((target / ".current").resolve() == first
            and sha256((first / "provenance.json").read_bytes()).hexdigest() == checksum,
            "Interruption altered the prior immutable generation")
    require(publication.read_family(target, common, TABLE_SPECS).directory == first, "Previous generation no longer readable")
    faults.append("interrupted_activation_preserves_reader")
    (first / "analysis.json").write_bytes(b"{}")
    rejects(lambda: publication.read_family(target, common, TABLE_SPECS), ValueError, "SHA-256 mismatch")
    faults.append("corrupted_report_bytes_rejected")
    return {"faults_rejected": faults, "direct_writer_and_reader_correction_checks": 8}


# Independent metadata and analytical replay from the aggregate reviewer.

def _aggregate_close(observed, expected, field):
    if expected is None or isinstance(expected, (str, bool, int)):
        require(observed == expected, f"Aggregate mismatch for {field}: {observed!r} != {expected!r}")
    else:
        require(isinstance(observed, (int, float)) and
                           isclose(observed, expected, rel_tol=5e-13, abs_tol=1e-12),
                           f"Numeric aggregate mismatch for {field}: {observed!r} != {expected!r}")


def _aggregate_match(observed, expected, field):
    require(set(observed) == set(expected), f"Aggregate field membership differs for {field}")
    for name, target in expected.items():
        if isinstance(target, dict):
            _aggregate_match(observed[name], target, f"{field}.{name}")
        else:
            _aggregate_close(observed[name], target, f"{field}.{name}")


_AGGREGATE_QUANTILES = {"p25": Fraction(1, 4), "median": Fraction(1, 2), "p75": Fraction(3, 4),
                        "p90": Fraction(9, 10), "p95": Fraction(19, 20), "p99": Fraction(99, 100)}
_AGGREGATE_FUNDINGS = {"REAL", "BONUS", "MIXED"}


def _aggregate_counts(values):
    finite_observations = [value for value in values if value is not None]
    return {"available": len(finite_observations),
            "null": len(values) - len(finite_observations),
            "zero": finite_observations.count(0),
            "nonfinite": sum(not isfinite(value) for value in finite_observations),
            "distinct": len(set(finite_observations)),
            "constant": len(set(finite_observations)) == 1}


def _aggregate_distribution(values):
    result = _aggregate_counts(values)
    numbers = sorted(float(value) for value in values if value is not None and isfinite(value))
    lengths = len(numbers)
    result.update(mean=fmean(numbers) if numbers else None,
                  std_sample=stdev(numbers) if lengths > 1 else None,
                  min=numbers[0] if numbers else None,
                  max=numbers[-1] if numbers else None)
    for name, probability in _AGGREGATE_QUANTILES.items():
        if not numbers:
            result[name] = None
            continue
        position = (lengths - 1) * probability
        integer, remainder = divmod(position.numerator, position.denominator)
        weight = remainder / position.denominator
        result[name] = (1 - weight) * numbers[integer] + weight * numbers[min(integer + 1, lengths - 1)]
    return result


def _aggregate_funding(feature):
    prefix = feature.split("_", 1)[0]
    return prefix if prefix in _AGGREGATE_FUNDINGS else None


def _aggregate_opportunity(feature, states, coverage):
    funding = _aggregate_funding(feature)
    if feature == "mean_deposit_gap_seconds":
        basis = "compatible adjacent deposit pairs"
        counts = coverage["deposit_gap_pair_count"]
    elif funding and feature.endswith("_mean_round_gap_seconds"):
        basis = "eligible gaming-block round pairs"
        counts = coverage[f"{funding}_round_gap_pair_count"]
    else:
        counts = None
    if counts is not None:
        return {"basis": basis, "positive": len([n for n in counts if n]), "pairs": sum(counts)}
    if funding is None:
        return None
    name = feature[len(funding) + 1:]
    rounds = states[f"{funding}_rounds"]
    stakes = coverage[f"{funding}_positive_stake_round_count"]
    if name == "rounds_per_minute":
        return {"basis": "positive activity-session duration",
                "positive": sum(value > 0 for value in states["session_duration_seconds"])}
    if name == "stake_cv":
        return {"basis": "two eligible rounds and positive mean stake",
                "positive": sum(rounds[i] > 1 and stakes[i] != 0 for i in range(len(rounds)))}
    if name == "std_stake_sample_eur":
        return {"basis": "two or more eligible rounds", "positive": sum(n > 1 for n in rounds)}
    if name == "payout_to_stake_ratio":
        return {"basis": "positive total stake", "positive": sum(n != 0 for n in stakes)}
    if name in {"loss_round_ratio", "unique_games_ratio", "mean_stake_eur", "median_stake_eur",
                "min_stake_eur", "max_stake_eur"}:
        return {"basis": "at least one eligible round", "positive": sum(n != 0 for n in rounds)}
    return None


def _aggregate_redundancy(columns, actual, minimum, pearson_threshold, equality_threshold):
    names = list(columns)
    vectors = np.asarray([[float(x) if x is not None else np.nan for x in columns[name]]
                          for name in names], dtype=np.float64)
    expected = {}
    for i, j in combinations(range(len(names)), 2):
        indices, = np.nonzero(np.isfinite(vectors[i]) & np.isfinite(vectors[j]))
        n = len(indices)
        if n < minimum:
            continue
        a, b = vectors[i, indices], vectors[j, indices]
        x, y = a - np.mean(a), b - np.mean(b)
        xx, yy = float(np.dot(x, x)), float(np.dot(y, y))
        if not xx or not yy or np.min(a) == np.max(a) or np.min(b) == np.max(b):
            continue
        correlation = float(np.dot(x, y)) / (xx * yy) ** .5
        if np.count_nonzero(a == b) / n >= equality_threshold:
            left, right = columns[names[i]], columns[names[j]]
            equal = sum(left[k] == right[k] for k in indices) / n
        else:
            equal = None
        near_equal = equal is not None and equal >= equality_threshold
        if abs(correlation) >= pearson_threshold or near_equal:
            expected[names[i], names[j]] = {"paired": n, "pearson_r": correlation,
                                           "near_identical": near_equal, "numerically_equal_fraction": equal}
    by_pair = {(row["left"], row["right"]): {name: value for name, value in row.items()
                                               if name not in {"left", "right"}}
               for row in actual}
    require(len(by_pair) == len(actual) and set(expected) == set(by_pair),
                       "Redundancy pair membership differs")
    for pair, target in expected.items():
        _aggregate_match(by_pair[pair], target, f"redundancy.{pair}")
    return {"tested_pair_candidates": len(names) * (len(names) - 1) // 2,
            "flagged_pairs": len(expected), "near_identical_pairs": sum(row["near_identical"] for row in expected.values())}


def _aggregate_analysis(states, transitions, coverage, link_coverage, links, report):
    require(set(states) == set(report["states"]) and set(transitions) == set(report["transitions"]),
                       "Report predictor coverage differs")
    require(len(coverage["financial_only"]) == len(states["deposit_count"]), "State coverage length")
    invalid = Counter(feature for features in coverage["invalid_numeric_features"] for feature in features)
    missing_origin, missing_destination, denominator_zero = Counter(), Counter(), Counter()
    state_index = {key: i for i, key in enumerate(zip(coverage["player_id"], coverage["session_id"], strict=True))}
    relative_features = {name.partition("__")[2] for name in transitions if name.startswith("rel_change__")}
    require(len(links) == len(link_coverage["player_id"]), "Transition coverage length")
    monetary_relative = {name for name in relative_features if name.endswith("_eur")}
    for i, link in enumerate(links):
        player_id = link["player_id"]
        require((player_id, link["transition_id"]) ==
                           (link_coverage["player_id"][i], link_coverage["transition_id"][i]),
                           "Transition coverage alignment differs")
        start = state_index[player_id, link["from_session_id"]]
        end = state_index[player_id, link["to_session_id"]]
        absent_start = [feature for feature in states if states[feature][start] is None]
        absent_end = [feature for feature in states if states[feature][end] is None]
        require(absent_start == link_coverage["unavailable_origin_features"][i]
                           and absent_end == link_coverage["unavailable_destination_features"][i],
                           "Transition endpoint availability differs from states")
        observed_zeros = set(link_coverage["zero_origin_relative_features"][i])
        available_rounded_zeros = {name for name in relative_features
                                   if states[name][start] == 0 and states[name][end] is not None}
        require(observed_zeros <= available_rounded_zeros and
                           observed_zeros - monetary_relative == available_rounded_zeros - monetary_relative,
                           "Transition zero-origin availability differs from states")
        for feature, values in transitions.items():
            operator, base = feature.split("__", 1)
            absent = base in absent_start or base in absent_end
            if operator == "rel_change":
                absent = absent or base in observed_zeros
            require((values[i] is None) == absent, "Transition nulls differ from endpoint diagnostics")
        missing_origin.update(absent_start)
        missing_destination.update(absent_end)
        denominator_zero.update(observed_zeros)

    finance_indices = [i for i, value in enumerate(coverage["financial_only"]) if value]
    gaming_indices = [i for i, value in enumerate(coverage["financial_only"]) if not value]
    for feature, values in states.items():
        independently = _aggregate_distribution(values)
        independently.update(funding=_aggregate_funding(feature), invalid_calculations=invalid[feature],
                             opportunity=_aggregate_opportunity(feature, states, coverage),
                             by_session_kind={"financial_only": _aggregate_counts([values[i] for i in finance_indices]),
                                              "gaming": _aggregate_counts([values[i] for i in gaming_indices])})
        _aggregate_match(report["states"][feature], independently, f"states.{feature}")
    for feature, values in transitions.items():
        kind, base = feature.split("__", 1)
        independently = _aggregate_distribution(values)
        is_relative = kind == "rel_change"
        independently.update(funding=_aggregate_funding(base), invalid_calculations=independently["nonfinite"],
                             positive_changes=sum(x is not None and x > 0 for x in values),
                             negative_changes=sum(x is not None and x < 0 for x in values),
                             zero_changes=independently["zero"], unavailable_origin=missing_origin[base],
                             unavailable_destination=missing_destination[base],
                             undefined_relative_changes=independently["null"] if is_relative else None,
                             zero_origin_with_evaluable_endpoints=denominator_zero[base] if is_relative else None)
        _aggregate_match(report["transitions"][feature], independently, f"transitions.{feature}")
    diag_names = set(coverage) - {"player_id", "session_id", "invalid_numeric_features"}
    require(diag_names == set(report["state_diagnostics"]), "State diagnostic report coverage differs")
    for feature in diag_names:
        independently = _aggregate_distribution([int(v) if isinstance(v, bool) else v for v in coverage[feature]])
        _aggregate_match(report["state_diagnostics"][feature], independently, f"state_diagnostics.{feature}")
    require(report["invalid_calculations"] == {
        "failure_policy": "Invalid or overflowed required values abort publication.",
        "monetary_overflow_or_serialization_failures": 0, "nonfinite_published_cells": 0,
        "state_values_unrepresentable_as_float64": sum(invalid.values())} and
        all(isfinite(v) for kinds in (states, transitions) for values in kinds.values() for v in values if v is not None),
        "Published finite numerical coverage differs")
    redundancy = report["redundancy"]
    settings = (redundancy["minimum_finite_pairs"], redundancy["minimum_abs_pearson"],
                redundancy["minimum_equal_fraction"])
    require(settings == (30, 0.98, 0.99), "Declared descriptive redundancy settings changed")
    return {"state_features": len(states), "transition_features": len(transitions),
            "state_diagnostics": len(diag_names), "financial_only_sessions": len(finance_indices),
            "opportunity_entries": sum(row["opportunity"] is not None for row in report["states"].values()),
            "independently_reconciled_transition_endpoint_rows": len(links),
            "redundancy": {name: _aggregate_redundancy(data, redundancy[name], *settings)
                           for name, data in (("states", states), ("transitions", transitions))}}


def _aggregate_legacy_funding(root, inputs, rows, account_index, rates, family):
    legacy = root / "data" / "processed" / "features"
    source = json.loads(checked_bytes(legacy / "provenance.json"))
    fingerprints = source["artifacts_sha256"]
    checked_bytes(legacy / "feature_dictionary.json", fingerprints["feature_dictionary.json"])
    require(family["source_fingerprints"]["legacy_feature_dictionary"] ==
                       fingerprints["feature_dictionary.json"], "Legacy dictionary binding")
    for account in inputs:
        item = account_index[account]
        source_key = f'{item["source_package"]}/{item["relative_path"]}'
        require(source["raw_input_sha256"][source_key] == item["source_sha256"],
                           "Legacy baseline uses a different source fingerprint")
    by_provider = {(v["source_package"], v["provider_id"]): account
                   for account, v in account_index.items() if account in inputs}
    legacy_observations = {}
    with io.TextIOWrapper(io.BytesIO(checked_bytes(legacy / "observation_index.csv",
                                                    fingerprints["observation_index.csv"])),
                          encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            key = (row["source_package"], row["player_id"])
            if key not in by_provider or Fraction(row["session_gap_minutes"]) != 60:
                continue
            account = by_provider[key]
            require(row["history_mode"] == "full_history" and
                               row["currency"] == account_index[account]["currency"],
                               "Legacy selected reference scope or currency differs")
            require(row["observation_id"] not in legacy_observations, "Duplicate legacy observation ID")
            legacy_observations[row["observation_id"]] = account
    require(len(legacy_observations) == len(inputs) and set(legacy_observations.values()) == inputs,
                       "Legacy observation coverage differs")
    reference = {}
    with io.TextIOWrapper(io.BytesIO(checked_bytes(legacy / "baseline.csv", fingerprints["baseline.csv"])),
                          encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            account = legacy_observations.get(row["observation_id"])
            if account is not None:
                require(account not in reference, "Duplicate account in legacy baseline")
                reference[account] = row
    groups = defaultdict(list)
    for row in rows:
        groups[row["player_id"]].append(row)
    require(set(groups) == set(reference) == inputs, "Published or legacy account coverage differs")

    count_names = ("rounds", "losing_rounds", "winning_rounds", "break_even_rounds")
    suffixes = ("total_wagered", "total_winnings", "net_gambling_result")
    round_totals = Counter()
    maximum_errors = {name: Fraction(0) for name in suffixes}
    nonzero_group_differences = Counter()
    for account, sessions in groups.items():
        rate = Fraction(rates[account_index[account]["currency"]])
        legacy_row = reference[account]
        for funding in sorted(_AGGREGATE_FUNDINGS):
            for session in sessions:
                require(sum(session[f"{funding}_{name}"] for name in count_names[1:])
                                   == session[f"{funding}_rounds"], "Published session round outcomes do not partition rounds")
            for name in count_names:
                actual = sum(row[f"{funding}_{name}"] for row in sessions)
                expected = int(legacy_row[f"baseline__{funding}_{name}"])
                require(actual == expected, f"Legacy per-account {funding} {name} differs")
                if name == "rounds":
                    round_totals[funding] += actual
            opportunities = sum(row[f"{funding}_rounds"] > 0 for row in sessions)
            for name in suffixes:
                values = [row[f"{funding}_{name}_eur"] for row in sessions]
                require(all(value is not None for value in values) and
                                   all(value == 0 for value, session in zip(values, sessions, strict=True)
                                       if session[f"{funding}_rounds"] == 0), "Complete FX or empty monetary observations differ")
                observed = sum(map(Fraction, values))
                expected = Fraction(legacy_row[f"baseline__{funding}_{name}"]) * rate
                difference = observed - expected
                if not opportunities:
                    valid = difference == 0
                elif name == "total_wagered":
                    valid = 0 <= difference < Fraction(opportunities, 100)
                elif name == "total_winnings":
                    valid = -Fraction(opportunities, 100) < difference <= 0
                else:
                    valid = abs(difference) <= Fraction(opportunities, 200)
                require(valid, f"Legacy per-account {funding} {name} exceeds independent rounding bounds")
                maximum_errors[name] = max(maximum_errors[name], abs(difference))
                nonzero_group_differences[name] += difference != 0
    group_count = len(groups) * len(_AGGREGATE_FUNDINGS)
    return {"accounts": len(groups), "account_funding_groups": group_count,
            "matching_source_fingerprints": len(inputs),
            "exact_round_or_outcome_group_totals": group_count * len(count_names),
            "money_group_totals_within_rounding_bounds": group_count * len(suffixes),
            "round_totals": dict(round_totals),
            "max_absolute_rounding_difference_eur": {name: float(value) for name, value in maximum_errors.items()},
            "nonzero_group_rounding_differences": dict(nonzero_group_differences)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New aggregate-only evidence destination")
    args = parser.parse_args()
    require(not args.out.resolve().is_relative_to(ROOT / "data/raw"), "Audit evidence must be outside raw data")
    started = monotonic()
    tables, common, selected, accounts, evidence = verify_structure(FAMILY, FAMILY_SHA)
    final = (FAMILY / ".current").resolve(strict=True)
    initial = (RESTRICTED / "f0-pilot-v1/.current").resolve(strict=True)
    initial_manifest = read_json(initial / "provenance.json", INITIAL_SHA)
    manifest = read_json(final / "provenance.json", FAMILY_SHA)
    require(initial_manifest["artifacts_sha256"] == manifest["artifacts_sha256"], "Correction changed numerical payload")
    for filename, fingerprint in initial_manifest["artifacts_sha256"].items():
        checked_bytes(initial / filename, fingerprint)
    snapshot = tomllib.loads(checked_bytes(FX_PATH, FX_SHA).decode())
    require(snapshot["direction"] == "eur_per_native_unit", "Frozen FX direction")
    rates = {currency: Fraction(value) for currency, value in snapshot["rates"].items()}
    sample = replay_sample(tables, common, selected, accounts, rates)
    synthetic = verify_synthetic(rates)
    with TemporaryDirectory(prefix="f0-independent-", dir="/tmp") as temporary:
        publication = verify_publication(Path(temporary), FAMILY, tables)
    columns = {name: {field: values for field, values in tables[name].to_pydict().items()
                      if field not in {"player_id", "session_id", "transition_id"}}
               for name in ("states", "transitions")}
    report = read_json(final / "analysis.json", manifest["artifacts_sha256"]["analysis.json"])
    analysis = _aggregate_analysis(columns["states"], columns["transitions"], tables["state_coverage"].to_pydict(),
                                   tables["transition_coverage"].to_pydict(),
                                   [row for row in common["session_links"] if row["structurally_eligible"]], report)
    legacy = _aggregate_legacy_funding(ROOT, set(selected), tables["states"].to_pylist(), accounts, snapshot["rates"], manifest)
    document = {"status": "independently_verified", "artifact_binding": evidence,
                "initial_candidate_manifest_sha256": INITIAL_SHA, "unchanged_payloads_after_correction": 7,
                "correction": {"finding": "Mutable cached common tables could supply false alignment under the genuine manifest SHA.",
                               "resolution": "Writer and reader verify exact pinned artifact bytes for all common alignment columns and reject divergent cached projections.",
                               "targeted_replay": publication},
                "training_source_replay": sample, "synthetic": synthetic, "analytical_report": analysis,
                "full_training_legacy_reconciliation": legacy,
                "audit_source_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
                "wall_seconds": monotonic() - started, "material_findings_remaining": [],
                "limitations": ["Raw replay is a deterministic six-account sample of the accepted Training pilot.",
                                "Full-pilot monetary reconciliation uses preserved native history totals and exact rounding bounds.",
                                "Published analytics and retrospective sessions do not establish prospective event availability."]}
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print("Independent bounded F0 audit passed.")


if __name__ == "__main__":
    main()
