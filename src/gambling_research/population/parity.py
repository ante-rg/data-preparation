"""Compare the bounded generalized extraction with the accepted immutable pilot."""
from dataclasses import replace
import json
from time import monotonic, process_time

import pyarrow as pa
import pyarrow.parquet as pq

from gambling_research.features.publication import feature_bundle_directory, file_sha256

from . import f012, f3, f4
from .checkpoint import ResourceGuard, StageCheckpoint, atomic_json
from .extract import F01_REPS, F2_VARIANTS, F4_VARIANTS, FAMILY_TABLES, common_tables, family_file, numerical_shard
from .scope import ACCEPTED, MARKER_SHA256, OUTPUT, SPLIT_SHA256, fingerprint, pinned_json

_PILOT_F4_SUMMARY = "b62a3263cbf2f2d3d3e955c893c03e10f5dad976f5b37f81ed99d56e3fecec8f"
_REQUIRED_CHECKS = {"common", "numerical", "f2_cache", "history", "markers", "portfolio"}
_PARITY_MODULES = {"extract.py", "f012.py", "f012_pilot.py", "f3.py", "f4.py", "markers.py", "parity.py"}


def _parity_code(plan):
    return fingerprint({name: digest for name, digest in plan["code"].items()
                        if "/population/" not in name or name.rsplit("/", 1)[1] in _PARITY_MODULES})


def pilot_freeze():
    vocab = f3.read_pilot_freeze(ACCEPTED / "f3-session-v1/frozen_vocabularies.json")
    root = ACCEPTED / "f4-session-v1"
    records = pinned_json(root / "freeze_summary.json", _PILOT_F4_SUMMARY)
    models = {name: f4.read_frozen(root / records["variants"][name]["frozen_path"],
                                   records["variants"][name]["frozen_sha256"], name) for name in F4_VARIANTS}
    return vocab, models


