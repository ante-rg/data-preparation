"""Derive and publish the bounded game-aware F1 alternative on locked Training."""

import argparse
from decimal import Decimal
from fcntl import LOCK_EX, LOCK_NB, flock
import json
import os
from pathlib import Path
import resource
from tempfile import TemporaryDirectory
from time import monotonic, process_time

import pyarrow as pa
import pyarrow.parquet as pq

from audit.common_session_pilot import EDA_PATH, FX_PATH, FX_SHA256, ROOT, VALIDATION_PATH, _load_training_view
from audit.f0_session_pilot import (
    COMMON_ROOT, EXPECTED_EVENTS, EXPECTED_FINANCIAL_ONLY, EXPECTED_ROUNDS, EXPECTED_ROWS,
    EXPECTED_TRANSITIONS, TABLE_SPECS as F0_SPECS, _by_account, _read_inputs,
)
from audit.f1_game_aware_analysis import adjacency, historical, trigger_and_financial
from audit.f1_session_pilot import (
    BEHAVIOR_PATH, F0_SHA256, TABLE_SPECS as CONTROL_SPECS,
)
from audit.f2_session_pilot import _binding
from gambling_research.behavioral.config import BehavioralConfig
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.f1_game_history import (
    Destination, PERSISTENCE_WINDOWS, REFERENCE_MINIMUM, historical_context,
)
from gambling_research.features.f1_game_links import (
    LINK_COMPOSITION_COVERAGE, LINK_COMPOSITION_FEATURES, describe_link_composition,
    session_composition, summarize_link_composition,
)
from gambling_research.features.f1_game_pairs import ADJACENT_COVERAGE, ADJACENT_FEATURES, adjacent_summary, resolve_account
from gambling_research.features.f1_game_readiness import readiness
from gambling_research.features.f1_game_responses import (
    LINK_FINANCIAL_COVERAGE, STATE_RESPONSE_COVERAGE, STATE_RESPONSE_FEATURES,
    describe_link_financial, describe_state_responses,
)
from gambling_research.features.f1_inputs import SECOND_NS
from gambling_research.features.f1_transition import transition_features
from gambling_research.features.family_publication import encode_table, publish_family, read_family
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.publication import file_sha256
from gambling_research.runtime import python_string_storage


VERSION = "session-behavior-game-aware-v1"
CONTROL_SHA256 = "0de6e8ec7743be1889b5b318d5b7399b9e4dce04348fcc506fab0bf9d506efaf"
GAME_SHA256 = "6b7d0cd4333466ca45c908833332fc0b6cf68d19af7d511ee9cb085670007f26"
MAINTENANCE = COMMON_ROOT / "post-f4-stabilization"
INVENTORY = ROOT / "docs/f1_game_aware_impact_inventory.json"
CONTRACT = ROOT / "docs/f1_game_aware_contract.md"
PRESERVED_SHA256 = "7152cb047f825ba0037ba2595817f6fc69b9cb84515e548941dd4f81f3355f03"
REVIEW_SHA256 = "5cf949c27c64dae4c8496c7b3119d9126fd40eb6c73bd979a3455a9f1f8bae18"
MAINTENANCE_VERIFY_SHA256 = "7f404ea036ad5c89b97d6bd23c99033fda432e352968f8fc8732d06c85483eff"
BASE_COUNTS = {
    "accounts": 240, "source_events": EXPECTED_EVENTS, "eligible_rounds": EXPECTED_ROUNDS,
    "sessions": EXPECTED_ROWS["sessions"], "gaming_blocks": EXPECTED_ROWS["gaming_blocks"],
    "eligible_links": EXPECTED_TRANSITIONS, "financial_only_sessions": EXPECTED_FINANCIAL_ONLY,
}
PAIR_COUNTS = {
    "compatible_adjacent_pairs": 690112, "game_switches": 4792, "sessions_with_switch": 1009,
    "accounts_with_switch": 220, "primary_switches": 943, "sensitivity_switches": 2043,
    "block_starts_without_predecessor": 3231,
}
_HISTORY_FIELDS = {
    "player_id": pa.string(), "scope": pa.string(), "observation_id": pa.string(), "funding": pa.string(),
    "origin_position": pa.int64(), "destination_position": pa.int64(), "comparison_ordinal": pa.int64(),
    "prior_count": pa.int64(), "first_observed_game_visit": pa.bool_(), "prior_reference_available": pa.bool_(),
    "prior_p25_eur": pa.float64(), "prior_median_eur": pa.float64(), "prior_p75_eur": pa.float64(),
    "prior_p95_eur": pa.float64(), "delta_from_prior_median_eur": pa.float64(),
    "relative_to_prior_median": pa.float64(), "inside_prior_iqr": pa.bool_(), "above_prior_p95": pa.bool_(),
    "direct_delta_eur": pa.float64(), "direct_relative_delta": pa.float64(), "direct_direction": pa.int64(),
    "primary_status": pa.string(), "sensitivity_status": pa.string(),
}
for _width in PERSISTENCE_WINDOWS:
    _prefix = f"rounds_{_width}_"
    _HISTORY_FIELDS.update({_prefix + name: type_ for name, type_ in (
        ("complete", pa.bool_()), ("median_eur", pa.float64()), ("delta_from_origin_eur", pa.float64()),
        ("relative_to_origin", pa.float64()), ("delta_from_prior_median_eur", pa.float64()),
        ("relative_to_prior_median", pa.float64()), ("inside_prior_iqr", pa.bool_()), ("above_prior_p95", pa.bool_()),
    )})
