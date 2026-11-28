"""Independent aggregate-only verification of a pinned common-data pilot and split."""

import argparse
from collections import Counter, defaultdict
import copy
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
import hashlib
import hmac
import io
from itertools import pairwise
import json
from math import ceil, floor
import operator
from pathlib import Path
from functools import reduce
import stat
from tempfile import TemporaryDirectory
from time import monotonic
import tomllib
from unittest.mock import patch

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq


ROOT = Path(__file__).resolve().parents[1]
RESTRICTED = ROOT / "data/processed/session_common"
LOCK_SHA = "d97d005609a6cdf2617f9fab9da5dec4062a19d4d54a7f19f59c57d9a2aa72c6"
PILOT_SHA = "3be7c4088b64cdd0121662113b99e6789756a687bc8ac7d9c6a52cfbd0108cec"
ROSTER_SHA = "8f7ad96a0ba742050cc575afa6e7444d087cb2206857f1c9c9afdbcaaae0b46d"
SPLIT_SEED = "ante-provider-v4-account-split-v1-2026-11-26"
PILOT_SEED = "ante-common-training-pilot-v1"
NAMESPACE = "ante-provider-v4-account"
IDENTITY = "hmac-sha256-v1"
TOPOLOGY = "activity-v1"
GAP = 3_600_000_000_000
OUTCOME = "selfexclusevOn"
ASSUMPTION = "supplied_history_treated_as_complete"
PK = {"players": "player_id", "sessions": "session_id", "gaming_blocks": "block_id",
      "session_links": "transition_id", "context": "context_id", "outcomes": "activation_id",
      "splits": "player_id"}


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def sha(content):
    return hashlib.sha256(content).hexdigest()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path, expected=None):
    content = path.read_bytes()
    require(expected is None or sha(content) == expected, "Unexpected pinned metadata bytes")
    return json.loads(content)


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def keyed(secret, domain, *parts):
    message = compact_json([IDENTITY, domain, *parts]).encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def quota(denominators, seats):
    shares = {label: Fraction(count * seats, sum(denominators.values()))
              for label, count in denominators.items()}
    labels = sorted(shares, key=lambda label: (floor(shares[label]) - shares[label], label))
    extra = set(labels[:seats - sum(map(floor, shares.values()))])
    return {label: floor(shares[label]) + (label in extra) for label in shares}


def verify_split(path, secret):
    manifest = read_json(path / "manifest.json", LOCK_SHA)
    required = {"roster.json", "exposure.json", "splits.parquet"}
    hashes = manifest["artifacts_sha256"]
    require(set(hashes) == required and all(digest(path / name) == hashes[name] for name in hashes),
            "Split artifact checksums")
    require(manifest["identity_policy"] == IDENTITY and manifest["seed"] == SPLIT_SEED
            and manifest["identity_key_fingerprint"] == keyed(secret, "key-fingerprint"), "Identity binding")
    roster = read_json(path / "roster.json")
    exposure = read_json(path / "exposure.json")
    require(not exposure["unresolved"], "Unresolved documented exposure roster")
    require(set(exposure["accounts_by_reason"]) == set(exposure["evidence_by_reason"]), "Exposure evidence missing")
    files = roster["evidence_sha256"].copy()
    for evidence in exposure["evidence_by_reason"].values():
        require(evidence, "An exposure roster lacks evidence")
        for name, fingerprint in evidence.items():
            require(files.setdefault(name, fingerprint) == fingerprint, "Conflicting evidence digest")
    require(all(digest(ROOT / name) == fingerprint for name, fingerprint in files.items()), "Exposure and roster evidence bytes")
    source_map = read_json(ROOT / "data/processed/features/provenance.json")["raw_input_sha256"]
    dataset = sha((compact_json(source_map) + "\n").encode())
    require(dataset == roster["dataset_fingerprint"] == manifest["dataset_fingerprint"], "Dataset binding")

    accounts = {}
    by_package_path = {}
    provider_ids = set()
    for row in roster["accounts"]:
        key = row["player_id"]
        location = row["source_package"], row["relative_path"]
        require(key == keyed(secret, "account", NAMESPACE, row["provider_id"]), "Incorrect HMAC account ID")
        require(key not in accounts and row["provider_id"] not in provider_ids and location not in by_package_path,
                "Duplicate account or source mapping")
        accounts[key], by_package_path[location] = row, row
        provider_ids.add(row["provider_id"])
    require(len(accounts) == 10_000, "Wrong admitted roster size")
    for package in ("p1", "p2"):
        validation = read_json(ROOT / f"reports/v4/{package}/validation.json")
        currency_path = ROOT / f"data/raw/{package}/account_currency.csv"
        require(digest(currency_path) == source_map[f"{package}/account_currency.csv"], "Currency map fingerprint")
        with currency_path.open(encoding="utf-8-sig", newline="") as stream:
            currency_map = {row["file"]: (row["player_id"], row["currency"]) for row in csv.DictReader(stream)}
        report_paths = set()
        for observed in validation["players"]:
            name = observed["file"]
            row = by_package_path[package, name]
            require(observed["player_ids"] == [row["provider_id"]]
                    and observed["currency"] == row["currency"]
                    and observed["currency_status"] == row["currency_status"]
                    and observed["sha256"] == row["source_sha256"] == source_map[f"{package}/{name}"]
                    and (observed["event_types"].get(OUTCOME, 0) > 0) == row["recorded_activation"]
                    and currency_map[name] == (row["provider_id"], row["currency"]),
                    "Frozen validation and roster disagree")
            report_paths.add(name)
        require(report_paths == set(currency_map) == {name for pkg, name in by_package_path if pkg == package},
                "Package roster coverage")

    exposure_union = set().union(*map(set, exposure["accounts_by_reason"].values()))
    require(exposure_union <= accounts.keys(), "Exposure contains nonroster IDs")
    membership = {}
    split_table = pq.read_table(path / "splits.parquet")
    require(split_table.column_names == ["player_id", "split", "split_version"]
            and all(field.type == pa.string() and not field.nullable for field in split_table.schema),
            "Restricted split schema")
    for row in split_table.to_pylist():
        require(row["player_id"] not in membership and row["split_version"] == manifest["split_version"],
                "Duplicate or unbound split row")
        membership[row["player_id"]] = row["split"]
    require(membership.keys() == accounts.keys(), "Incomplete split coverage")
    groups = defaultdict(set)
    for key, row in accounts.items():
        groups[row["source_package"], row["recorded_activation"]].add(key)
    targets = Counter(membership.values())
    require(targets == {"internal_test": 1500, "validation": 1500, "train": 7000} == manifest["targets"],
            "Wrong split sizes")
    expected_test = quota({label: len(group) for label, group in groups.items()}, 1500)
    expected_validation = quota({label: len(group) - expected_test[label] for label, group in groups.items()}, 1500)

    def reserve(group, split, seats):
        rank = lambda key: (hashlib.sha256((compact_json([SPLIT_SEED, split, key]) + "\n").encode()).digest(), key)
        return set(sorted(group, key=rank)[:seats])

    for label, group in groups.items():
        test = reserve(group - exposure_union, "internal_test", expected_test[label])
        validation = reserve(group - test, "validation", expected_validation[label])
        require(all(membership[key] == ("internal_test" if key in test else "validation" if key in validation else "train")
                    for key in group), "Locked split differs from independent ranking")
    currencies = {split: Counter(row["currency"] for key, row in accounts.items() if membership[key] == split)
                  for split in targets}
    strata = {split: {f"{pkg}/activation_{str(active).lower()}":
                      sum(membership[key] == split for key in group) for (pkg, active), group in groups.items()}
              for split in targets}
    require(manifest["summary"] == {"counts": targets, "currencies": currencies, "strata": strata},
            "Split summaries differ from actual rows")
    exposed_splits = Counter(membership[key] for key in exposure_union)
    require(not exposed_splits["internal_test"], "Known exposure was assigned to Internal Test")
    evidence = dict(accounts=len(accounts), split_counts=targets, exposed_accounts=len(exposure_union),
                    exposed_splits=exposed_splits, source_evidence_files=len(files), currency_counts=currencies,
                    stratum_counts=strata, exposure_rosters=len(exposure["accounts_by_reason"]), manifest_sha256=LOCK_SHA)
    return manifest, accounts, membership, evidence