def verify_pilot(scope, plan, directory, resources, state, binding, common, checkpoints):
    if scope.purpose != "pilot" or len(scope.accounts) != 240:
        raise PermissionError("Compatibility must use the exact locked pilot roster")
    from audit.marker_phase_a_inputs import FAMILY_TABLES as LOGICAL_TABLES, authenticate, indexed
    from .f012_pilot import open_accepted_f2_pilot
    from .markers import verify_pilot_markers

    started = monotonic(), process_time()
    with ResourceGuard(directory / "resource-parity.json", resources, "pilot_parity") as guard:
        vocab, models = pilot_freeze()
        accepted = open_accepted_f2_pilot()
        if accepted.roster != scope.accounts:
            raise ValueError("Pilot account roster differs")
        common_outputs = [common_tables(shard.directory) for shard in common]
        common_rows = {}
        for name, expected in accepted.common.tables.items():
            actual = pa.concat_tables([item[name] for item in common_outputs])
            _equal(actual, expected, f"common/{name}")
            common_rows[name] = actual.num_rows
        for key, account in checkpoints.items():
            path = account.directory
            accepted.compare_account(f012.F2Account(
                key, "", pq.read_table(path / "f2_runs.parquet"),
                pq.read_table(path / "f2_block_diagnostics.parquet"), {},
            ))
        cache_count = accepted.cache.table.num_rows
        accepted_cache_digest = file_sha256(ACCEPTED / "f2-pilot-v1/cache/provenance.json")
        del accepted, common_outputs
        artifacts = []
        for shard in common:
            guard.check()
            group = shard.record["evidence"]["accounts"]
            stage, _ = numerical_shard(
                state / "numerical" / shard.directory.name,
                {"common": binding.sha256, "common_shard": shard.sha256,
                 "plan": fingerprint(plan), "f3": {name: value.sha256 for name, value in vocab.items()},
                 "f4": {name: value.sha256 for name, value in models.items()}},
                shard, [checkpoints[key] for key in group], vocab, models,
            )
            artifacts.append(stage)
        pilot = authenticate()
        inputs = pilot.inputs.copy()
        paths = {"F0": "f0-pilot-v1-verified", "F1": "f1-pilot-v1", "F1-GAME": "f1-game-aware-v1"}
        numerical = {}
        for name in (*F01_REPS, *F2_VARIANTS, *vocab, *models):
            guard.check()
            family_roots = {"F2": "f2-pilot-v1", "F3": "f3-session-v1", "F4": "f4-session-v1"}
            folder = paths[name] if name in paths else f"{family_roots[name[:2]]}/{name}"
            reference = feature_bundle_directory(ACCEPTED / folder)
            if file_sha256(reference / "provenance.json") != pilot.provenance["family_manifests"][name]:
                raise ValueError("Accepted pilot numerical manifest changed")
            if name in (*F01_REPS, *F2_VARIANTS):
                expected_dictionary = pilot.inputs[name]["dictionary"]
                if f012.representation_dictionary(name) != expected_dictionary:
                    raise ValueError(f"Population dictionary changed for {name}")
            entry = pilot.inputs[name].copy()
            numerical[name] = {}
            for logical, table in LOGICAL_TABLES.items():
                expected = pq.read_table(reference / f"{table}.parquet")
                physical = "F1-GAME" if name == "F1" else name
                actual = pa.concat_tables([pq.read_table(item.directory / family_file(physical, table))
                                           for item in artifacts])
                if name == "F1":
                    actual = actual.select(expected.column_names)
                _equal(actual, expected, f"{name}/{table}")
                numerical[name][table] = {"rows": expected.num_rows, "columns": expected.num_columns - 2}
                entry[logical] = indexed(actual, actual.column_names[1])
            inputs[name] = entry
        history = pa.concat_tables([pq.read_table(item.directory / "destination_history.parquet") for item in artifacts])
        source = ACCEPTED / "f1-game-aware-v1/checkpoint/historical_context.parquet"
        if file_sha256(source) != pilot.provenance["f1_history_sha256"]:
            raise ValueError("Accepted history changed")
        _equal(history, pq.read_table(source), "destination history")
        inputs["history"] = history.to_pandas()
        marker = verify_pilot_markers(replace(pilot, inputs=inputs))
        if marker["markers"] != 300 or marker["grids"] != 53 or marker["population_rules"] != 56:
            raise ValueError("Pilot markers differ from the complete accepted catalog")
        report = {
            "status": "passed", "scope": "pilot", "accounts": len(scope.accounts),
            "plan_sha256": fingerprint(plan), "scope_sha256": scope.sha256, "common_sha256": binding.sha256,
            "split_sha256": SPLIT_SHA256, "marker_sha256": MARKER_SHA256,
            "account_inputs_sha256": fingerprint(plan["account_inputs"]),
            "parity_code_sha256": _parity_code(plan), "checks": sorted(_REQUIRED_CHECKS),
            "common_rows": common_rows, "representations_matched": numerical, "accepted_numerical_representations": 24,
            "historical_rows": history.num_rows, "f2_cache_exact_rows": cache_count,
            "accepted_f2_cache_sha256": accepted_cache_digest, "marker": marker,
            "numerical_checkpoints": [(checkpoint.directory.name, checkpoint.sha256) for checkpoint in artifacts],
            "wall_seconds": monotonic() - started[0], "cpu_seconds": process_time() - started[1],
        }
        atomic_json(state / "parity.json", report)
        atomic_json(OUTPUT / "parity-gate.json", {"plan": fingerprint(plan), "sha256": fingerprint(report)})
        return report


def _equal(actual, expected, label):
    if not actual.equals(expected, check_metadata=True):
        detail = "schema or row count"
        if actual.schema.equals(expected.schema, check_metadata=True) and actual.num_rows == expected.num_rows:
            changed = [name for name in actual.column_names if not actual[name].equals(expected[name])]
            detail = f"{len(changed)} differing columns, first {changed[:3]}"
        raise ValueError(f"Exact pilot parity failure for {label}: {detail}")


def require_gate(root, plan):
    gate = json.loads((root / "parity-gate.json").read_bytes())
    if any(len(gate[field]) != 64 or any(c not in "0123456789abcdef" for c in gate[field])
           for field in ("plan", "sha256")):
        raise ValueError("Invalid pilot parity gate")
    state = root / "pilot" / gate["plan"]
    report = pinned_json(state / "parity.json", gate["sha256"])
    if (report["status"] != "passed" or report["accounts"] != 240 or report["plan_sha256"] != gate["plan"]
            or set(report["checks"]) != _REQUIRED_CHECKS or report["split_sha256"] != SPLIT_SHA256
            or report["marker_sha256"] != MARKER_SHA256
            or report["account_inputs_sha256"] != fingerprint(plan["account_inputs"])
            or report.get("parity_code_sha256") != _parity_code(plan)):
        raise PermissionError("Complete pilot parity is required before opening larger Training histories")
    for name, digest in report["numerical_checkpoints"]:
        StageCheckpoint.open(state / "numerical" / name, expected_sha256=digest)
    common = json.loads((state / "common-binding.json").read_bytes())
    if fingerprint(common) != report["common_sha256"]:
        raise ValueError("The pilot common binding differs")
    for name, digest in common["shards"]:
        StageCheckpoint.open(state / "common" / name, expected_sha256=digest)
    return report