HISTORY_SCHEMA = pa.schema(_HISTORY_FIELDS)


def _merge_fields(*groups):
    merged = {}
    for group in groups:
        if merged.keys() & group.keys():
            raise ValueError("Game-aware F1 field names must be distinct")
        merged.update(group)
    return merged


STATE_FEATURES = _merge_fields(ADJACENT_FEATURES, STATE_RESPONSE_FEATURES)
STATE_CHANGES = {name: definition for name, definition in transition_features(STATE_FEATURES).items()
                 if definition["group"] == "endpoint_change"}
STATE_CHANGES = {
    name: spec | {
        "formula": "Destination minus origin, using the same game-aware state feature definition.",
        "scope": "intrinsic_endpoint_difference",
        "source_evidence": "The same experimental state descriptor at both accepted adjacent endpoints.",
        "relationship_to_families": "Signed changes of the game-aware F1 state descriptors.",
    } for name, spec in STATE_CHANGES.items()
}
SUPPLEMENT_SPECS = {
    "states": ("session_id", STATE_FEATURES),
    "transitions": ("transition_id", _merge_fields(STATE_CHANGES, LINK_COMPOSITION_FEATURES)),
    "state_coverage": ("session_id", _merge_fields(ADJACENT_COVERAGE, STATE_RESPONSE_COVERAGE)),
    "transition_coverage": ("transition_id", _merge_fields(LINK_COMPOSITION_COVERAGE, LINK_FINANCIAL_COVERAGE)),
}
TABLE_SPECS = {name: (key, _merge_fields(CONTROL_SPECS[name][1], fields))
               for name, (key, fields) in SUPPLEMENT_SPECS.items()}


def _read_pinned(path, expected):
    if file_sha256(path) != expected:
        raise ValueError(f"Accepted dependency fingerprint differs: {path.relative_to(ROOT)}")
    return json.loads(path.read_bytes())


def verify_preservation():
    snapshot = _read_pinned(MAINTENANCE / "preservation_snapshot.json", PRESERVED_SHA256)
    for name, expected in snapshot.items():
        path = ROOT / name
        actual = str(path.readlink()) if path.is_symlink() else file_sha256(path)
        if actual != expected:
            raise ValueError(f"Accepted maintenance dependency changed: {name}")
    if len(snapshot) != 904:
        raise ValueError("Unexpected maintenance preservation inventory")
    _read_pinned(MAINTENANCE / "artifact_verification.json", MAINTENANCE_VERIFY_SHA256)
    _read_pinned(ROOT / "reports/session_foundation/post_f4_stabilization_review.json", REVIEW_SHA256)
    return len(snapshot)


def _inputs():
    verify_preservation()
    identity, locked, common, accounts = _read_inputs()
    game_path = COMMON_ROOT / "game-stake-v1"
    game = _read_pinned(game_path / "provenance.json", GAME_SHA256)
    if game["input_binding"] != _binding(locked, common, accounts):
        raise ValueError("Accepted game-aware analysis does not bind these Training inputs")
    for name, digest in game["artifacts_sha256"].items():
        if file_sha256(game_path / name) != digest:
            raise ValueError("Accepted game-aware payload fingerprint differs")
    control = read_family(COMMON_ROOT / "f1-pilot-v1", common, CONTROL_SPECS)
    f0 = read_family(COMMON_ROOT / "f0-pilot-v1-verified", common, F0_SPECS)
    if file_sha256(control.directory / "provenance.json") != CONTROL_SHA256:
        raise ValueError("Expected the accepted original F1 control generation")
    if file_sha256(f0.directory / "provenance.json") != F0_SHA256:
        raise ValueError("Expected the accepted session F0 reference")
    fx, config = FixedFXSnapshot.load(FX_PATH), BehavioralConfig.load(BEHAVIOR_PATH)
    if fx.fingerprint != FX_SHA256 or (
        config.loss_to_deposit_mode, config.response_horizon_rounds, config.large_win_gross_stake_multiple
    ) != ("next_deposit", 10, Decimal(10)):
        raise ValueError("Expected the frozen FX snapshot and accepted F1 behavior configuration")
    return identity, locked, common, accounts, control, f0, fx, config