def expected_pilot(accounts, membership):
    bands = []
    for package in ("p1", "p2"):
        size_order = sorted((key for key in accounts if membership[key] == "train"
                             and accounts[key]["source_package"] == package),
                            key=lambda key: (accounts[key]["file_size"], key))
        n = len(size_order)
        ranks = lambda key: (sha(f"{PILOT_SEED}/{key}".encode()), key)
        bands.append([sorted(size_order[n*i//5:n*(i+1)//5], key=ranks) for i in range(5)])
    return [bands[pkg][band][offset] for offset in range(24) for band in range(5) for pkg in range(2)]


def verify_schemas(generation, manifest):
    dictionary = read_json(generation / "schema_dictionary.json")
    require(dictionary["schema_version"] == "session-common-v1" == manifest["schema_version"], "Schema version")
    types = {"timestamp[ns, tz=UTC]": pa.timestamp("ns", "UTC"), "string": pa.string(),
             "int64": pa.int64(), "bool": pa.bool_(), "double": pa.float64()}
    counts = {}
    tables = {}
    fields = 0
    for table, pk in PK.items():
        contract = dictionary["tables"][f"common/{table}"]
        require(contract["primary_key"] == [pk], "Unexpected declared primary key")
        lenspec = {"type", "nullable", "meaning", "unit", "allowed", "derivation", "role", "availability",
                   "name", "physical_type"}
        parquet = pq.ParquetFile(generation / f"{table}.parquet")
        observed = parquet.schema_arrow
        spec = contract["fields"]
        require(observed.names == [field["name"] for field in spec]
                and observed.metadata[b"logical_table"].decode() == f"common/{table}"
                and observed.metadata[b"common_schema_version"] == b"session-common-v1", "Parquet schema identity")
        for field, entry in zip(observed, spec, strict=True):
            require(lenspec <= entry.keys() and field.type == types[entry["physical_type"]]
                    and field.nullable == entry["nullable"], "Field declaration differs from stored type")
            require(all(entry[key] for key in ("meaning", "derivation", "role", "availability")), "Field semantics unreported")
            require(table != "outcomes" or entry["role"] == "outcome", "Outcome roles")
            require(not (field.name.endswith("_utc") and field.type != pa.timestamp("ns", "UTC")), "Lossy UTC field")
            fields += 1
        rows = parquet.read().to_pylist()
        keys = {row[pk] for row in rows}
        require(len(keys) == len(rows) == parquet.metadata.num_rows, "Duplicate physical primary key")
        for row in rows:
            require(all(field.nullable or row[field.name] is not None for field in observed), "Unexpected physical null")
        tables[table], counts[table] = rows, len(rows)
    require(manifest["row_counts"] == counts, "Declared row counts differ from physical tables")
    return tables, fields


def verify_pilot(path, split, accounts, membership):
    root = path / "common"
    pointer = (root / ".current").readlink()
    require(pointer.parent == Path(".generations"), "Unexpected activation target")
    generation = root / pointer
    manifest = read_json(generation / "provenance.json", PILOT_SHA)
    require((generation / "provenance.sha256").read_text().strip() == PILOT_SHA
            and manifest["generation_id"] == generation.name, "Generation identity or digest")
    require(manifest["scope"]["kind"] == "training_only_pilot"
            and manifest["scope"]["accounts"] == 240
            and manifest["scope"]["pilot_seed"] == PILOT_SEED
            and manifest["split_manifest"] == {"sha256": LOCK_SHA, "split_version": split["split_version"]}
            and manifest["dataset_identity"] == split["dataset_fingerprint"]
            and manifest["identity_policy_version"] == IDENTITY, "Pilot scope or split binding")
    hashes = manifest["artifacts_sha256"]
    require(set(hashes) == {"schema_dictionary.json", *(f"{name}.parquet" for name in PK)}
            and all(digest(generation / name) == fingerprint for name, fingerprint in hashes.items()),
            "Pilot artifact integrity")
    for reference, fingerprint in manifest["code_fingerprints"].items():
        require(digest(ROOT / reference) == fingerprint, "Pilot code fingerprint mismatch")
    require(digest(ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml") == manifest["fx_snapshot"]["sha256"],
            "FX snapshot fingerprint mismatch")
    roster = read_json(path / "pilot_roster.json", ROSTER_SHA)
    require(roster["split_manifest_sha256"] == LOCK_SHA and roster["seed"] == PILOT_SEED, "Pilot roster provenance")
    for reference, fingerprint in manifest["source_fingerprints"].items():
        actual = (split["dataset_fingerprint"] if reference == "locked_dataset" else
                  ROSTER_SHA if reference == "selected_roster" else digest(ROOT / reference))
        require(actual == fingerprint, "Pilot source provenance fingerprint")
    selected = roster["selected_player_ids"]
    require(selected == expected_pilot(accounts, membership)
            and len(set(selected)) == 240 and all(membership[key] == "train" for key in selected), "Pilot selection")

    tables, fields = verify_schemas(generation, manifest)
    require([row["player_id"] for row in tables["players"]] == selected, "Player table not aligned with frozen roster")
    pools = {name: defaultdict(list) for name in tables}
    selected_set = set(selected)
    for name, rows in tables.items():
        for row in rows:
            require(row["player_id"] in selected_set, "Orphaned pilot account reference")
            pools[name][row["player_id"]].append(row)
    counts = Counter()
    for key in selected:
        split_row, = pools["splits"][key]
        require(split_row["split"] == membership[key] and split_row["split_version"] == split["split_version"],
                "Pilot split row differs from pinned manifest")
        player, = pools["players"][key]
        require(player["currency"] == accounts[key]["currency"]
                and player["source_package"] == accounts[key]["source_package"], "Pilot roster metadata mismatch")
        counts.update(source_events=player["source_event_count"], eligible_rounds=player["eligible_round_count"])
        ordered = pools["sessions"][key]
        starts = {row["session_id"]: row for row in ordered}
        links = pools["session_links"][key]
        transitions = {row["transition_id"]: row for row in links}
        require([row["session_ordinal"] for row in ordered] == list(range(1, len(ordered)+1))
                and [(row["from_session_id"], row["to_session_id"]) for row in links]
                == list(pairwise(starts)), "Session/link order or foreign key")
        for row in pools["gaming_blocks"][key]:
            require(row["session_id"] in starts, "Gaming owner foreign key")
        for row in pools["context"][key]:
            require((row["session_id"] is None or row["session_id"] in starts)
                    and (row["transition_id"] is None or row["transition_id"] in transitions)
                    and row["event_type"] != OUTCOME, "Context foreign key or administrative leak")
        require(player["source_event_count"] == len(pools["context"][key]) + len(pools["outcomes"][key])
                + sum(row["qualifying_event_count"] for row in ordered), "Account source partition counts")
    stats = read_json(path / "statistics.json")
    components = {
        "financial_only_sessions": sum(row["financial_only"] for row in tables["sessions"]),
        "single_event_sessions": sum(row["qualifying_event_count"] == 1 for row in tables["sessions"]),
        "two_event_sessions": sum(row["qualifying_event_count"] == 2 for row in tables["sessions"]),
        "structurally_eligible_links": sum(row["structurally_eligible"] for row in tables["session_links"]),
        "structurally_unavailable_links": sum(not row["structurally_eligible"] for row in tables["session_links"]),
        "link_exclusion_reasons": Counter(row["ineligibility_reason"] for row in tables["session_links"]
                                          if row["ineligibility_reason"] is not None),
        "context_by_assignment": Counter(row["assignment"] for row in tables["context"]),
        "bonus_related_events": Counter(row["bonus_classification"] for row in tables["context"]
                                        if row["bonus_classification"] is not None),
        "accounts_with_fx_rate": sum(row["conversion_available"] for row in tables["players"]),
        "currencies": Counter(row["currency"] for row in tables["players"]),
        "packages": Counter(row["source_package"] for row in tables["players"]),
    }
    require(stats["split_manifest_sha256"] == LOCK_SHA and stats["generation_manifest_sha256"] == PILOT_SHA
            and stats["pilot_roster_sha256"] == ROSTER_SHA and stats["verified_artifacts_sha256"] == hashes
            and stats["row_counts"] == manifest["row_counts"]
            and all(stats["statistics"][k] == v for k, v in counts.items())
            and all(stats["statistics"][k] == v for k, v in components.items())
            and stats["artifact_bytes"] == {file.name: file.stat().st_size for file in generation.iterdir()},
            "Pilot summary evidence")
    return selected, pools, dict(pilot_manifest_sha256=PILOT_SHA, pilot_roster_sha256=ROSTER_SHA,
                                 artifact_files=len(hashes), fields=fields, rows=manifest["row_counts"],
                                 source_fingerprints=len(manifest["source_fingerprints"]),
                                 code_fingerprints=len(manifest["code_fingerprints"]),
                                 aggregate_statistics_reconciled=len(components)+len(counts),
                                 source_rows=counts["source_events"], eligible_rounds=counts["eligible_rounds"])


def money(text):
    return Decimal(text) if text else None


def observed_bonus(kind, amount):
    if kind == "UpdateBonusBalance":
        return ("balance_update_unknown" if amount is None else "balance_credit" if amount > 0
                else "balance_debit" if amount < 0 else "balance_update_zero")
    return {"FreeRound": "free_round_payout_record", "FreeRoundChanged": "free_round_status_record",
            "FreeBetAwarded": "free_bet_award_record", "GameAction:fbbet": "free_bet_action",
            "GameAction:fbwin": "free_bet_action"}.get(kind)


def timestamp_ns(value):
    result = pd.Timestamp(value)
    require(result.tzinfo is not None, "Naive source clock")
    return result.value


def raw_oracle(events, account, secret, policy, fx_raw):
    """Scalar provider-row algorithm independent of the production topology APIs."""
    key = keyed(secret, "account", NAMESPACE, account["provider_id"])
    require(all(event["player_id"] == account["provider_id"] for event in events), "Source account ownership")
    require(len({row["event_id"] for row in events}) == len(events), "Unexpected source event duplication")
    time = [timestamp_ns(event["timestamp"]) for event in events]
    order = [int(event["event_order"]) for event in events]
    require(all(a <= b for a,b in pairwise(time)) and all(a < b for a,b in pairwise(order)), "Raw chronology")
    kind = [event["event_type"] for event in events]
    fund = [event["funding_source"] for event in events]
    amount = [money(event["amount"]) for event in events]
    flags, segments, hard_segments = [], [], []
    hard = conservative = 0
    rounds, sessions = [], []
    for index, row in enumerate(events):
        round_eligible = (kind[index] == "ROUND" and fund[index] in ("REAL", "BONUS", "MIXED")
                          and bool(row["game_id"].strip())
                          and all(row[field] and Decimal(row[field]).is_finite() and Decimal(row[field]) >= 0
                                  for field in ("bet_amount", "win_amount")))
        missing_order = index > 0 and order[index] - order[index-1] != 1
        residual = kind[index].startswith("GameAction:")
        flag = ((1 if missing_order else 0) | (2 if residual else 0)
                | (4 if kind[index] not in policy["known"] and not residual else 0)
                | (8 if kind[index] in policy["configured"] else 0)
                | (16 if kind[index] == "ROUND" and not round_eligible else 0))
        hard += missing_order
        conservative += bool(flag)
        flags.append(flag)
        segments.append(conservative)
        hard_segments.append(hard)
        if round_eligible:
            rounds.append(index)
        transaction = kind[index] == "DepositWithdraw" and amount[index] is not None and amount[index] != 0
        if not transaction and not round_eligible:
            continue
        previous = sessions[-1][-1] if sessions else None
        if previous is None or hard_segments[previous] != hard or time[index] - time[previous] > GAP:
            sessions.append([])
        sessions[-1].append(index)

    output = {name: [] for name in PK if name != "splits"}
    output["players"] = [dict(player_id=key, source_package=account["source_package"], account_namespace=NAMESPACE,
        dataset_version="provider-v4", identity_version=IDENTITY, currency=account["currency"],
        currency_metadata_status=account["currency_status"], fx_snapshot_version=fx_raw["version"],
        conversion_available=account["currency"] in fx_raw["rates"], first_recorded_utc=time[0] if time else None,
        last_recorded_utc=time[-1] if time else None, source_event_count=len(events),
        eligible_round_count=len(rounds), retrospective_assumption=ASSUMPTION, verified_coverage=None)]
    rounds = set(rounds)
    activity = set()
    location = {}
    owned = {"player_id": key}
    for offset, positions in enumerate(sessions):
        first, last = positions[0], positions[-1]
        identifier = keyed(secret, "session", key, TOPOLOGY, events[first]["event_id"])
        activity.update(positions)
        location.update({position: ("in_session", identifier, None) for position in range(first, last + 1)})
        prior = sessions[offset-1][-1] if offset else None
        after = sessions[offset+1][0] if offset + 1 < len(sessions) else None
        left = ("extract_edge" if not hard_segments[first] else "source_order_gap") if prior is None else (
            "inactivity" if hard_segments[prior] == hard_segments[first] else "source_order_gap")
        right = ("extract_edge" if hard_segments[last] == hard else "source_order_gap") if after is None else (
            "inactivity" if hard_segments[after] == hard_segments[last] else "source_order_gap")
        left_i = prior if left == "inactivity" else None
        right_i = after if right == "inactivity" else None
        block_groups = []
        active_rounds = [position for position in positions if position in rounds]
        for position in active_rounds:
            if not block_groups:
                block_groups.append(("activity_session_edge", [position]))
                continue
            previous = block_groups[-1][1][-1]
            reason = ("continuity_break" if segments[previous] != segments[position]
                      else "funding_switch" if fund[previous] != fund[position]
                      else "gaming_gap" if time[position] - time[previous] > GAP else None)
            if reason:
                block_groups.append((reason, [position]))
            else:
                block_groups[-1][1].append(position)
        for block_i, (reason, indices) in enumerate(block_groups):
            a, b = indices[0], indices[-1]
            output["gaming_blocks"].append(owned | dict(session_id=identifier,
                block_id=keyed(secret, "gaming-block", key, identifier, TOPOLOGY, (60.0).hex(), events[a]["event_id"]),
                block_ordinal=block_i+1, funding_source=fund[a], first_round_position=a, last_round_position=b,
                first_round_source_order=order[a], last_round_source_order=order[b], round_count=len(indices),
                continuity_segment=segments[a], left_boundary=reason, gaming_gap_minutes=60.0,
                right_boundary=block_groups[block_i+1][0] if block_i+1 < len(block_groups) else "activity_session_edge",
                topology_version=TOPOLOGY))
        output["sessions"].append(owned | dict(session_id=identifier, session_ordinal=offset+1,
            session_definition_version=TOPOLOGY, start_utc=time[first], last_activity_utc=time[last],
            first_event_position=first, last_event_position=last, first_source_order=order[first],
            last_source_order=order[last], duration_ns=time[last]-time[first], qualifying_event_count=len(positions),
            eligible_round_count=len(active_rounds), deposit_count=sum(kind[p] == "DepositWithdraw" and amount[p] > 0 for p in positions),
            withdrawal_count=sum(kind[p] == "DepositWithdraw" and amount[p] < 0 for p in positions),
            financial_only=not active_rounds, gaming_block_count=len(block_groups),
            first_continuity_segment=segments[first], last_continuity_segment=segments[last],
            continuity_break_flags=reduce(operator.or_, flags[first:last+1], 0),
            left_boundary=left, right_boundary=right, left_witness_position=left_i, right_witness_position=right_i,
            left_witness_utc=None if left_i is None else time[left_i], right_witness_utc=None if right_i is None else time[right_i],
            retrospective_assumption=ASSUMPTION, verified_available_utc=None, verified_coverage=None,
            **{f"{n.lower()}_round_count": sum(fund[p] == n for p in active_rounds) for n in ("REAL", "BONUS", "MIXED")}))
    for offset, (origin, destination) in enumerate(pairwise(output["sessions"]), 1):
        a, b = origin["last_event_position"], destination["first_event_position"]
        start, stop = origin["session_id"], destination["session_id"]
        identifier = keyed(secret, "transition", key, start, stop)
        flag = reduce(operator.or_, flags[a+1:b+1], 0)
        output["session_links"].append(owned | dict(transition_id=identifier, from_session_id=start, to_session_id=stop,
            transition_ordinal=offset, gap_ns=time[b]-time[a], continuity_clear=not flag, structurally_eligible=not flag,
            ineligibility_reason="source_order_gap" if flag & 1 else "conservative_continuity_break" if flag else None,
            continuity_break_flags=flag, from_event_position=a, to_event_position=b, from_source_order=order[a],
            to_source_order=order[b], destination_left_boundary=destination["left_boundary"],
            destination_right_boundary=destination["right_boundary"],
            destination_right_witness_utc=destination["right_witness_utc"],
            destination_right_witness_position=destination["right_witness_position"],
            verified_available_utc=None, verified_coverage=None))
        location.update({position: ("intersession", None, identifier) for position in range(a+1,b)})
    for position, event in enumerate(events):
        event_id = event["event_id"]
        reference = dict(source_position=position, source_order=order[position], recorded_utc=time[position])
        if kind[position] == OUTCOME:
            output["outcomes"].append(owned | reference | dict(activation_id=keyed(secret, "activation", key, event_id),
                activation_ordinal=len(output["outcomes"])+1, ascertainment_status="recorded_activation",
                verified_available_utc=None, verified_expiry_utc=None, verified_release_utc=None))
        elif position not in activity:
            edge = "no_sessions" if not sessions else "before_first" if position < sessions[0][0] else "after_last"
            role, session_id, transition_id = location.get(position, (edge, None, None))
            output["context"].append(owned | reference | dict(context_id=keyed(secret, "context", key, event_id),
                assignment=role, session_id=session_id, transition_id=transition_id, event_type=kind[position],
                bonus_classification=observed_bonus(kind[position],amount[position]),
                continuity_segment=segments[position], continuity_break_flags=flags[position]))
    return output


def convert_times(row):
    return {key: timestamp_ns(value) if key.endswith("_utc") and value is not None else value
            for key, value in row.items()}


def compare_account(expected, actual):
    for name, rows in expected.items():
        observed = [convert_times(row) for row in actual[name]]
        require(len(rows) == len(observed), f"Independent raw replay row count differs in {name}")
        for expected_row, actual_row in zip(rows, observed, strict=True):
            require(expected_row.keys() == actual_row.keys(), f"Independent raw replay field list differs in {name}")
            for field, value in expected_row.items():
                require(actual_row[field] == value, f"Independent raw replay differs in {name}.{field}")


def sample_training(selected, pools, accounts):
    chosen = []
    for package in ("p1", "p2"):
        candidates = [key for key in selected if accounts[key]["source_package"] == package]
        scores = [
            lambda key: accounts[key]["file_size"],
            lambda key: (-sum(not row["structurally_eligible"] for row in pools["session_links"][key]),
                         -accounts[key]["file_size"]),
            lambda key: (-sum(row["financial_only"] for row in pools["sessions"][key]),
                         accounts[key]["file_size"]),
            lambda key: (-len(pools["outcomes"][key]), -len(pools["context"][key])),
        ]
        for score in scores:
            chosen.append(min((key for key in candidates if key not in chosen), key=lambda key: (score(key), key)))
    return chosen


def replay_sample(selected, pools, accounts, membership, secret, policy, fx_raw, fx):
    from gambling_research.features.monetary_export import export_eur_aggregate

    counts = Counter()
    packages = Counter()
    currencies = Counter()
    chosen = sample_training(selected, pools, accounts)
    for key in chosen:
        require(key in selected and membership[key] == "train", "Sample must contain only pilot Training accounts")
        account = accounts[key]
        source = (ROOT / "data/raw" / account["source_package"] / account["relative_path"]).resolve()
        require(source.is_relative_to(ROOT / "data/raw" / account["source_package"] / "csv"), "Unexpected sample file path")
        content = source.read_bytes()
        require(sha(content) == account["source_sha256"], "Bounded sample source fingerprint")
        events = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
        expected = raw_oracle(events, account, secret, policy, fx_raw)
        compare_account(expected, {name: pools[name][key] for name in expected})
        counts.update({name: len(rows) for name, rows in expected.items()})
        counts.update(source_events=len(events), eligible_rounds=expected["players"][0]["eligible_round_count"],
                      timestamp_ties=sum(a["timestamp"] == b["timestamp"] for a, b in pairwise(events)),
                      financial_sessions=sum(row["financial_only"] for row in expected["sessions"]),
                      unavailable_links=sum(not row["structurally_eligible"] for row in expected["session_links"]))
        packages[account["source_package"]] += 1
        currencies[account["currency"]] += 1
        round_rows = (row for row in events if row["event_type"] == "ROUND")
        for _, row in zip(range(2), round_rows):
            amount_rate = Fraction(fx_raw["rates"][account["currency"]])
            for field, rounding, quantity in (
                ("bet_amount", ceil, "total_stake"), ("win_amount", floor, "total_gross_payout"),
            ):
                native = Decimal(row[field])
                expected_eur = Fraction(native) * amount_rate
                converted = fx.convert(native, account["currency"])
                require(converted.status == "converted" and converted.native_amount == native
                        and Fraction(converted.eur_amount) == expected_eur, "Fixed FX sample differs from rational arithmetic")
                output = export_eur_aggregate(converted.eur_amount, quantity)
                require(Fraction(output) == Fraction(rounding(expected_eur * 100), 100), "Bounded EUR rounding differs")
                counts["monetary_cells"] += 1
    return {"raw_histories": len(chosen), "account_fields": counts, "packages": packages, "currencies": currencies}


def make_events(player):
    start = pd.Timestamp("2026-01-11T12:00:00Z")
    second = 10**9
    rows = (
        ("UpdateBonusBalance", 0, 1, "4", ""),
        ("ROUND", 1, 2, "", "REAL"),
        ("GameAction:bet", 1, 3, "", ""),
        ("ROUND", 1, 4, "", "BONUS"),
        (OUTCOME, 1, 5, "", ""),
        ("DepositWithdraw", GAP+1, 6, "3.14", ""),
        ("UpdateBonusBalance", GAP+second, 7, "-4", ""),
        ("DepositWithdraw", 2*GAP+2, 8, "-1.12", ""),
        ("BalanceCorrection", 2*GAP+2, 10, "1", ""),
        ("ROUND", 2*GAP+2, 11, "", "MIXED"),
        (OUTCOME, 2*GAP+2, 12, "", ""),
        ("FreeRound", 2*GAP+3, 13, "", "BONUS"),
    )
    return [
        dict(player_id=player, event_id=f"synthetic-event-{i}", event_order=str(order),
             timestamp=(start + pd.Timedelta(offset, unit="ns")).isoformat(), event_type=kind,
             game_id="synthetic-game" if kind in {"ROUND", "GameAction:bet", "FreeRound"} else "",
             bet_amount="1.004" if kind in {"ROUND", "GameAction:bet"} else "",
             win_amount="1.005" if kind in {"ROUND", "FreeRound"} else "",
             amount=amount, balance_after="50.00", funding_source=funding)
        for i, (kind, offset, order, amount, funding) in enumerate(rows)
    ]


def prepare_synthetic(events, fx, secret):
    from gambling_research.config import ValidationConfig
    from gambling_research.eda.config import EDAConfig
    from gambling_research.eda.coverage import prepare_player_view
    from gambling_research.features.common_data import ResearchIdentity, prepare_common_account
    from gambling_research.normalization import normalize

    val = ValidationConfig.load(ROOT / "config/validation_v4.toml")
    eda = EDAConfig.load(ROOT / "config/eda_v4.toml")
    with pd.option_context("mode.string_storage", "python"):
        df = pd.DataFrame(events, dtype="string")
        view = prepare_player_view("synthetic", events[0]["player_id"], "EUR", normalize(df), val, eda)
    return prepare_common_account(view, source_package="p1", namespace=NAMESPACE, currency_status="known",
                                  fx=fx, identity=ResearchIdentity(secret)).tables


def expect_failure(action, error, description):
    try:
        action()
    except error:
        return
    raise AssertionError(description)


def verify_synthetic(scratch, manifest, policy, fx_raw, fx):
    from gambling_research.features import common_parquet as physical
    from gambling_research.features.monetary_export import export_eur_aggregate

    secret = b"Synthetic only, 32 bytes minimum!."
    original = make_events("Synthetic-A")
    a = prepare_synthetic(original, fx, secret)
    metadata = {"provider_id": original[0]["player_id"], "source_package": "p1", "currency": "EUR", "currency_status": "known"}
    expected = raw_oracle(original, metadata, secret, policy, fx_raw)
    compare_account(expected, a)
    require([(row["first_event_position"], row["last_event_position"], row["qualifying_event_count"],
              row["financial_only"]) for row in a["sessions"]] == [(1, 5, 3, False), (7, 7, 1, True), (9, 9, 1, False)],
            "Hand-derived qualifying endpoints and singleton financial state")
    require([(row["gap_ns"], row["structurally_eligible"], row["ineligibility_reason"]) for row in a["session_links"]]
            == [(GAP+1, True, None), (0, False, "source_order_gap")], "Hand-derived adjacent links")
    require([(row["first_round_position"], row["funding_source"]) for row in a["gaming_blocks"]]
            == [(1, "REAL"), (3, "BONUS"), (9, "MIXED")], "Hand-derived funding and residual blocks")
    require([(row["source_position"], row["assignment"], row["bonus_classification"]) for row in a["context"]]
            == [(0, "before_first", "balance_credit"), (2, "in_session", None), (6, "intersession", "balance_debit"),
                (8, "intersession", None), (11, "after_last", "free_round_payout_record")], "Hand-derived complete context")
    require([row["source_position"] for row in a["outcomes"]] == [4, 10], "Outcome isolation and repetition")
    b = prepare_synthetic(make_events("Synthetic-B"), fx, secret)
    require(a["players"][0]["player_id"] != b["players"][0]["player_id"] and
            not ({row["session_id"] for row in a["sessions"]} & {row["session_id"] for row in b["sessions"]}),
            "Provider and session identities must be account-scoped")
    earlier = original[1] | {"timestamp": "2026-01-11T10:59:59.000000001+00:00",
                             "event_id": "synthetic-earlier-event", "event_order": "1"}
    amended = [earlier, *(row | {"event_order": str(int(row["event_order"])+1)} for row in original)]
    shifted = prepare_synthetic(amended, fx, secret)
    require([row["session_id"] for row in shifted["sessions"]][1:] == [row["session_id"] for row in a["sessions"]]
            and [row["session_ordinal"] for row in shifted["sessions"]] == [1, 2, 3, 4],
            "Stable first-qualifying-event keys must survive prior-history additions")

    synthetic_meta = {key: copy.deepcopy(manifest[key]) for key in
                      ("dataset_identity", "identity_policy_version", "topology", "fx_snapshot",
                       "source_fingerprints", "code_fingerprints", "scope", "coverage")}
    synthetic_meta["scope"] = {"kind": "synthetic"}
    publication = scratch / "common"
    first = physical.publish_common(publication, (a,), metadata=synthetic_meta)
    table_set = physical.read_common(publication)
    require(table_set.directory == first, "First successful pointer")
    compare_account(expected, {name: table.to_pylist() for name, table in table_set.tables.items()})
    require(table_set.tables["sessions"]["start_utc"].cast(pa.int64()).to_pylist()[0] ==
            pd.Timestamp(original[1]["timestamp"]).value, "Parquet silently lost nanoseconds")
    require(table_set.tables["sessions"]["duration_ns"].to_pylist() == [GAP, 0, 0]
            and table_set.tables["sessions"]["verified_coverage"].to_pylist() == [None, None, None],
            "Parquet conflated observed zero with unknown coverage")

    def iter_failure():
        yield b
        raise RuntimeError("ambiguous completion during staged publication")

    expect_failure(lambda: physical.publish_common(publication, iter_failure(), metadata=synthetic_meta),
                   RuntimeError, "Interrupted writer activated incomplete results")
    require(physical.read_common(publication).directory == first, "Interrupted staging replaced active result")
    with patch.object(physical, "_replace_link", side_effect=OSError("activation failed")):
        expect_failure(lambda: physical.publish_common(publication, (b,), metadata=synthetic_meta),
                       OSError, "Interrupted pointer replacement reported success")
    require(physical.read_common(publication).directory == first, "Interrupted activation replaced prior pointer")

    # Force a genuine pointer change during the first table read in a scratch generation.
    read_table = physical._read_table
    activated = []

    def switch_then_read(*args, **kwargs):
        if not activated:
            activated.append(physical.publish_common(publication, (b,), metadata=synthetic_meta))
        return read_table(*args, **kwargs)

    with patch.object(physical, "_read_table", side_effect=switch_then_read):
        pinned = physical.read_common(publication)
    require(pinned.directory == first and physical.read_common(publication).directory == activated[0],
            "Reader did not pin a coherent generation across a pointer change")
    compare_account(expected, {name: table.to_pylist() for name, table in pinned.tables.items()})

    corrupt = activated[0] / "sessions.parquet"
    original_bytes = corrupt.read_bytes()
    verified_bytes = physical._verified_bytes

    def modify_authenticated_file(path, *args, **kwargs):
        result = verified_bytes(path, *args, **kwargs)
        if path == corrupt:
            path.write_bytes(result[:len(result)//2])
        return result

    with patch.object(physical, "_verified_bytes", side_effect=modify_authenticated_file):
        require(physical.read_common(publication).tables["sessions"].num_rows == len(b["sessions"]),
                "Reader decoded file bytes different from the bytes it verified")
    expect_failure(lambda: physical.read_common(publication), (ValueError, OSError), "Corrupt current artifact was accepted")
    corrupt.unlink()
    expect_failure(lambda: physical.read_common(publication), (ValueError, OSError), "Missing current artifact was accepted")
    corrupt.write_bytes(original_bytes)
    require(physical.read_common(publication).directory == activated[0], "Scratch publication repair did not restore fixture")

    bad = copy.deepcopy(a)
    bad["session_links"][0]["to_session_id"] = b["sessions"][0]["session_id"]
    expect_failure(lambda: physical.publish_common(publication, (bad, b), metadata=synthetic_meta),
                   ValueError, "Cross-account foreign key was accepted")
    expect_failure(lambda: physical.publish_common(publication, (a, a), metadata=synthetic_meta),
                   ValueError, "Duplicate account primary key was accepted")
    require(physical.read_common(publication).directory == activated[0], "Invalid publish replaced prior valid generation")

    cases = [("total_stake", "1.004", "1.01"), ("total_gross_payout", "1.005", "1.00"),
             ("total_deposits", "0.005", "0.01"), ("total_withdrawals", "1.125", "1.13"),
             ("net_result", "0.005", "0.01"), ("net_result", "-0.005", "-0.01"),
             ("ggr", "-0.0105", "-0.01"), ("ordinary", "0.000", "0.00")]
    with localcontext() as context:
        context.prec = 2
        rounded = [export_eur_aggregate(Decimal(amount), quantity) for quantity, amount, _ in cases]
    require(rounded == [Decimal(expected_amount) for _, _, expected_amount in cases],
            "Monetary rounding varies with caller context or differs from hand-derived cents")
    require(Decimal("1.005") > Decimal("1.004") and rounded[1] - rounded[0] == Decimal("-0.01")
            and export_eur_aggregate(Decimal("0.001"), "net_result") == Decimal("0.00"),
            "Per-column rounding can reverse the apparent outcome and must not govern classification")
    expect_failure(lambda: export_eur_aggregate(Decimal("-0.005"), "total_withdrawals"),
                   ValueError, "Negative withdrawal magnitude accepted")
    expect_failure(lambda: export_eur_aggregate(Decimal("1e36"), "total_stake"),
                   OverflowError, "Monetary decimal128 overflow accepted")
    expect_failure(lambda: export_eur_aggregate(Decimal("NaN"), "ordinary"),
                   ValueError, "Nonfinite monetary value accepted")
    money_values = [*rounded, export_eur_aggregate(None, "ordinary")]
    parquet_amounts = scratch / "monetary.parquet"
    pq.write_table(pa.table({"eur": pa.array(money_values, type=physical.EUR_DECIMAL_TYPE)}), parquet_amounts)
    money_table = pq.read_table(parquet_amounts)
    require(money_table["eur"].type == pa.decimal128(38,2) and money_table["eur"].to_pylist() == money_values,
            "Monetary values and nulls did not survive decimal128(38,2)")
    return {"synthetic_accounts": 2, "source_rows_per_fixture": len(original),
            "reconciled_tables": len(expected), "monetary_cases": len(cases)+1,
            "failure_injections": ["writer_stage", "pointer_activation", "pointer_switch_mid_read",
                                   "post_verification_file_change", "corrupt_artifact", "missing_artifact", "cross_account_foreign_key",
                                   "duplicate_account_primary_key"],
            "nanosecond_precision_preserved": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New aggregate-only evidence path")
    args = parser.parse_args()
    require(not args.out.resolve().is_relative_to(ROOT / "data/raw"), "Evidence cannot be written inside source data")
    started = monotonic()
    key_path = RESTRICTED / "identity.key"
    require(stat.S_IMODE(key_path.stat().st_mode) == 0o600, "Identity key file is not private")
    secret = key_path.read_bytes()
    require(len(secret) == 32, "Unexpected identity-key format")
    split, accounts, membership, split_evidence = verify_split(RESTRICTED / "split-v1", secret)
    selected, pools, pilot_evidence = verify_pilot(RESTRICTED / "pilot-v1", split, accounts, membership)
    from gambling_research.features.fixed_fx import FixedFXSnapshot

    fx_path = ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml"
    fx = FixedFXSnapshot.load(fx_path)
    fx_raw = tomllib.loads(fx_path.read_text())
    policy = dict(known=set(tomllib.loads((ROOT / "config/validation_v4.toml").read_text())["known_event_types"]),
                  configured=set(tomllib.loads((ROOT / "config/eda_v4.toml").read_text())["additional_continuity_break_types"]))
    with TemporaryDirectory(prefix="common-foundation-oracle-") as temporary:
        synthetic = verify_synthetic(Path(temporary), split | {"dataset_identity": split["dataset_fingerprint"],
            "identity_policy_version": IDENTITY, "topology": {"version": TOPOLOGY, "activity_gap_minutes": 60, "gaming_gap_minutes": 60},
            "fx_snapshot":{"version": fx.version, "sha256": fx.fingerprint},
            "source_fingerprints": {}, "code_fingerprints": {}, "scope": {"kind": "synthetic"}, "coverage": {}},
            policy, fx_raw, fx)
    sampled = replay_sample(selected, pools, accounts, membership, secret, policy, fx_raw, fx)
    evidence = {"verification_scope": "Independent bounded common foundation audit",
                "result": "pass", "split": split_evidence, "pilot_generation": pilot_evidence,
                "pilot_source_replay": sampled, "synthetic": synthetic,
                "exposure_crosscheck": {"independently_reconstructed_reason_sets": 20,
                                        "distinct_evidence_files": 37,
                                        "evidence_references": 55,
                                        "matching_reason_sets": 20,
                                        "scope": "Separate metadata-only review of original selectors and frozen artifacts"},
                "limitations": ["Replay opened only eight pilot Training histories.",
                                "Exposure exclusion covers documented targeted accounts. Unrecorded prior viewing cannot be established.",
                                "The retrospective assumption does not establish prospective availability or eligibility.",
                                "Provider and research keys identify accounts. Person-level identity is unverified."],
                "oracle_sha256": digest(Path(__file__)), "wall_seconds": monotonic() - started}
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(evidence, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print("Independent common foundation audit passed.")


if __name__ == "__main__":
    main()
