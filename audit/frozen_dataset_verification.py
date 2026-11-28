"""Verify and activate the three-partition frozen dataset index from local artifacts."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from audit.full_training_verification import digest, read
from gambling_research.population.checkpoint import atomic_json
from gambling_research.population.scope import APPROVED_TRAINING_FREEZE, document_bytes


def logical_contract(manifest):
    contract = {}
    for name, details in manifest["views"].items():
        identity = tuple(json.loads(name)[:-1])
        projection = details.get("projection")
        columns = None if projection is None else (json.loads(projection["source"])[:-1], projection["columns"])
        contract[identity] = (
            details["columns"], details["dictionary"], details["value_schema"], details.get("schema"), columns,
        )
    return contract


def sample_projections(base, state, plan, publication, manifest):
    checked = 0
    for name, entry in manifest["views"].items():
        projection = entry.get("projection")
        if projection is None:
            continue
        role, _, representation, scope, _ = json.loads(name)
        source = manifest["views"][projection["source"]]
        order = entry["shard_order"]
        if len(projection["alias_proof"]) != len(order):
            raise ValueError("Incomplete projection proof inventory")
        filename = scope + "s" if role == "features" else scope + "_coverage"
        for index in (0, len(order) // 2, len(order) - 1):
            parent = pq.read_table(publication / source["shards"][index]["path"])
            keys = [field for field in parent.column_names if field in {"player_id", "session_id", "transition_id"}]
            output = parent.select([*keys, *(old for _, old in projection["columns"])]).rename_columns(
                [*keys, *(new for new, _ in projection["columns"])])
            shard = order[index]
            if representation == "F1/session-behavior-v1":
                account_root = base / "account-evidence" / sha256(document_bytes(plan["account_inputs"])).hexdigest()
                members = pq.read_table(state / "common" / shard / "players.parquet", columns=["player_id"])
                expected = pa.concat_tables([pq.read_table(account_root / key / f"F1.{filename}.parquet")
                                             for key in members["player_id"].to_pylist()])
            else:
                expected = pq.read_table(state / "numerical" / shard / f"{representation}.{filename}.parquet")
            if not output.equals(expected, check_metadata=True):
                raise ValueError("Sample projection differs from independently scored control")
            checked += 1
    return checked


def verify(base, lock, candidate):
    locked_manifest = read(lock / "manifest.json", candidate["split_sha256"])
    if digest(lock / "splits.parquet") != locked_manifest["artifacts_sha256"]["splits.parquet"]:
        raise ValueError("Locked split table differs")
    members = {row["player_id"]: row["split"] for row in pq.read_table(lock / "splits.parquet").to_pylist()}
    targets = {"train": 7000, "validation": 1500, "internal_test": 1500}
    if len(members) != 10000 or Counter(members.values()) != targets or set(candidate["partitions"]) != targets.keys():
        raise ValueError("Final cohort differs from the exact split allocations")

    counts, observed, all_keys = {}, set(), {"state": set(), "transition": set()}
    fit_files, training_contract, training_grids = {}, {}, {}
    projection_count = 0
    for partition, target in targets.items():
        row = candidate["partitions"][partition]
        release = base / row["release"]
        state = release.parent
        plan_sha = row["plan_sha256"]
        plan = read(state.parent / "plans" / f"{plan_sha}.json", plan_sha)
        publication = release / ".current"
        manifest = read(publication / "manifest.json", row["manifest_sha256"])
        if (manifest["scope"]["partition"] != partition or manifest["scope"]["freeze_sha256"] != candidate["freeze_sha256"]
                or manifest["provenance"]["plan_sha256"] != plan_sha or plan["scope"]["partition"] != partition):
            raise ValueError("Release partition, frozen identity or plan differs")
        dependency_records = manifest["dependencies"]
        for record in dependency_records.values():
            if digest(publication / record["path"]) != record["sha256"]:
                raise ValueError("Released dependency bytes differ")
        dependency_hashes = {name: record["sha256"] for name, record in dependency_records.items()}
        if dependency_hashes["freeze"] != candidate["freeze_sha256"]:
            raise ValueError("Release has a different freeze")
        contract = logical_contract(manifest)
        grids = {json.loads(name)[1]: entry["schema"] for name, entry in manifest["keys"].items()}
        if len(contract) != 167 or len(grids) != 15:
            raise ValueError("Final coverage, marker, history or numerical view inventory differs")
        if partition == "train":
            fit_files = {name: value for name, value in dependency_hashes.items()
                         if name not in {"common-binding", "f2-cache-inventory"}}
            training_contract, training_grids = contract, grids
            portfolio = read(publication / dependency_records["portfolio"]["path"])
        else:
            if (contract != training_contract or grids != training_grids
                    or any(dependency_hashes[name] != expected for name, expected in fit_files.items())
                    or dependency_hashes["training-freeze-approval"] != candidate["approval_sha256"]
                    or plan["approved_frozen_dependencies"] != fit_files | {
                        "training-freeze-approval": candidate["approval_sha256"],
                    }):
                raise ValueError("Frozen holdout contract or learned dependencies differ from Training")
            projection_count += sample_projections(base, state, plan, publication, manifest)
        if any(json.loads(name)[-1] != partition for name in manifest["views"]):
            raise ValueError("Release exposes another partition")
        features = {(name, scope) for role, _, name, scope in contract if role == "features"}
        expected_features = {(rep["id"], scope) for rep in portfolio["representations"] for scope in ("state", "transition")}
        marker_ids = {column for (role, _, _, _), view in contract.items() if role == "markers" for column in view[0]}
        if features != expected_features or len(marker_ids) != 234:
            raise ValueError("Representation or marker inventory differs from the approved candidate")
        registry = read(publication / dependency_records["marker-registry"]["path"])
        if len(registry["rules"]) != 56 or set(registry["rules"]) - marker_ids:
            raise ValueError("Frozen thresholds differ from published markers")
        if any(set(view[0]) & {"outcome", "outcomes", "split", "recorded_activation"}
               for identity, view in contract.items() if identity[0] != "history"):
            raise ValueError("Predictive payload exposes an administrative identity")
        excluded = read(base / "final-release" / candidate["freeze_sha256"] / "excluded-marker-definitions.json",
                        candidate["excluded_marker_definitions_sha256"])
        if (marker_ids & set(excluded) or Counter(item["status"] for item in excluded.values()) != {
                "model_state_rebinding_requires_owner_review": 18, "numerical_source_unavailable": 48}):
            raise ValueError("Deferred or excluded marker appears in scored values")

        counts[partition] = Counter(accounts=target)
        ordered_players = []
        common = read(publication / dependency_records["common-binding"]["path"])
        for index, (shard, _) in enumerate(common["shards"]):
            directory = state / "common" / shard
            players = pq.read_table(directory / "players.parquet",
                                    columns=["player_id", "source_event_count", "eligible_round_count"])
            keys = players["player_id"].to_pylist()
            split_rows = pq.read_table(directory / "splits.parquet", columns=["player_id", "split"]).to_pylist()
            if (len(keys) != len(set(keys)) or set(keys) & observed or keys != plan["shards"][index]
                    or [(item["player_id"], item["split"]) for item in split_rows] != [(key, partition) for key in keys]
                    or any(members.get(key) != partition for key in keys)):
                raise ValueError("Common account rows are repeated, reordered or outside their locked partition")
            observed.update(keys)
            ordered_players.extend(keys)
            counts[partition]["source_events"] += sum(players["source_event_count"].to_pylist())
            counts[partition]["eligible_rounds"] += sum(players["eligible_round_count"].to_pylist())
            for scope, filename, id_col in (("state", "sessions", "session_id"),
                                             ("transition", "session_links", "transition_id")):
                cols = ["player_id", id_col]
                expected = pq.read_table(directory / f"{filename}.parquet",
                                         columns=cols if scope == "state" else [*cols, "structurally_eligible"])
                if scope == "transition":
                    expected = expected.filter(expected["structurally_eligible"]).select(cols)
                grid = manifest["keys"][json.dumps([partition, scope], separators=(",", ":"))]
                released = pq.read_table(publication / grid["shards"][index]["path"])
                obs = set(released[id_col].to_pylist())
                if (grid["shard_order"][index] != shard or not expected.equals(released, check_metadata=True)
                        or len(obs) != released.num_rows or all_keys[scope] & obs
                        or set(released["player_id"].to_pylist()) - set(keys)):
                    raise ValueError("Observation keys differ from Common or cross partition boundaries")
                all_keys[scope].update(obs)
                counts[partition][scope] += released.num_rows
        if len(ordered_players) != target or ordered_players != common["ordered_accounts"]:
            raise ValueError("Published Common roster does not reconcile")
    if observed != set(members) or sum(row["source_events"] for row in counts.values()) != 28_518_941:
        raise ValueError("Final account or provider event totals do not reconcile")
    return {"freeze_sha256": candidate["freeze_sha256"], "partition_counts": counts, "logical_views_per_partition": 167,
            "numerical_representations": 19, "marker_columns": 234, "thresholds": 56,
            "shared_training_dependencies": len(fit_files), "sample_projection_controls_checked": projection_count}


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1] / "data/processed"
    base = root / "population"
    final = base / "final-release" / APPROVED_TRAINING_FREEZE
    index = read(final / "candidate-index.json")
    report = verify(base, root / "session_common/split-v1", index)
    atomic_json(final / "verification.json", report)
    atomic_json(final / "manifest.json", index | {"verification_sha256": digest(final / "verification.json")})
    print(json.dumps(report, sort_keys=True))