def _source_fingerprints():
    paths = {
        Path(__file__).resolve(), ROOT / "audit/f1_game_aware_analysis.py", CONTRACT, INVENTORY,
        ROOT / "src/gambling_research/runtime.py", BEHAVIOR_PATH, VALIDATION_PATH, EDA_PATH, FX_PATH,
        *sorted((ROOT / "src/gambling_research/features").glob("f1_game_*.py")),
    }
    return {path.relative_to(ROOT).as_posix(): file_sha256(path) for path in sorted(paths)} | {
        "accepted_f0": F0_SHA256, "accepted_f1": CONTROL_SHA256, "accepted_game_stake": GAME_SHA256,
        "accepted_maintenance_snapshot": PRESERVED_SHA256, "accepted_maintenance_review": REVIEW_SHA256,
    }


def _index(table, key):
    return {row[key]: row for row in table.to_pylist()}


def _partition_values(output, pair, ids, values):
    coverage = "state_coverage" if pair == "states" else "transition_coverage"
    names = set(SUPPLEMENT_SPECS[pair][1]) | set(SUPPLEMENT_SPECS[coverage][1])
    if names != values.keys():
        raise ValueError(f"Game-aware {pair} fields disagree with registered definitions: {sorted(names ^ values.keys())}")
    for table in (pair, coverage):
        output[table].append(ids | {name: values[name] for name in SUPPLEMENT_SPECS[table][1]})


def _account(view, source, originals, fx, config, gap_ns):
    sessions, context, games = resolve_account(view, source, gaming_gap_ns=gap_ns)
    by_id = {session.session_id: session for session in sessions}
    state_values, composition, terminal = {}, {}, {}
    rate = fx.rates.get(view.currency)
    rows = {name: [] for name in SUPPLEMENT_SPECS}
    requests = []
    for session in sessions:
        key = session.session_id
        adjacent, switches = adjacent_summary(session, games, rate)
        requests.extend(Destination("adjacent_switch", key, before, after, change)
                        for before, after, change in switches)
        responses, terminal[key], financial = describe_state_responses(
            session, games, fx=fx, currency=view.currency, horizon=config.response_horizon_rounds,
            win_multiple=config.large_win_gross_stake_multiple, original=originals["states"][key],
            original_coverage=originals["state_coverage"][key],
        )
        requests.extend(Destination(f"within_{kind}", key, before, after, change)
                        for kind, before, after, change in financial)
        values = adjacent | responses
        state_values[key] = values
        composition[key] = session_composition(session, games)
        _partition_values(rows, "states", {"player_id": session.player_id, "session_id": key}, values)

    for link in source["session_links"]:
        if not link["structurally_eligible"]:
            continue
        origin, destination, key = link["from_session_id"], link["to_session_id"], link["transition_id"]
        controls, financial = describe_link_financial(
            by_id[origin], by_id[destination], terminal[origin], context.get(key, ()), games,
            fx=fx, currency=view.currency, original=originals["transitions"][key],
            original_coverage=originals["transition_coverage"][key],
        )
        requests.extend(Destination(f"cross_{kind}", key, before, after, change)
                        for kind, before, after, change in financial)
        changes = {}
        for name, spec in STATE_CHANGES.items():
            feature = spec["source_feature"]
            left, right = state_values[origin][feature], state_values[destination][feature]
            changes[name] = right - left if left is not None and right is not None else None
        direct = describe_link_composition(composition[origin], composition[destination], rate)
        ids = {"player_id": link["player_id"], "transition_id": key}
        _partition_values(rows, "transitions", ids, changes | controls | direct)
    return rows, historical_context(sessions, games, requests, rate)


