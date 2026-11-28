"""Initialize and extract a new provider-v4 Training scope in private storage."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from gambling_research.config import ValidationConfig
from gambling_research.eda.coverage import blocking_errors
from gambling_research.features.common_data import ACCOUNT_NAMESPACE, ResearchIdentity
from gambling_research.features.common_split import (
    LockedSplit, RosterAccount, allocate_splits, create_identity_key, read_identity_key, split_summary,
)
from gambling_research.features.export import package_catalog
from gambling_research.features.publication import _writer_lock, file_sha256
from gambling_research.identity import EventIdentityRegistry
from gambling_research.loader import load_file
from gambling_research.population.checkpoint import (
    ResourceGuard, StageCheckpoint, TrainingResourceConfig, atomic_json, restricted_directory,
)
from gambling_research.population.extract import (
    AccountEvidence, common_shard, make_common_binding, numerical_shard, verify_global_uniqueness,
)
from gambling_research.population.plan import (
    CONFIGS, RepresentationPlan, account_code_fingerprints, apply_native_thread_limit,
    code_fingerprints, runtime_fingerprint,
)
from gambling_research.population.scope import (
    FX_PATH, FX_SHA256, ROOT, TOPOLOGY, DatasetScope, document_bytes, fingerprint, pinned_json, roster_metadata, shards,
)
from gambling_research.validation import validate_file


PACKAGES = ("p1", "p2")
PARTITIONS = ("train", "validation", "internal_test")
PURPOSE = "fresh-training-extraction"
METADATA = ("README.md", "account_currency.csv")


def check_work_path(path):
    if path.is_symlink():
        raise ValueError("Use a private workspace directory, without a symlink alias")
    work = path.resolve()
    fresh = ROOT / "data/fresh-population"
    if ROOT.is_relative_to(work) or (work.is_relative_to(ROOT) and
                                     (work == fresh or not work.is_relative_to(fresh))):
        raise ValueError("Use a private directory outside the checkout or under data/fresh-population/<name>")
    return work


def metadata_hashes(raw):
    result = {}
    for package in PACKAGES:
        directory = raw / package
        for name in METADATA:
            path = directory / name
            if directory.is_symlink() or path.is_symlink() or not path.is_file():
                raise ValueError("Each provider package requires its own README and currency map")
            result[f"{package}/{name}"] = file_sha256(path)
    return result


def inventory(work, raw, exposure, targets, seed):
    """Validate one history at a time before the owner locks the new cohort."""
    if work.is_relative_to(raw) or raw.is_relative_to(work):
        raise ValueError("The input tree and private workspace must be disjoint")
    if targets["train"] <= 0:
        raise ValueError("Choose a nonempty Training partition")
    candidate = work / "candidate.json"
    if candidate.exists() or candidate.is_symlink():
        raise ValueError("This workspace already contains a candidate. Use a new workspace for a new corpus.")
    raw_exposure = exposure.read_bytes()
    report = json.loads(raw_exposure)
    if (not isinstance(report, dict) or set(report) != {"complete", "exposed_provider_ids"}
            or report["complete"] is not True
            or not isinstance(report["exposed_provider_ids"], list)
            or any(not isinstance(key, str) or not key.strip() for key in report["exposed_provider_ids"])):
        raise ValueError("Supply a complete, owner-reviewed prior-exposure inventory")
    secret = work / "identity.key"
    if not secret.exists():
        create_identity_key(secret)
    identity = ResearchIdentity(read_identity_key(secret))
    metadata = metadata_hashes(raw)
    if any(path.parent != raw / package for package in PACKAGES
           for path in (raw / package).rglob("account_currency.csv")):
        raise ValueError("Use one currency map at the root of each provider package")
    _, catalog = package_catalog(raw, PACKAGES)
    validation_sha = file_sha256(CONFIGS[0])
    validation = ValidationConfig.load(CONFIGS[0])
    roster = []
    with TemporaryDirectory(dir=work) as scratch, EventIdentityRegistry(Path(scratch) / "events.sqlite") as keys:
        for (package, provider_id), mapped in sorted(catalog.items()):
            path, relative = mapped["path"], mapped["file"]
            if (len(Path(relative).parts) != 3 or Path(relative).parts[0] != "csv"
                    or path.name not in {f"{provider_id}.csv", f"{provider_id}SE.csv"}):
                raise ValueError("Expected provider-v4 paths csv/<NetID>/<UserID>[SE].csv")
            size = path.stat().st_size
            source = load_file(path)
            validation_report = validate_file(source, validation)
            if (blocking_errors(validation_report) or validation_report.get("player_ids") != [provider_id]
                    or size != path.stat().st_size):
                raise ValueError("A history failed provider-v4 admission")
            name = f"{package}/{relative}"
            keys.add_account(provider_id, name)
            keys.add_events(name, zip(source.raw.event_id, source.record_numbers, strict=True))
            roster.append(RosterAccount(
                identity.player_id(ACCOUNT_NAMESPACE, provider_id), package, provider_id, relative,
                mapped["currency"], "known", source.sha256,
                validation_report["event_types"].get("selfexclusevOn", 0) > 0, size,
            ))
    if metadata_hashes(raw) != metadata or file_sha256(CONFIGS[0]) != validation_sha:
        raise ValueError("Provider metadata or validation policy changed during intake")
    research_keys = {account.provider_id: account.player_id for account in roster}
    try:
        exposed = sorted({research_keys[key] for key in report["exposed_provider_ids"]})
    except KeyError:
        raise ValueError("Exposure inventory includes an account outside the new corpus") from None
    rows = allocate_splits(roster, exposed, targets=targets, seed=seed)
    source_records = [(a.source_package, a.relative_path, a.file_size, a.source_sha256) for a in roster]
    dataset = fingerprint({"provider": "provider-v4", "metadata": metadata, "sources": source_records})
    contents = {"version": 1, "dataset_fingerprint": dataset, "raw_root": str(raw), "metadata": metadata,
                "validation_sha256": validation_sha, "identity_key_fingerprint": identity.key_fingerprint,
                "exposure_sha256": sha256(raw_exposure).hexdigest(), "exposed_accounts": exposed,
                "targets": targets, "seed": seed,
                "accounts": [asdict(account) for account in roster], "split_sha256": fingerprint(rows)}
    atomic_json(candidate, contents)
    return {"candidate_sha256": file_sha256(candidate), "dataset_fingerprint": dataset,
            "counts": split_summary(roster, rows)["counts"]}


def build_plan(work, approved, resources):
    candidate = pinned_json(work / "candidate.json", approved)
    raw = Path(candidate["raw_root"])
    if (candidate["version"] != 1 or metadata_hashes(raw) != candidate["metadata"]
            or file_sha256(CONFIGS[0]) != candidate["validation_sha256"] or file_sha256(FX_PATH) != FX_SHA256):
        raise ValueError("Provider metadata or workspace policy differs from the approved intake")
    identity = ResearchIdentity(read_identity_key(work / "identity.key"))
    if identity.key_fingerprint != candidate["identity_key_fingerprint"]:
        raise ValueError("Intake identity key has changed")
    roster = [RosterAccount(**row) for row in candidate["accounts"]]
    rows = allocate_splits(roster, candidate["exposed_accounts"], targets=candidate["targets"], seed=candidate["seed"])
    if fingerprint(rows) != candidate["split_sha256"]:
        raise ValueError("Whole-account split differs from the approved intake")
    train = tuple(row["player_id"] for row in rows if row["split"] == "train")
    split_sha = fingerprint({"intake": approved, "assignments": candidate["split_sha256"]})
    locked = LockedSplit({row["player_id"]: row for row in rows}, {a.player_id: a for a in roster},
                         {"dataset_fingerprint": candidate["dataset_fingerprint"]}, split_sha)
    scope = DatasetScope(
        candidate["dataset_fingerprint"], "provider-v4",
        tuple((package, candidate["metadata"][f"{package}/README.md"]) for package in PACKAGES),
        tuple((package, str(raw / package)) for package in PACKAGES), train, split_sha, "train", PURPOSE,
        str(work / "runs"), ACCOUNT_NAMESPACE, FX_SHA256, TOPOLOGY,
    )
    code = code_fingerprints() | {"audit/fresh_population.py": file_sha256(Path(__file__))}
    runtime = runtime_fingerprint()
    inputs = {"intake": approved, "dataset": scope.dataset, "split_sha256": scope.split_sha256,
              "scope_sha256": scope.sha256, "code_sha256": fingerprint(account_code_fingerprints(code)),
              "configs": {path.name: file_sha256(path) for path in CONFIGS}, "runtime_sha256": fingerprint(runtime)}
    plan = {"version": 1, "intake_sha256": approved, "scope": asdict(scope), "account_inputs": inputs,
            "code": code, "runtime": runtime, "resources": asdict(resources),
            "portfolio_sha256": RepresentationPlan.approved().sha256, "shards": shards(train, resources.shard_accounts),
            "roster": roster_metadata(scope, locked, ())}
    return scope, locked, identity, plan


def extract(work, scope, locked, identity, plan, resources):
    plan_sha = fingerprint(plan)
    run = restricted_directory(Path(scope.output_root) / plan_sha)
    evidence = AccountEvidence(work, scope, locked, identity, plan)
    common, numerical, accounts = [], [], []
    receipt = run / "receipt.json"
    with ResourceGuard(run / "resources.json", resources, PURPOSE, spill=run / "spill") as guard:
        for index, members in enumerate(plan["shards"]):
            shard = f"shard-{index:04d}"
            group = []
            for key in members:
                guard.check()
                checkpoint, _ = evidence.prepare(key)
                group.append(checkpoint)
            accounts.extend(group)
            shared, _ = common_shard(run / "common" / shard, {
                "plan": plan_sha, "shard": shard, "scope": scope.sha256,
                "accounts": [(key, item.sha256) for key, item in zip(members, group, strict=True)],
            }, group)
            common.append(shared)
            batch, _ = numerical_shard(run / "numerical" / shard, {
                "plan": plan_sha, "common_shard": shared.sha256, "learned_dependencies": {},
            }, shared, group, {}, {})
            numerical.append(batch)
        binding = make_common_binding(scope, plan, common, locked)
        uniqueness, _ = StageCheckpoint.run(run / "uniqueness", {"common": binding.sha256},
            lambda stage: verify_global_uniqueness(stage / "identity.sqlite", accounts))
        if uniqueness.record["evidence"]["source_event_ids"] != sum(a.record["evidence"]["source_events"] for a in accounts):
            raise ValueError("Source event inventory does not reconcile with admitted Training input")
        result = {"status": "training_prepared", "plan_sha256": plan_sha, "common_binding": asdict(binding),
                  "numerical": {item.directory.name: item.sha256 for item in numerical}, "uniqueness": uniqueness.sha256,
                  "account_evidence": [[item.directory.name, item.sha256] for item in accounts],
                  "counts": {name: sum(shard.record["evidence"]["key_rows"][name] for shard in common)
                             for name in common[0].record["evidence"]["key_rows"]}}
        if receipt.exists():
            pinned_json(receipt, fingerprint(result))
        else:
            atomic_json(receipt, result)
    return {"plan_sha256": plan_sha, "receipt_sha256": file_sha256(receipt), "run": str(run), "counts": result["counts"]}


def verify(work, plan_sha, receipt_sha):
    plan = pinned_json(work / "plans" / f"{plan_sha}.json", plan_sha)
    run = work / "runs" / plan_sha
    result = pinned_json(run / "receipt.json", receipt_sha)
    shared = result["common_binding"]["shards"]
    accounts = result["account_evidence"]
    expected = [f"shard-{index:04d}" for index in range(len(plan["shards"]))]
    if (result["plan_sha256"] != plan_sha or [name for name, _ in shared] != expected
            or set(result["numerical"]) != set(expected)
            or [key for key, _ in accounts] != [key for shard in plan["shards"] for key in shard]):
        raise ValueError("Receipt does not cover the pinned plan's shard inventory")
    evidence_root = work / "account-evidence" / fingerprint(plan["account_inputs"])
    for key, digest in accounts:
        StageCheckpoint.open(evidence_root / key, expected_sha256=digest)
    for (name, digest), members in zip(shared, plan["shards"], strict=True):
        common = StageCheckpoint.open(run / "common" / name, expected_sha256=digest)
        batch = StageCheckpoint.open(run / "numerical" / name, expected_sha256=result["numerical"][name])
        if (common.record["evidence"]["accounts"] != members
                or batch.record["evidence"]["common_checkpoint_sha256"] != common.sha256):
            raise ValueError("Numerical checkpoint differs from the pinned Common shard")
    StageCheckpoint.open(run / "uniqueness", expected_sha256=result["uniqueness"])
    return {"status": "verified", "shards": len(shared), "counts": result["counts"]}


def digest(value):
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise argparse.ArgumentTypeError("Expected a SHA-256 digest")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True, help="Private workspace for one corpus")
    commands = parser.add_subparsers(dest="command", required=True)
    intake = commands.add_parser("inventory")
    intake.add_argument("--raw-root", type=Path, required=True)
    intake.add_argument("--exposure", type=Path, required=True)
    intake.add_argument("--seed", default="provider-v4-fresh-split-v1")
    for partition in PARTITIONS:
        intake.add_argument("--" + partition.replace("_", "-"), type=int, required=True)
    planning = commands.add_parser("plan")
    planning.add_argument("--approval-sha256", type=digest, required=True)
    planning.add_argument("--config", type=Path, default=ROOT / "config/population_training.toml")
    for command in ("run", "verify"):
        sub = commands.add_parser(command)
        sub.add_argument("--plan-sha256", type=digest, required=True)
        if command == "verify":
            sub.add_argument("--receipt-sha256", type=digest, required=True)
    args = parser.parse_args()
    work = check_work_path(args.work)
    if args.command == "verify":
        result = verify(work, args.plan_sha256, args.receipt_sha256)
    else:
        if args.command == "inventory":
            raw = args.raw_root.resolve(strict=True)
            if work.is_relative_to(raw) or raw.is_relative_to(work):
                parser.error("The input tree and private workspace must be disjoint")
        with apply_native_thread_limit(), _writer_lock(restricted_directory(work)):
            if args.command == "inventory":
                result = inventory(work, raw, args.exposure, {p: getattr(args, p) for p in PARTITIONS}, args.seed)
            elif args.command == "plan":
                *_, plan = build_plan(work, args.approval_sha256, TrainingResourceConfig.read(args.config))
                plan_sha = fingerprint(plan)
                path = restricted_directory(work / "plans") / f"{plan_sha}.json"
                if path.exists():
                    pinned_json(path, plan_sha)
                else:
                    atomic_json(path, plan)
                result = {"plan_sha256": plan_sha, "training_accounts": plan["roster"]["accounts"]}
            else:
                stored = pinned_json(work / "plans" / f"{args.plan_sha256}.json", args.plan_sha256)
                resources = TrainingResourceConfig(**stored["resources"])
                scope, locked, identity, current = build_plan(work, stored["intake_sha256"], resources)
                if fingerprint(current) != args.plan_sha256:
                    raise ValueError("Current source, scope or runtime differs from the approved fresh plan")
                result = extract(work, scope, locked, identity, stored, resources)
    print(document_bytes(result).decode(), end="")


if __name__ == "__main__":
    main()
