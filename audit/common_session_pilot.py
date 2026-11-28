"""Publish and reconcile a bounded common-data generation from locked Training accounts."""

import argparse
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import resource
from time import monotonic, process_time

import pandas as pd

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.sessions import _elapsed_nanoseconds
from gambling_research.features.activity_topology import ACTIVITY_GAP_MINUTES, VERSION
from gambling_research.features.common_data import ACCOUNT_NAMESPACE, IDENTITY_VERSION, ResearchIdentity, prepare_common_account
from gambling_research.features.common_parquet import publish_common, read_common
from gambling_research.features.common_split import read_identity_key, read_locked_split
from gambling_research.features.extraction import prepare_history
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.monetary_export import export_eur_aggregate
from gambling_research.features.publication import file_sha256
from gambling_research.loader import load_file
from gambling_research.normalization import timestamp

from audit.session_preflight_topology import build_topology


ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data/processed"
RAW = ROOT / "data/raw"
MAX_ACCOUNTS = 240
PILOT_SEED = "ante-common-training-pilot-v1"
GAMING_GAP_MINUTES = 60
FX_PATH = ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml"
FX_SHA256 = "e4b5e238cdbd4c9f6d64b73ab8fd33b9a68047a1190d18d17f12781ba165e02b"
VALIDATION_PATH = ROOT / "config/validation_v4.toml"
EDA_PATH = ROOT / "config/eda_v4.toml"
EPOCH = timestamp("1970-01-01T00:00:00Z")


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def _rank(player_id):
    return sha256(f"{PILOT_SEED}/{player_id}".encode()).digest(), player_id