def _extract(identity, locked, common, accounts, control, fx, config):
    grouped = {name: _by_account(common.tables[name]) for name in (
        "sessions", "gaming_blocks", "context", "session_links",
    )}
    originals = {name: _index(control.tables[name], key) for name, (key, _) in CONTROL_SPECS.items()}
    validation, eda = ValidationConfig.load(VALIDATION_PATH), EDAConfig.load(EDA_PATH)
    gap_ns = int(Decimal(str(common.manifest["topology"]["gaming_gap_minutes"])) * 60 * SECOND_NS)
    rows = {name: [] for name in SUPPLEMENT_SPECS}
    context = []
    events, rounds, blocks, financial_only = 0, 0, 0, 0
    for account in accounts:
        view, _, _ = _load_training_view(locked, account, identity, validation, eda)
        source = {name: grouped[name][account] for name in grouped}
        calculated, history = _account(view, source, originals, fx, config, gap_ns)
        for name in rows:
            rows[name].extend(calculated[name])
        context.extend(history)
        events += len(view.events)
        rounds += len(view.rounds)
        blocks += len(source["gaming_blocks"])
        financial_only += sum(row["financial_only"] for row in source["sessions"])
    counts = {
        "accounts": len(accounts), "source_events": events, "eligible_rounds": rounds,
        "sessions": len(rows["states"]), "gaming_blocks": blocks, "eligible_links": len(rows["transitions"]),
        "financial_only_sessions": financial_only,
    }
    return rows, context, counts


def _json(path, value):
    path.write_text(json.dumps(value, allow_nan=False, sort_keys=True, indent=2) + "\n")


def _resources(start, cpu):
    return {"wall_seconds": monotonic() - start, "cpu_seconds": process_time() - cpu,
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}


def _write_checkpoint(directory, rows, history, counts, binding, resources):
    with TemporaryDirectory(prefix=".f1-game-aware-", dir=directory) as scratch:
        stage = Path(scratch) / "checkpoint"
        stage.mkdir(mode=0o700)
        for table, values in rows.items():
            pq.write_table(encode_table(*SUPPLEMENT_SPECS[table], values), stage / f"{table}.parquet")
        if any(row.keys() != _HISTORY_FIELDS.keys() for row in history):
            raise ValueError("Historical-context schema differs from the declared fields")
        pq.write_table(pa.Table.from_pylist(history, schema=HISTORY_SCHEMA), stage / "historical_context.parquet")
        manifest = {
            "binding": binding, "counts": counts, "historical_rows": len(history),
            "artifacts_sha256": {path.name: file_sha256(path) for path in stage.iterdir()},
            "derivation_resources": resources,
        }
        _json(stage / "manifest.json", manifest)
        stage.rename(directory / "checkpoint")


def _read_checkpoint(directory, binding):
    root = directory / "checkpoint"
    manifest = json.loads((root / "manifest.json").read_bytes())
    if manifest["binding"] != binding or manifest["counts"] != BASE_COUNTS:
        raise ValueError("Game-aware F1 checkpoint input binding or population differs")
    expected = {f"{name}.parquet" for name in (*SUPPLEMENT_SPECS, "historical_context")}
    if manifest["artifacts_sha256"].keys() != expected:
        raise ValueError("Game-aware F1 checkpoint artifact inventory differs")
    for name, digest in manifest["artifacts_sha256"].items():
        if file_sha256(root / name) != digest:
            raise ValueError(f"Game-aware F1 checkpoint digest differs: {name}")
    supplements = {name: pq.read_table(root / f"{name}.parquet") for name in SUPPLEMENT_SPECS}
    history = pq.read_table(root / "historical_context.parquet")
    if history.schema != HISTORY_SCHEMA or history.num_rows != manifest["historical_rows"]:
        raise ValueError("Game-aware F1 historical-context checkpoint differs")
    return supplements, history.to_pylist(), manifest


def _assemble(control, supplements):
    tables = {}
    for name, (key, _) in TABLE_SPECS.items():
        base, extra = control[name], supplements[name]
        if not base.select(["player_id", key]).equals(extra.select(["player_id", key])):
            raise ValueError(f"Game-aware {name} keys differ from the accepted control")
        table = base
        for field in list(extra.schema)[2:]:
            table = table.append_column(field, extra[field.name])
        if not table.select(base.column_names).equals(base, check_metadata=True):
            raise ValueError(f"Game-aware {name} control projection differs")
        tables[name] = table
    return tables


def _joined(supplements, table):
    predictors = supplements[table].to_pylist()
    coverage_name = "state_coverage" if table == "states" else "transition_coverage"
    coverage = supplements[coverage_name].to_pylist()
    return [left | right for left, right in zip(predictors, coverage, strict=True)]


