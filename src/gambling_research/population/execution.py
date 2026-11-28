"""Population stage dependencies and resumable execution."""
from collections import Counter
from dataclasses import asdict
from time import monotonic, process_time

from .checkpoint import ResourceGuard, StageCheckpoint, atomic_json, restricted_directory
from .extract import AccountEvidence, common_shard, make_common_binding, verify_global_uniqueness
from .scope import OUTPUT, fingerprint


def prepare_scope(directory, scope, plan, identity, locked, resources, *, freeze_sha256=None):
    guard_path = directory / "resource-common.json"
    state = restricted_directory(directory / fingerprint(plan))
    evidence = AccountEvidence(OUTPUT, scope, locked, identity, plan, freeze_sha256=freeze_sha256)
    completed, checkpoints, new_keys = [], {}, []
    counts, funding, new, reused = Counter(), Counter(), Counter(), Counter()
    start = monotonic(), process_time()
    with ResourceGuard(guard_path, resources, "common_and_account_kernels", spill=state / "spill") as guard:
        for index, group in enumerate(plan["shards"]):
            shard = f"shard-{index:04d}"
            accounts = []
            for key in group:
                guard.check()
                verified, was_reused = evidence.prepare(key)
                accounts.append(verified)
                checkpoints[key] = verified
                item = verified.record["evidence"]
                target = reused if was_reused else new
                if not was_reused:
                    new_keys.append(key)
                target.update(accounts=1, source_events=item["source_events"],
                              eligible_rounds=item["eligible_rounds"])
                counts.update(item["counts"])
                counts.update({name: item[name] for name in
                               ("source_events", "eligible_rounds", "eligible_links", "financial_only_sessions")})
                funding.update(item["funding"])
            common, _ = common_shard(state / "common" / shard,
                                     {"plan": fingerprint(plan), "shard": shard, "scope": scope.sha256,
                                      "accounts": [(item.record["evidence"]["account"], item.sha256) for item in accounts]},
                                     accounts)
            completed.append(common)

        binding = make_common_binding(scope, plan, completed, locked)
        uniqueness, _ = StageCheckpoint.run(state / "uniqueness", {"common": binding.sha256},
            lambda stage: verify_global_uniqueness(stage / "identity.sqlite", checkpoints.values()))
        if uniqueness.record["evidence"]["source_event_ids"] != counts["source_events"]:
            raise ValueError("Source event inventory does not reconcile with admitted input")
        atomic_json(state / "common-binding.json", asdict(binding))
        # Keep outcome and split files private under the common checkpoint root.
        result = {"scope": scope.purpose, "status": "common_and_account_evidence_complete",
                  "plan_sha256": fingerprint(plan), "common_sha256": binding.sha256, "shards": len(completed),
                  "roster": plan["profile_roster"], "counts": dict(counts), "funding": dict(funding),
                  "newly_processed": dict(new), "reused": dict(reused),
                  "verification": uniqueness.record["evidence"],
                  "wall_seconds": monotonic() - start[0], "cpu_seconds": process_time() - start[1]}
        summary = state / "common-summary.json"
        if not summary.exists():
            atomic_json(summary, result)
        else:
            atomic_json(state / "common-last-resume.json", result)
    return state, binding, completed, checkpoints, result | {"new_keys": new_keys}


def execute(args, scope, plan, directory, identity, locked, resources):
    if args.command == "run" and args.stage == "training":
        from .training import run_training
    if scope.purpose != "pilot":
        from .parity import require_gate
        require_gate(OUTPUT, plan)
    if args.command == "verify":
        from .integration import verify_scope
        return verify_scope(directory, scope, plan, expected_sha256=args.manifest_sha256)
    prepared = prepare_scope(directory, scope, plan, identity, locked, resources)
    if args.command == "run" and args.stage == "prepare":
        return {key: value for key, value in prepared[-1].items() if key != "new_keys"}
    if args.command == "run" and scope.purpose == "pilot":
        from .parity import verify_pilot
        return verify_pilot(scope, plan, directory, resources, *prepared[:-1])
    if args.command == "run" and args.stage == "training":
        return run_training(args, scope, plan, directory, locked, resources, *prepared)
    if args.command == "profile":
        from .integration import profile_scope
        return profile_scope(args, scope, plan, directory, locked, resources, *prepared)
    raise ValueError("Parity exists only for the accepted pilot")
