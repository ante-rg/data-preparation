"""Bounded independent check of a complete Training checkpoint, using only local artifacts."""
import argparse
from collections import Counter
import csv
from hashlib import file_digest, sha256
import io
import json
from pathlib import Path

import pyarrow.parquet as pq


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path, expected=None):
    raw = path.read_bytes()
    if expected is not None and sha256(raw).hexdigest() != expected:
        raise ValueError(f"Digest mismatch for {path.name}")
    return json.loads(raw)


def verify(root, plan_sha):
    processed = root / "data/processed"
    directory = processed / "population/full-training"
    state = directory / plan_sha
    plan = read(directory / "plans" / f"{plan_sha}.json", plan_sha)
    lock = processed / "session_common/split-v1"
    split = read(lock / "manifest.json", plan["scope"]["split_sha256"])
    if digest(lock / "splits.parquet") != split["artifacts_sha256"]["splits.parquet"]:
        raise ValueError("Locked split table digest differs")
    rows = pq.read_table(lock / "splits.parquet", columns=["player_id", "split"]).to_pylist()
    partitions = Counter(row["split"] for row in rows)
    if partitions != {"train": 7000, "validation": 1500, "internal_test": 1500}:
        raise ValueError("Split counts differ")
    ordered = [key for shard in plan["shards"] for key in shard]
    if (len(ordered) != 7000 or set(ordered) != {row["player_id"] for row in rows if row["split"] == "train"}
            or ordered != plan["scope"]["accounts"]):
        raise ValueError("Training plan is missing locked members or has duplicates")

    common = read(state / "common-summary.json")
    preliminary = read(state / "training-preliminary.json")
    roster = read(lock / "roster.json", split["artifacts_sha256"]["roster.json"])
    source = {item["player_id"]: item for item in roster["accounts"]}
    sample_indices = sorted({0, len(plan["shards"]) // 2, len(plan["shards"]) - 1})
    checks = Counter()
    for index in sample_indices:
        shard = f"shard-{index:04d}"
        evidence = state / "common" / shard
        players = pq.read_table(evidence / "players.parquet").to_pylist()
        if [row["player_id"] for row in players] != plan["shards"][index]:
            raise ValueError("Sample common shard order differs")
        record = players[-1]
        provider = source[record["player_id"]]
        history = root / "data/raw" / provider["source_package"] / provider["relative_path"]
        raw = history.read_bytes()
        if len(raw) != provider["file_size"] or sha256(raw).hexdigest() != provider["source_sha256"]:
            raise ValueError("Sample source no longer matches the lock")
        with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="") as stream:
            source_events = sum(1 for _ in csv.DictReader(stream))
        if source_events != record["source_event_count"]:
            raise ValueError("Sample admitted source-event count differs")
        checks.update(sample_accounts=1, sample_source_events=source_events)
        sessions = pq.read_table(evidence / "sessions.parquet", columns=["player_id", "session_id"])
        links = pq.read_table(evidence / "session_links.parquet",
                              columns=["player_id", "transition_id", "structurally_eligible"])
        eligible = links.filter(links["structurally_eligible"]).drop_columns(["structurally_eligible"])
        numerical = state / "numerical-base" / shard
        matrices = sorted(numerical.glob("*.states.parquet"))
        expected_matrices = {"F0", "F1-GAME", "F2-A1", "F2-A2", "F2-A3", "F2-B1", "F2-B2", "F2-B3",
                             *preliminary["f3"]["vocabulary_widths"]}
        if {path.name.removesuffix(".states.parquet") for path in matrices} != expected_matrices:
            raise ValueError("Sample numerical shard has a missing or extra representation")
        for matrix_path in matrices:
            paired = matrix_path.name.removesuffix(".states.parquet") + ".transitions.parquet"
            for expected, path in ((sessions, matrix_path), (eligible, numerical / paired)):
                if not expected.equals(pq.read_table(path, columns=expected.column_names)):
                    raise ValueError("Sample numerical matrix keys differ from common")
                checks.update(sample_numerical_tables=1)
        for alias, primary in preliminary["f3"]["aliases"].items():
            for table in ("states", "transitions", "state_coverage", "transition_coverage"):
                left, right = (pq.read_table(numerical / f"{name}.{table}.parquet") for name in (primary, alias))
                if not left.equals(right, check_metadata=True):
                    raise ValueError("Sample F3 alias values or coverage differ")
                checks.update(sample_f3_alias_tables=1)

    for name, record in preliminary["f3"]["discovery"].items():
        job = read(state / "f3-discovery" / f"{name}.json", record["sha256"])["payload"]
        eligible_mask = int(job["eligible_account_mask"], 16)
        if (job["ordered_account_keys"] != sorted(ordered)
                or [key for key, _ in job["source"]["roster"]] != ordered
                or eligible_mask.bit_length() > len(ordered)):
            raise ValueError("F3 discovery roster differs from Training")
        candidates = {(tuple(tokens), position, modifier): int(mask, 16)
                      for tokens, position, modifier, mask in job["candidate_support"]}
        for vocabulary in job["vocabularies"].values():
            for motif in vocabulary:
                position = motif["modifier_position"]
                mask = candidates[(tuple(motif["tokens"]), -1 if position is None else position, motif["modifier"] or "")]
                if (mask & ~eligible_mask or mask.bit_count() != motif["support_accounts"]
                        or eligible_mask.bit_count() != motif["eligible_discovery_accounts"]
                        or mask.bit_count() < job["support_floor"]):
                    raise ValueError("F3 frozen motif support differs from its Training account masks")
                checks.update(f3_selected_motifs=1)

    coverage_path = state / "f4-coverage/coverage.json"
    coverage = read(coverage_path, preliminary["f4_coverage_sha256"])
    for variant in coverage.values():
        for fit in variant.values():
            counts = fit["by_currency"].values()
            if (sum(row["available_accounts"] for row in counts) != fit["available_accounts"]
                    or sum(row["retained_accounts"] for row in counts) != fit["retained_accounts"]
                    or sum(row["retained_rounds"] for row in counts) != fit["totals"]["retained_rounds"]):
                raise ValueError("Structural fitting coverage does not reconcile")
            if fit["emission_limit"] != 200000 or fit["totals"]["retained_rounds"] > 200000:
                raise ValueError("The approved F4 emission cap differs")
            checks.update(f4_fit_partitions=1)

    receipt_path = state / "release-receipt.json"
    if receipt_path.exists():
        receipt = read(receipt_path)
        publication = state / "restricted-release/.current"
        manifest = read(publication / "manifest.json", receipt["release_sha256"])
        freeze = read(publication / manifest["dependencies"]["freeze"]["path"], receipt["freeze_sha256"])
        if (manifest["scope"]["partition"] != "train" or freeze["lifetime"] != "training"
                or freeze["release_eligible"] or freeze["f4_coverage_sha256"] != preliminary["f4_coverage_sha256"]):
            raise ValueError("Training candidate publication or freeze escaped its authorized scope")
        for identity, view in manifest["views"].items():
            role, _, _, _, partition = json.loads(identity)
            if partition != "train" or role not in {"features", "markers", "coverage", "history"}:
                raise ValueError("Published view has an unexpected partition or role")
            if set(view["columns"]) & {"outcome", "outcomes", "split", "recorded_activation"}:
                raise ValueError("Published view exposes restricted outcomes or split membership")
            checks.update(candidate_role_views=1)
    return {"plan_sha256": plan_sha, "split_counts": dict(partitions), "common_counts": common["counts"],
            "f4_coverage_sha256": digest(coverage_path), **checks}


def verify_candidate(root, plan_sha):
    state = root / "data/processed/population/full-training" / plan_sha
    plan = read(state.parent / "plans" / f"{plan_sha}.json", plan_sha)
    summary = read(state / "training-summary.json")
    receipt = read(state / "release-receipt.json")
    publication = state / "restricted-release/.current"
    manifest = read(publication / "manifest.json", receipt["release_sha256"])
    dependencies = manifest["dependencies"]
    for record in dependencies.values():
        if digest(publication / record["path"]) != record["sha256"]:
            raise ValueError("Published dependency digest differs")

    def dependency(name):
        record = dependencies[name]
        return read(publication / record["path"], record["sha256"])

    freeze = dependency("freeze")
    approved = dependency("training-f4-coverage")
    coverage_sha = dependencies["training-f4-coverage"]["sha256"]
    if (dependencies["freeze"]["sha256"] != receipt["freeze_sha256"] or freeze["release_eligible"]
            or freeze["lifetime"] != "training" or manifest["scope"]["partition"] != "train"
            or freeze["f4_coverage_sha256"] != coverage_sha or summary["f4_coverage_sha256"] != coverage_sha
            or freeze["fit_scope_sha256"] != approved["fit_scope_sha256"] or approved["plan_sha256"] != plan_sha
            or manifest["provenance"]["plan_sha256"] != plan_sha or approved["emission_limit"] != 3_000_000):
        raise ValueError("Candidate release, Training scope or coverage approval differs")
    locked = set(plan["scope"]["accounts"])
    common = dependency("common-binding")
    if common["ordered_accounts"] != plan["scope"]["accounts"] or len(locked) != 7000:
        raise ValueError("Candidate Common roster differs from the accepted plan")
    checked_folds = 0
    for name, outcomes in summary["f4"].items():
        seen = set()
        for index in range(1, 4):
            fold = f"fold_{index}"
            payload = read(state / "f4-fit" / name / fold / "fold.json")["payload"]
            held = set(payload["validation"]["accounts"])
            sample = payload["fit"]["sampling"]
            expected = approved["variants"][name][fold]
            if (not held or seen & held or set(sample["by_observation"]) != locked - held
                    or sample["selection_sha256"] != expected["selection_sha256"]
                    or sample["by_funding"]["MIXED"]["retained_rounds"] != 0):
                raise ValueError("F4 fold fit membership or sample differs from the approved review")
            seen.update(held)
            checked_folds += 1
        if seen != locked:
            raise ValueError("F4 evaluation folds do not cover locked Training")
        if outcomes["status"] == "frozen":
            frozen = dependency(name)
            selection = read(state / "f4-fit" / name / "selection.json")["payload"]
            sample = selection["final"]["fit"]["sampling"]
            if (frozen["selected_states"] != outcomes["selected_states"] or dependencies[name]["sha256"] != outcomes["model_sha256"]
                    or sample["selection_sha256"] != approved["variants"][name]["final"]["selection_sha256"]
                    or set(sample["by_observation"]) != locked
                    or sample["by_funding"]["MIXED"]["retained_rounds"] != 0):
                raise ValueError("Final F4 model or fit sample differs from the approved Training evidence")
        elif name in dependencies:
            raise ValueError("An inconclusive representation published a frozen dependency")

    registry = dependency("marker-registry")
    rules = registry["rules"]
    if (registry["temporary"] or registry["release_eligible"] or registry["fit_scope_sha256"] != freeze["fit_scope_sha256"]
            or registry["source_bindings"]["common"] != freeze["common_sha256"]
            or len(rules) != summary["markers"]["calibrated_rules"]
            or sum(row["usable"] for row in rules.values()) != summary["markers"]["usable_rules"]
            or any(row["fit_scope_sha256"] != freeze["fit_scope_sha256"] for row in rules.values())):
        raise ValueError("Candidate marker calibration differs from complete Training")
    required = {row["id"] for row in dependency("portfolio")["representations"] if row["family"] != "F4"}
    required.update(name for name, result in summary["f4"].items() if result["status"] == "frozen")
    feature_views = set()
    for identity, view in manifest["views"].items():
        role, family, name, scope, partition = json.loads(identity)
        if partition != "train" or role not in {"features", "markers", "coverage", "history"}:
            raise ValueError("Candidate release exposes an unexpected partition or role")
        if set(view["columns"]) & {"outcome", "outcomes", "split", "recorded_activation"}:
            raise ValueError("Candidate view exposes restricted outcomes or split membership")
        if role == "features":
            feature_views.add((name, scope))
            if name in freeze["f3_structural_aliases"]:
                projection = view["projection"]
                if json.loads(projection["source"])[2] != freeze["f3_structural_aliases"][name]:
                    raise ValueError("Published F3 projection differs from the accepted alias")
        if family == "F4" and "training-f4-coverage" not in view["dependencies"]:
            raise ValueError("An F4 view is missing its fitting coverage disclosure")
    if feature_views != {(name, scope) for name in required for scope in ("state", "transition")}:
        raise ValueError("Candidate feature views differ from the approved and successful representations")
    return {"plan_sha256": plan_sha, "release_sha256": receipt["release_sha256"],
            "freeze_sha256": receipt["freeze_sha256"], "f4_coverage_sha256": coverage_sha,
            "training_accounts": len(locked), "fit_folds": checked_folds, "feature_views": len(feature_views),
            "views": len(manifest["views"]), "dependencies": len(dependencies), "marker_rules": len(rules)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--candidate", action="store_true")
    args = parser.parse_args()
    if len(args.plan_sha256) != 64 or any(c not in "0123456789abcdef" for c in args.plan_sha256):
        parser.error("Expected the pinned execution plan digest")
    check = verify_candidate if args.candidate else verify
    print(json.dumps(check(Path(__file__).resolve().parents[1], args.plan_sha256), sort_keys=True))