def _comparison(supplements, history):
    states, transitions = (_joined(supplements, table) for table in ("states", "transitions"))
    stakes = adjacency(states)
    triggers, financial = trigger_and_financial(states, transitions)
    return {
        "adjacent_stakes": stakes, "trigger_responses": triggers, "financial_associations": financial,
        "adjacent_link_composition": summarize_link_composition(transitions),
        "historical_context": historical(history),
        "populations": {
            "estimates": "Retrospective observed windows on the exact locked Training pilot.",
            "dependence": "Overlapping trigger responses can share rounds. Comparisons are descriptive.",
            "weights": "Event-weighted results pool measured opportunities. Equal-account results average account means.",
            "financial_followup": "Observed compatible gaming and stake endpoint eligibility are separate.",
            "signs": "Opposite signs require strictly nonzero changes in opposite directions.",
        },
    }


def _reconcile(comparison):
    if comparison["adjacent_stakes"]["total"] != PAIR_COUNTS:
        raise ValueError(f"Adjacent opportunities differ from accepted counts: {comparison['adjacent_stakes']['total']}")
    reference = json.loads((COMMON_ROOT / "game-stake-v1/reconciliation.json").read_bytes())
    for funding, groups in comparison["adjacent_stakes"]["funding"].items():
        for report_key, accepted_key in (("same_game", "same_game"), ("cross_game", "game_change")):
            counts = groups[report_key]["counts"]
            accepted = reference["funding"][funding]["adjacent_pair_groups"][accepted_key]
            if (counts["pairs"], counts["increases"] + counts["decreases"]) != (
                accepted["pairs"], accepted["stake_changes"]
            ):
                raise ValueError("Funding-specific adjacency differs from accepted game-aware evidence")
    accepted_history = {"REAL": (921, 1918, 2648, 2442, 127, 67), "BONUS": (259, 1228, 1434, 1323, 24, 14)}
    for funding, expected in accepted_history.items():
        row = comparison["historical_context"]["adjacent_switch"][funding]
        counts = (row["prior_reference_available"], row["first_observed_game_visit"],
                  row["persistence"]["5"]["complete"], row["persistence"]["10"]["complete"],
                  row["primary_inside_prior_iqr"], row["primary_above_prior_p95"])
        if counts != expected:
            raise ValueError("Historical coverage differs from the accepted game-aware experiment")


def _mapping(control, supplements):
    mapping = json.loads(INVENTORY.read_bytes())
    if (mapping["control_manifest_sha256"] != CONTROL_SHA256
            or mapping["control_dictionary_sha256"] != file_sha256(control.directory / "feature_dictionary.json")
            or mapping["candidate"] != "F1/" + VERSION):
        raise ValueError("Preimplementation mapping differs from the accepted control")
    for table in ("states", "transitions"):
        names = [row["original"] for row in mapping["tables"][table]]
        if names != control.tables[table].column_names[2:] or any(
            row["original"] != row["candidate"] or row["preservation"] != "exact_original"
            for row in mapping["tables"][table]
        ):
            raise ValueError(f"Original-to-candidate mapping is incomplete for {table}")
    mapping["supplemental"] = {
        table: [
            {"name": name, "category": 6 if table.endswith("_coverage") else 5,
             "promotion": "coverage" if table.endswith("_coverage") else "candidate_predictor"}
            for name in supplements[table].column_names[2:]
        ] for table in supplements
    }
    mapping["historical_context"] = {"classification": 6, "promotion": "historical_evidence_only",
                                     "schema": {name: str(type_) for name, type_ in _HISTORY_FIELDS.items()}}
    return mapping