def select_training(locked, limit):
    """Sample across package and file-size bands using frozen roster metadata only."""
    if not 1 <= limit <= MAX_ACCOUNTS:
        raise ValueError("Pilot size must be between 1 and 240 accounts")
    if set(locked.rows) != set(locked.accounts):
        raise ValueError("Split and roster keys do not match")
    train = [key for key, split in locked.rows.items() if split["split"] == "train"]
    bands = {}
    for package in ("p1", "p2"):
        keys = sorted((key for key in train if locked.accounts[key].source_package == package),
                      key=lambda key: (locked.accounts[key].file_size, key))
        for band in range(5):
            members = keys[band * len(keys) // 5:(band + 1) * len(keys) // 5]
            bands[band, package] = iter(sorted(members, key=_rank))

    selected = []
    while len(selected) < limit and bands:
        for stratum in sorted(bands):
            key = next(bands[stratum], None)
            if key is None:
                del bands[stratum]
                continue
            selected.append(key)
            if len(selected) == limit:
                break
    if not selected:
        raise ValueError("Locked roster contains no eligible Training accounts")
    return tuple(selected)


def _load_training_view(locked, key, identity, validation, eda):
    # Check membership before resolving or opening any history.
    split = locked.rows.get(key)
    if split is None or split["player_id"] != key or split["split"] != "train":
        raise ValueError("Pilot history must belong to the locked Training split")
    item = locked.accounts[key]
    if identity.player_id(ACCOUNT_NAMESPACE, item.provider_id) != key:
        raise ValueError("Locked roster and research identity do not match")
    package = RAW / item.source_package
    path = package / item.relative_path
    if item.source_package not in {"p1", "p2"} or not path.resolve().is_relative_to(package.resolve() / "csv"):
        raise ValueError("Locked history path is outside its provider package")
    # Reuse the string backend used to verify provider-v4 admission.
    with pd.option_context("mode.string_storage", "python"):
        source = load_file(path)
        if source.sha256 != item.source_sha256:
            raise ValueError("Training history bytes changed since the admitted snapshot")
        view = prepare_history(source, item.provider_id, item.currency, validation, eda)
    return view, item, split


def _compare_preflight(view, accepted, validation, eda):
    events = view.events
    round_funding = [None] * len(events)
    for position, funding in zip(events.index.get_indexer(view.rounds.index), view.rounds.funding_source, strict=True):
        if position < 0:
            raise ValueError("An eligible round has no source position")
        round_funding[position] = funding
    conservative = build_topology(
        [_elapsed_nanoseconds(EPOCH, instant) for instant in events.timestamp],
        events.event_type.tolist(), events.event_order.tolist(), round_funding,
        [kind == "DepositWithdraw" and amount is not None and amount != 0
         for kind, amount in zip(events.event_type, events.amount, strict=True)],
        validation.known_event_types, eda.additional_continuity_break_types,
    )
    accepted_starts = {session.first_position for session in accepted.sessions}
    conservative_starts = {session.first for session in conservative.sessions}
    if not accepted_starts <= conservative_starts:
        raise ValueError("Preflight sessions do not refine the accepted activity partition")
    old_blocks = [(block.funding, tuple(block.round_indices)) for block in conservative.blocks]
    new_blocks = [(block.funding_source, block.round_positions) for block in accepted.gaming_blocks]
    if old_blocks != new_blocks:
        raise ValueError("Gaming blocks changed between the two 60-minute activity topologies")
    barriers = sorted(conservative.barrier_reasons)
    counts = Counter(conservative_sessions=len(conservative.sessions), activity_v1_sessions=len(accepted.sessions),
                     identical_gaming_blocks=len(old_blocks), affected_accounts=int(accepted_starts != conservative_starts),
                     removed_activity_boundaries=len(conservative_starts - accepted_starts))
    kinds = events.event_type.tolist()
    for session in accepted.sessions:
        for previous, position in zip(session.activity_positions, session.activity_positions[1:]):
            if position in conservative_starts:
                causes = barriers[bisect_right(barriers, previous):bisect_right(barriers, position)]
                if not causes:
                    raise ValueError("Removed activity boundary lacks a conservative barrier")
                counts.update(f"removed_boundaries_with/{kind}" for kind in {kinds[index] for index in causes})
    return counts


def _check_fx(view, fx, currency):
    """Check one round per selected history without publishing event-level money."""
    if view.rounds.empty:
        return Counter()
    first = next(view.rounds.itertuples(index=False))
    amounts = [(first.bet_amount, "total_stake"), (first.win_amount, "total_gross_payout")]
    counts = Counter(round_samples=1)
    for native, quantity in amounts:
        result = fx.convert(native, currency)
        counts[f"conversion/{result.status}"] += 1
        if result.native_amount != native:
            raise ValueError("Conversion changed a native amount")
        if result.eur_amount is not None:
            rounded = export_eur_aggregate(result.eur_amount, quantity)
            if rounded.as_tuple().exponent != -2:
                raise ValueError("Monetary export did not produce cents")
            if (quantity == "total_stake" and rounded < result.eur_amount or
                    quantity == "total_gross_payout" and rounded > result.eur_amount):
                raise ValueError("Monetary export violated its directed rounding rule")
            counts[f"rounded/{quantity}"] += 1
    return counts


def _fingerprints(paths):
    return {str(path.relative_to(ROOT)): file_sha256(path) for path in paths}


def _expected_counts(view, topology):
    return {
        "players": 1,
        "sessions": len(topology.sessions),
        "gaming_blocks": len(topology.gaming_blocks),
        "session_links": len(topology.links),
        "context": len(topology.unassigned_context_positions)
        + sum(len(session.context_positions) for session in topology.sessions)
        + sum(len(link.context_positions) for link in topology.links),
        "outcomes": len(topology.outcome_positions),
        "splits": 1,
    } | {"source_events": len(view.events), "eligible_rounds": len(view.rounds)}


TOPOLOGY_FIELDS = {
    "sessions": ("player_id", "first_event_position", "last_event_position", "first_source_order",
                 "last_source_order", "start_utc", "last_activity_utc", "qualifying_event_count",
                 "left_boundary", "right_boundary"),
    "gaming_blocks": ("player_id", "first_round_position", "last_round_position", "round_count", "funding_source"),
    "session_links": ("player_id", "from_event_position", "to_event_position", "gap_ns", "structurally_eligible"),
    "context": ("player_id", "source_position", "source_order", "recorded_utc", "event_type", "assignment"),
    "outcomes": ("player_id", "source_position", "source_order", "recorded_utc"),
}


def _record_digest(digest, values):
    digest.update(json.dumps(values, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    digest.update(b"\n")


def _hash_source_topology(digests, view, topology, player_id):
    orders = view.events.event_order.tolist()
    times = view.events.timestamp.tolist()
    kinds = view.events.event_type.tolist()
    contexts = {}
    for session in topology.sessions:
        first, last = session.first_position, session.last_position
        _record_digest(digests["sessions"], (player_id, first, last, orders[first], orders[last],
                                            _elapsed_nanoseconds(EPOCH, times[first]),
                                            _elapsed_nanoseconds(EPOCH, times[last]),
                                            len(session.activity_positions), session.left_boundary, session.right_boundary))
        contexts.update(dict.fromkeys(session.context_positions, "in_session"))
    for block in topology.gaming_blocks:
        _record_digest(digests["gaming_blocks"], (player_id, block.round_positions[0], block.round_positions[-1],
                                                 len(block.round_positions), block.funding_source))
    for link in topology.links:
        first = topology.sessions[link.from_session_id - 1].last_position
        last = topology.sessions[link.to_session_id - 1].first_position
        _record_digest(digests["session_links"], (player_id, first, last, _elapsed_nanoseconds(times[first], times[last]),
                                                 link.continuity_clear))
        contexts.update(dict.fromkeys(link.context_positions, "intersession"))
    for position in topology.unassigned_context_positions:
        if not topology.sessions:
            assignment = "no_sessions"
        else:
            assignment = "before_first" if position < topology.sessions[0].first_position else "after_last"
        contexts[position] = assignment
    for position, assignment in sorted(contexts.items()):
        _record_digest(digests["context"], (player_id, position, orders[position],
                                           _elapsed_nanoseconds(EPOCH, times[position]), kinds[position], assignment))
    for position in topology.outcome_positions:
        _record_digest(digests["outcomes"], (player_id, position, orders[position],
                                            _elapsed_nanoseconds(EPOCH, times[position])))


def _verify_topology_digests(tables, expected):
    for name, fields in TOPOLOGY_FIELDS.items():
        digest = sha256()
        for batch in tables[name].select(fields).to_batches(max_chunksize=8192):
            for row in batch.to_pylist():
                _record_digest(digest, [_elapsed_nanoseconds(EPOCH, row[field]) if field.endswith("_utc")
                                        else row[field] for field in fields])
        if digest.digest() != expected[name].digest():
            raise ValueError(f"Published {name} rows differ from the selected source topology")


def _report_tables(tables):
    players = tables["players"].to_pylist()
    sessions = tables["sessions"].to_pylist()
    links = tables["session_links"].to_pylist()
    contexts = tables["context"].to_pylist()
    return {
        "source_events": sum(row["source_event_count"] for row in players),
        "eligible_rounds": sum(row["eligible_round_count"] for row in players),
        "financial_only_sessions": sum(row["financial_only"] for row in sessions),
        "single_event_sessions": sum(row["qualifying_event_count"] == 1 for row in sessions),
        "two_event_sessions": sum(row["qualifying_event_count"] == 2 for row in sessions),
        "structurally_eligible_links": sum(row["structurally_eligible"] for row in links),
        "structurally_unavailable_links": sum(not row["structurally_eligible"] for row in links),
        "link_exclusion_reasons": Counter(row["ineligibility_reason"] for row in links if not row["structurally_eligible"]),
        "context_by_assignment": Counter(row["assignment"] for row in contexts),
        "bonus_related_events": Counter(row["bonus_classification"] for row in contexts if row["bonus_classification"]),
        "accounts_with_fx_rate": sum(row["conversion_available"] for row in players),
        "currencies": Counter(row["currency"] or "unavailable" for row in players),
        "packages": Counter(row["source_package"] for row in players),
    }


def run_pilot(locked, identity, directory, limit=MAX_ACCOUNTS):
    started = monotonic(), process_time()
    validation = ValidationConfig.load(VALIDATION_PATH)
    eda = EDAConfig.load(EDA_PATH)
    fx = FixedFXSnapshot.load(FX_PATH)
    if fx.fingerprint != FX_SHA256:
        raise ValueError("Pilot requires the accepted fixed FX snapshot")
    selected = select_training(locked, limit)
    roster = json_bytes({"seed": PILOT_SEED, "split_manifest_sha256": locked.manifest_sha256,
                         "selected_player_ids": selected})
    roster_sha256 = sha256(roster).hexdigest()
    directory.mkdir(mode=0o700, exist_ok=False)
    (directory / "pilot_roster.json").write_bytes(roster)

    expected = Counter()
    comparison = Counter()
    monetary_check = Counter()
    topology_digests = {name: sha256() for name in TOPOLOGY_FIELDS}

    def account_tables():
        for player_id in selected:
            view, item, split = _load_training_view(locked, player_id, identity, validation, eda)
            prepared = prepare_common_account(view, source_package=item.source_package, namespace=ACCOUNT_NAMESPACE,
                                              currency_status=item.currency_status, fx=fx, identity=identity,
                                              gaming_gap_minutes=GAMING_GAP_MINUTES)
            prepared.tables["splits"] = [split]
            expected.update(_expected_counts(view, prepared.topology))
            _hash_source_topology(topology_digests, view, prepared.topology, player_id)
            comparison.update(_compare_preflight(view, prepared.topology, validation, eda))
            monetary_check.update(_check_fx(view, fx, item.currency))
            yield prepared.tables

    features = ROOT / "src/gambling_research/features"
    packages = Counter(locked.accounts[key].source_package for key in selected)
    currencies = Counter(locked.accounts[key].currency for key in selected)
    history_sizes = [locked.accounts[key].file_size for key in selected]
    metadata = {
        "dataset_identity": locked.manifest["dataset_fingerprint"],
        "identity_policy_version": IDENTITY_VERSION,
        "topology": {"version": VERSION, "activity_gap_minutes": ACTIVITY_GAP_MINUTES,
                     "gaming_gap_minutes": GAMING_GAP_MINUTES},
        "fx_snapshot": {"version": fx.version, "sha256": fx.fingerprint},
        "source_fingerprints": _fingerprints((VALIDATION_PATH, EDA_PATH, ROOT / "reports/session_preflight/statistics.json"))
        | {"locked_dataset": locked.manifest["dataset_fingerprint"], "selected_roster": roster_sha256},
        "code_fingerprints": _fingerprints((Path(__file__).resolve(), ROOT / "audit/session_preflight_topology.py",
                                            *(features / name for name in ("activity_topology.py", "fixed_fx.py",
                                                                            "common_data.py", "common_fields.py",
                                                                            "common_parquet.py", "monetary_export.py",
                                                                            "common_split.py", "extraction.py", "sequences.py",
                                                                            "publication.py")),
                                            *(features.parent / name for name in ("loader.py", "normalization.py", "validation.py",
                                                                                   "eda/coverage.py", "eda/sessions.py")))),
        "scope": {"kind": "training_only_pilot", "accounts": len(selected), "pilot_seed": PILOT_SEED},
        "coverage": {"source_coverage_verified": None, "point_in_time_availability_verified": None,
                     "retrospective_completeness_assumed": True, "account_count_by_package": packages,
                     "account_count_by_currency": currencies},
        "split_manifest": {"sha256": locked.manifest_sha256, "split_version": locked.manifest["split_version"]},
    }
    bundle = directory / "common"
    publish_common(bundle, account_tables(), metadata=metadata)
    generation = read_common(bundle)
    tables = generation.tables
    _verify_topology_digests(tables, topology_digests)
    row_counts = {name: table.num_rows for name, table in tables.items()}
    counts = _report_tables(tables)
    actual = row_counts | {name: counts[name] for name in ("source_events", "eligible_rounds")}
    if actual != dict(expected) or set(tables["players"]["player_id"].to_pylist()) != set(selected):
        raise ValueError("Published rows do not reconcile with the selected source topology")
    observed_split = {row["player_id"]: row for row in tables["splits"].to_pylist()}
    if observed_split != {key: locked.rows[key] for key in selected}:
        raise ValueError("Published split rows do not match the complete locked split")
    stats = {
        "scope": "training_only_pilot",
        "pilot_roster_sha256": roster_sha256,
        "split_manifest_sha256": locked.manifest_sha256,
        "generation_manifest_sha256": file_sha256(generation.directory / "provenance.json"),
        "verified_artifacts_sha256": generation.manifest["artifacts_sha256"],
        "artifact_bytes": {path.name: path.stat().st_size for path in sorted(generation.directory.iterdir())},
        "row_counts": row_counts,
        "statistics": counts,
        "input_history_bytes": {"min": min(history_sizes), "max": max(history_sizes), "total": sum(history_sizes)},
        "preflight_comparison_same_accounts": comparison,
        "bounded_monetary_checks": monetary_check,
        "checks": {"schema_and_referential_integrity": "passed", "row_count_reconciliation": "passed",
                   "topology_projection_reconciliation": "passed",
                   "locked_training_membership": "passed"},
        "resources": {"wall_seconds": monotonic() - started[0], "cpu_seconds": process_time() - started[1],
                      "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},
    }
    (directory / "statistics.json").write_bytes(json_bytes(stats))
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", required=True, type=Path)
    parser.add_argument("--split-sha256", required=True)
    parser.add_argument("--key-file", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--limit", type=int, default=MAX_ACCOUNTS)
    args = parser.parse_args()
    directory = args.out.resolve()
    if directory == PROCESSED.resolve() or not directory.is_relative_to(PROCESSED.resolve()):
        parser.error("The pilot destination must be new and under the ignored processed-data directory")
    identity = ResearchIdentity(read_identity_key(args.key_file))
    locked = read_locked_split(args.split, identity=identity, expected_manifest_sha256=args.split_sha256)
    print(json_bytes(run_pilot(locked, identity, directory, args.limit)).decode(), end="")


if __name__ == "__main__":
    main()
