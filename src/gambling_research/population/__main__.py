"""Plan, execute and verify authorized population scopes."""
import argparse
from pathlib import Path
import re

from gambling_research.features.publication import _writer_lock

from .checkpoint import ApprovedF4ResourceConfig, GIB, ResourceConfig, TrainingResourceConfig
from .plan import TRAINING, apply_native_thread_limit, execution_scope, make_plan, persist_plan
from .scope import OUTPUT, PURPOSE_SIZES, document_bytes, fingerprint, load_lock, pinned_json


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    final = commands.add_parser("finalize-training")
    final.add_argument("--plan-sha256", required=True)
    final.add_argument("--review-sha256", required=True)
    application = commands.add_parser("apply-freeze")
    application.add_argument("--freeze-sha256", required=True)
    for command in ("plan", "run", "profile", "verify"):
        sub = commands.add_parser(command)
        scopes = ("p480", "p960") if command == "profile" else (*PURPOSE_SIZES, TRAINING)
        sub.add_argument("--scope", choices=scopes, required=True)
        sub.add_argument("--config", type=Path)
        if command != "plan":
            sub.add_argument("--plan-sha256", required=True)
        if command == "run":
            sub.add_argument("--stage", choices=("prepare", "parity", "training"), required=True)
            sub.add_argument("--f4-coverage-sha256", help="Proceed with fitting under the reviewed structural coverage digest")
        if command == "verify":
            sub.add_argument("--manifest-sha256", help="Require an independently supplied release digest")
    args = parser.parse_args(argv)
    if args.command == "apply-freeze":
        from .application import apply_freeze
        from .scope import APPROVED_TRAINING_FREEZE

        if args.freeze_sha256 != APPROVED_TRAINING_FREEZE:
            parser.error("Supply the exact owner-approved Training freeze")
        with apply_native_thread_limit(), _writer_lock(OUTPUT):
            identity, locked = load_lock()
            report = apply_freeze(identity, locked, args.freeze_sha256)
        print(document_bytes(report).decode(), end="")
        return
    if args.command == "finalize-training":
        from .training import APPROVED_PLAN, APPROVED_REVIEW, finalize_approved_training

        if args.plan_sha256 != APPROVED_PLAN or args.review_sha256 != APPROVED_REVIEW:
            parser.error("Supply the owner-approved Training plan and F4 review digests")
        with apply_native_thread_limit(), _writer_lock(OUTPUT):
            identity, locked = load_lock()
            scope, _ = execution_scope(TRAINING, locked)
            directory = OUTPUT / TRAINING
            plan = pinned_json(directory / "plans" / f"{args.plan_sha256}.json", args.plan_sha256)
            resources = TrainingResourceConfig(**plan["resources"])
            f4_resources = ApprovedF4ResourceConfig(**(plan["resources"] | {
                "worker_rss_bytes": 4 * GIB, "f4_cpu_seconds": 8 * 3600, "f4_emissions": 3_000_000,
            }))
            report = finalize_approved_training(scope, plan, identity, locked, resources, f4_resources, args.review_sha256)
        print(document_bytes({"status": report["status"], "publication": report["publication"],
                              "summary": str(directory / args.plan_sha256 / "training-summary.json")}).decode(), end="")
        return
    if args.command == "run" and args.stage == "parity" and args.scope != "pilot":
        parser.error("Parity requires the exact accepted Training pilot scope")
    if args.command == "run" and ((args.stage == "training" and args.scope != TRAINING)
            or (args.f4_coverage_sha256 is not None and args.stage != "training")):
        parser.error("Training execution and structural coverage confirmation require the full Training stage")
    if args.scope == TRAINING:
        resources = TrainingResourceConfig.read(args.config or Path("config/population_training.toml"))
    else:
        resources = ResourceConfig.read(args.config)
    with apply_native_thread_limit():
        identity, locked = load_lock()
        if args.command == "verify":
            if not re.fullmatch(r"[0-9a-f]{64}", args.plan_sha256):
                raise SystemExit("Expected a pinned plan digest")
            scope, _ = execution_scope(args.scope, locked)
            directory = OUTPUT / scope.purpose
            path = directory / "plans" / f"{args.plan_sha256}.json"
            plan = pinned_json(path, args.plan_sha256)
            if plan["scope_sha256"] != scope.sha256:
                raise SystemExit("Stored plan scope differs from the authenticated roster")
            from .integration import verify_scope
            report = verify_scope(directory, scope, plan, expected_sha256=args.manifest_sha256)
            print(document_bytes(report).decode(), end="")
            return
        scope, roster, plan = make_plan(args.scope, locked, resources)
        digest = fingerprint(plan)
        if args.command != "plan" and args.plan_sha256 != digest:
            raise SystemExit("The pinned execution plan does not match the current authenticated inputs and configuration")
        directory, path = persist_plan(scope, roster, plan)
        if args.command == "plan":
            report = {"plan": str(path), "sha256": digest, "scope": scope.purpose, "roster": plan["profile_roster"],
                      "shards": len(plan["shards"])}
        else:
            from .execution import execute
            with _writer_lock(OUTPUT):
                report = execute(args, scope, plan, directory, identity, locked, resources)
            if args.command == "profile":
                report = {"status": report["status"], "scope": scope.purpose, "plan_sha256": digest,
                          "release_sha256": report["publication"]["release_sha256"],
                          "counts": report["common"]["counts"],
                          "profile_summary": str(directory / digest / "profile-summary.json")}
            if args.command == "run" and args.stage == "training":
                result = report
                report = {"status": result["status"], "scope": scope.purpose, "plan_sha256": digest,
                          "f4_coverage_sha256": result["f4_coverage_sha256"], "f4_coverage": result["f4_coverage"],
                          "counts": result["common"]["counts"],
                          "summary": str(directory / digest / ("training-summary.json" if "publication" in result
                                                                else "training-preliminary.json"))}
                if "publication" in result:
                    report["publication"] = result["publication"]
        print(document_bytes(report).decode(), end="")


if __name__ == "__main__":
    main()