def _run(directory, profile_accounts):
    started, cpu = monotonic(), process_time()
    identity, locked, common, accounts, control, f0, fx, config = _inputs()
    fingerprints = _source_fingerprints()
    binding = {
        "version": VERSION, "accepted_sources": _binding(locked, common, accounts),
        "source_fingerprints": fingerprints, "fx_sha256": fx.fingerprint, "behavior": config.to_dict(),
    }
    if profile_accounts:
        roster = [accounts[index * len(accounts) // profile_accounts] for index in range(profile_accounts)]
        rows, history, counts = _extract(identity, locked, common, roster, control, fx, config)
        profile_tables = {name: encode_table(*SUPPLEMENT_SPECS[name], values) for name, values in rows.items()}
        stats = {
            "scope": "deterministic_locked_training_profile", "accounts": profile_accounts,
            "inputs": counts, "historical_rows": len(history), "source_fingerprints": fingerprints,
            "typed_supplement_bytes": {name: table.nbytes for name, table in profile_tables.items()},
            "resources": _resources(started, cpu),
        }
        _json(directory / "profile.json", stats)
        return stats
    if not (directory / "checkpoint").exists():
        rows, history, counts = _extract(identity, locked, common, accounts, control, fx, config)
        if counts != BASE_COUNTS:
            raise ValueError(f"Bounded game-aware F1 population differs from the accepted pilot: {counts}")
        _write_checkpoint(directory, rows, history, counts, binding, _resources(started, cpu))
        del rows, history

    supplement, history, checkpoint = _read_checkpoint(directory, binding)
    tables = _assemble(control.tables, supplement)
    comparison = _comparison(supplement, history)
    _reconcile(comparison)
    mapping = _mapping(control, supplement)
    ready = readiness(tables, control.tables, f0.tables)
    preservation = verify_preservation()
    if _source_fingerprints() != fingerprints:
        raise ValueError("Game-aware F1 implementation or contract changed during extraction")
    checkpoint_root = directory / "checkpoint"
    checkpoint_sha256 = file_sha256(checkpoint_root / "manifest.json")
    output = publish_family(directory, common, TABLE_SPECS, tables, metadata={
        "family": "F1", "family_version": VERSION,
        "configuration": {
            "behavior": config.to_dict(), "fx_version": fx.version, "fx_sha256": fx.fingerprint,
            "game_switch_thresholds": {"primary": ["1", "0.50"], "sensitivity": ["0.20", "0.25"]},
            "history_minimum": REFERENCE_MINIMUM, "persistence_rounds": list(PERSISTENCE_WINDOWS),
        },
        "source_fingerprints": fingerprints | {"game_aware_derivation_checkpoint": checkpoint_sha256},
    }, documents={
        "original_to_candidate.json": mapping, "comparison.json": comparison, "readiness.json": ready,
        "historical_context.json": {
            "scope": "restricted_retrospective_context", "rows": len(history),
            "checkpoint_manifest_sha256": checkpoint_sha256,
            "historical_context_parquet_sha256": checkpoint["artifacts_sha256"]["historical_context.parquet"],
        },
    })
    bundle = read_family(directory, common, TABLE_SPECS)
    if output != bundle.directory or any(
        not table.equals(bundle.tables[name], check_metadata=True) for name, table in tables.items()
    ):
        raise ValueError("Experimental F1 verified read-back differs from the assembled candidate")
    stats = {
        "family": "F1", "version": VERSION, "counts": BASE_COUNTS, "adjacent": PAIR_COUNTS,
        "table_rows": {name: table.num_rows for name, table in tables.items()},
        "predictors": {name: tables[name].num_columns - 2 for name in ("states", "transitions")},
        "historical_rows": len(history), "family_manifest_sha256": file_sha256(output / "provenance.json"),
        "checkpoint_manifest_sha256": checkpoint_sha256, "preservation_checked_paths": preservation,
        "artifact_bytes": {path.name: path.stat().st_size for path in output.iterdir()},
        "checkpoint_bytes": {path.name: path.stat().st_size for path in checkpoint_root.iterdir()},
        "resources": _resources(started, cpu), "extraction_resources": checkpoint["derivation_resources"],
    }
    _json(directory / "run_statistics.json", stats)
    return stats


def run(directory, *, profile_accounts=None):
    """Use one new output directory, or resume its exact unpublished checkpoint."""
    directory = Path(directory)
    if directory.is_symlink() or directory.resolve().parent != COMMON_ROOT.resolve():
        raise ValueError("Choose a new restricted directory directly under data/processed/session_common")
    if profile_accounts is not None and not 1 <= profile_accounts <= 10:
        raise ValueError("Choose a deterministic profile size between 1 and 10")
    directory.mkdir(mode=0o700, exist_ok=True)
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        flock(descriptor, LOCK_EX | LOCK_NB)
        contents = {path.name for path in directory.iterdir()}
        if contents and (profile_accounts or contents != {"checkpoint"}):
            raise ValueError("Choose a new game-aware F1 output directory")
        with python_string_storage():
            return _run(directory, profile_accounts)
    finally:
        os.close(descriptor)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--profile-accounts", type=int, choices=range(1, 11), metavar="1–10")
    args = parser.parse_args()
    print(json.dumps(run(args.out, profile_accounts=args.profile_accounts), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
