"""Build the complete retrospective Training candidate from authenticated checkpoints."""
from dataclasses import asdict
import json
from pathlib import Path

from gambling_research.features.publication import file_sha256
from gambling_research.features import f4_sampling

from . import f3, f4
from .checkpoint import ResourceGuard, StageCheckpoint, atomic_json, restricted_directory
from .extract import AccountEvidence, _score_bound, common_tables, numerical_shard, strata
from .integration import _f3_sensitivity, verify_scope
from .plan import code_fingerprints, runtime_fingerprint
from .profile_markers import profile_markers
from .publish import profile_release
from .scope import CommonBinding, OUTPUT, TrainingFitScope, fingerprint, pinned_json


APPROVED_PLAN = "cfaafea0d38b3258984974455b4bd0a76cad5a8c97179fbb0f532ba80735b77d"
APPROVED_REVIEW = "c000b6476c11acb293556ab76d722929d077299cc906714ca960e181f1386a05"


def structural_coverage(fit, load_emissions, guard, output, binding):
    """Measure the exact sampler on every grouped fit and the final refit."""
    accounts, folds = f4._fit_metadata(fit, load_emissions, lambda key: load_emissions(key, metadata_only=True))
    partitions = {f"fold_{index}": set(keys) for index, keys in enumerate(folds, 1)}
    partitions["final"] = set()
    result = {}
    for variant, (policy, monetary) in f4.POLICIES.items():
        result[variant] = {}
        for name, held in partitions.items():
            owners = tuple(account for account in accounts if account.key not in held)
            def measure(stage):
                refs = f4.emissions.fit_references(owners, monetary)
                available, identities, _ = f4._scan(owners, load_emissions, refs, policy, monetary, guard)
                limit = f4.f4_data.EMISSION_LIMIT
                selected = f4_sampling._select(available, identities, limit)
                sampled = f4_sampling._sampling_summary(
                    available, {account.key: account.currency for account in owners}, identities, selected, limit,
                )
                by_account = sampled.pop("by_observation")
                for currency, counts in sampled["by_currency"].items():
                    rows = [by_account[account.key] for account in owners if account.currency == currency]
                    counts.update(available_accounts=sum(row["available_sequences"] > 0 for row in rows),
                                  retained_accounts=sum(row["retained_sequences"] > 0 for row in rows))
                return sampled | {"fitting_accounts": len(owners), "held_accounts": len(held),
                                  "reference_support": f4.emissions.reference_support(owners, monetary)}

            checkpoint, _ = StageCheckpoint.run(output / variant / name, binding | {
                "variant": variant, "fold": name, "fitting_roster_sha256": fingerprint([item.key for item in owners]),
            }, measure)
            result[variant][name] = checkpoint.record["evidence"]
    return result


def _coverage_checkpoint(state, directory, resources, stage_binding, fit, load_emissions):
    with ResourceGuard(directory / "resource-f4-coverage.json", resources, "f4_structural_coverage") as guard:
        def measure(stage):
            report = structural_coverage(fit, load_emissions, guard.check, state / "f4-coverage-parts", stage_binding)
            atomic_json(stage / "coverage.json", report)
            return {"fit_scope_sha256": fit.sha256}

        checkpoint, _ = StageCheckpoint.run(state / "f4-coverage", stage_binding, measure)
    digest = checkpoint.record["files"]["coverage.json"]
    return digest, pinned_json(checkpoint.directory / "coverage.json", digest)


def _fit_models(state, directory, resources, binding, fit, load, coverage, *, approved=False):
    models, paths, results = {}, {}, {}

    def metadata(key):
        return load(key, metadata_only=True)

    _, folds = f4._fit_metadata(fit, load, metadata)
    with ResourceGuard(directory / "resource-f4-fit.json", resources, "f4", spill=state / "f4-fit") as guard:
        for variant in f4.POLICIES:
            output = state / "f4-fit" / variant
            result = f4.fit(variant, fit, load, output=output, binding=binding, guard=guard.check,
                            load_metadata=metadata, approved_samples=coverage[variant] if approved else None)
            for index in range(1, 4):
                name = f"fold_{index}"
                path = output / name / "fold.json"
                if not path.is_file():
                    raise ValueError("F4 scientific selection is missing a grouped-fold checkpoint")
                fold = f4.fitting._checkpoint(path, {
                    "run": binding, "fit_scope_sha256": fit.sha256, "variant": variant,
                    "folds": folds,
                    "lifetime": "training",
                }, lambda: None)
                if fold["fit"]["sampling"]["selection_sha256"] != coverage[variant][name]["selection_sha256"]:
                    raise ValueError("F4 fitting sample differs from structural preflight")
            results[variant] = {"status": result["status"], "selection": result["scientific_selection"]}
            if "final" in result:
                final = result["final"]
                if final["fit"]["sampling"]["selection_sha256"] != coverage[variant]["final"]["selection_sha256"]:
                    raise ValueError("F4 final sample differs from structural preflight")
                results[variant]["final_reason"] = final["reason"]
                if result["status"] == "frozen":
                    paths[variant] = output / "final" / "frozen_models.json"
                    models[variant] = f4.read_frozen(paths[variant], final["frozen_sha256"], variant, fit_scope=fit)
                    results[variant].update(selected_states=models[variant].states, model_sha256=models[variant].sha256)
            print(f"{variant} scientific selection and any final refit: {result['status']}", flush=True)
    return models, paths, results


def _add_f4(path, binding, base, common, accounts, models):
    if not models:
        return base

    def write(stage):
        for name in base.record["files"]:
            (stage / name).hardlink_to(base.directory / name)
        _score_bound(stage, common_tables(common.directory), accounts, {}, models)
        return base.record["evidence"]

    checkpoint, _ = StageCheckpoint.run(path, binding | {"base": base.sha256}, write)
    return checkpoint


def run_training(args, scope, plan, directory, locked, resources, state, binding, common, accounts, common_report):
    summary_path = state / "training-summary.json"
    if summary_path.exists() and (state / "release-receipt.json").exists():
        verify_scope(directory, scope, plan)
        return json.loads(summary_path.read_bytes())

    fit = TrainingFitScope.from_scope(scope, locked)
    bands = strata(locked)
    roster = [(key, bands[key]) for key in scope.accounts]
    stage_binding = {"plan": fingerprint(plan), "common": binding.sha256, "fit_scope": fit.sha256}

    def load_emissions(key, *, metadata_only=False):
        return f4.read_account(accounts[key].directory / "f4_emissions.json.gz", metadata_only=metadata_only)

    def load_tokens(key):
        return f3.read_tokens(accounts[key].directory / "f3_tokens.json.gz")

    coverage_sha, coverage = _coverage_checkpoint(state, directory, resources, stage_binding, fit, load_emissions)
    if args.f4_coverage_sha256 is not None and args.f4_coverage_sha256 != coverage_sha:
        raise PermissionError("The supplied review digest does not match the complete Training F4 structural coverage")
    print(f"F4 structural coverage checkpoint {coverage_sha}", flush=True)

    f3_output = restricted_directory(state / "f3-discovery")
    with ResourceGuard(directory / "resource-f3.json", resources, "f3_training", spill=f3_output) as guard:
        vocab, discovery = f3.discover(roster, load_tokens, fit_scope=fit, output=f3_output, binding=stage_binding,
                                      guard=guard.check, wall_seconds=resources.f3_wall_seconds,
                                      rss_bytes=resources.worker_rss_bytes)
    print("F3 Training discovery complete", flush=True)

    numerical = []
    model_inputs = stage_binding | {"f4_coverage_sha256": coverage_sha}
    with ResourceGuard(directory / "resource-numerical.json", resources, "training_numerical") as guard:
        for shard in common:
            guard.check()
            group = shard.record["evidence"]["accounts"]
            checkpoint, _ = numerical_shard(state / "numerical-base" / shard.directory.name,
                stage_binding | {"common_shard": shard.sha256,
                                 "vocabularies": {name: frozen.sha256 for name, frozen in vocab.items()}},
                shard, [accounts[key] for key in group], vocab, {})
            numerical.append(checkpoint)

        def check_sensitivity(stage):
            return _f3_sensitivity(vocab, accounts, numerical, guard)

        sensitivity, _ = StageCheckpoint.run(state / "f3-sensitivity",
            stage_binding | {"numerical": [checkpoint.sha256 for checkpoint in numerical]}, check_sensitivity)
    sensitivity_report = sensitivity.record["evidence"]
    aliases = {f"{name}-S": name for name, record in sensitivity_report.items()
               if record["classification"] == "exact_structural_scoring_equivalence"
               and record["equal_scoring_within_profile"]}
    f3_summary = {"discovery": discovery, "sensitivity": sensitivity_report, "aliases": aliases,
                  "vocabulary_widths": {name: len(item.vocabulary) for name, item in vocab.items()}}
    result = {"status": "f4_coverage_review_required", "scope": scope.purpose, "plan_sha256": fingerprint(plan),
              "common": {key: value for key, value in common_report.items() if key != "new_keys"},
              "f3": f3_summary, "f4_coverage_sha256": coverage_sha, "f4_coverage": str(state / "f4-coverage/coverage.json")}
    atomic_json(state / "training-preliminary.json", result)
    if args.f4_coverage_sha256 is None:
        return result

    return finish_training(scope, plan, directory, resources, state, binding, common, accounts, numerical,
                           fit, roster, vocab, aliases, load_emissions, coverage, model_inputs, result)


def finish_training(scope, plan, directory, resources, state, binding, common, accounts, numerical,
                    fit, roster, vocab, aliases, load_emissions, coverage, model_inputs, result, *,
                    approved_f4_resources=None, coverage_path=None):
    models, model_paths, f4_summary = _fit_models(
        state, directory, approved_f4_resources or resources, model_inputs, fit, load_emissions, coverage,
        approved=approved_f4_resources is not None,
    )
    with ResourceGuard(directory / "resource-f4-scoring.json", resources, "training_f4_scoring") as guard:
        complete = []
        for shard, base in zip(common, numerical, strict=True):
            guard.check()
            members = [accounts[key] for key in shard.record["evidence"]["accounts"]]
            complete.append(_add_f4(state / "numerical" / shard.directory.name,
                model_inputs | {"models": {name: model.sha256 for name, model in models.items()}},
                base, shard, members, models))
    marker_root = restricted_directory(state / "markers")
    with ResourceGuard(directory / "resource-markers.json", resources, "training_markers", spill=marker_root / "spill") as guard:
        marker_result = profile_markers(marker_root, binding, fit, roster, common, complete, vocab, guard, models=models)
    with ResourceGuard(directory / "resource-publication.json", resources, "training_candidate_publication") as guard:
        publication = profile_release(state, scope, plan, binding, common, complete, accounts, vocab, models,
                                      marker_result, guard, model_paths=model_paths, aliases=aliases,
                                      fit_scope=fit, coverage_sha256=result["f4_coverage_sha256"], coverage_path=coverage_path)
    result.update(status="verified_training_candidate", f4=f4_summary, markers=marker_result[-1],
                  publication=publication)
    atomic_json(state / "training-summary.json", result)
    return result


def finalize_approved_training(scope, plan, identity, locked, resources, f4_resources, review_sha):
    """Continue the owner-approved plan from completed Common and F0–F3 evidence."""
    if fingerprint(plan) != APPROVED_PLAN or review_sha != APPROVED_REVIEW:
        raise PermissionError("The 3M F4 approval binds one accepted Training plan and review")
    directory = OUTPUT / scope.purpose
    state = directory / APPROVED_PLAN
    fit = TrainingFitScope.from_scope(scope, locked)
    review = pinned_json(OUTPUT / "training-logs/f4-cap-review.json", review_sha)
    if (review["plan_sha256"] != APPROVED_PLAN or review["fit_scope_sha256"] != fit.sha256
            or review["sampling_sha256"] != file_sha256(Path(f4_sampling.__file__))
            or runtime_fingerprint() != plan["runtime"]):
        raise PermissionError("Training scope, sampler or runtime differs from the accepted review")
    coverage = review["caps"][str(f4_resources.f4_emissions)]["variants"]
    model_code = {path: sha for path, sha in code_fingerprints().items()
                  if "/features/f4_" in path or path.endswith("/population/f4.py")}
    approved_coverage = {"review_sha256": review_sha, "plan_sha256": APPROVED_PLAN,
                         "fit_scope_sha256": fit.sha256, "emission_limit": f4_resources.f4_emissions,
                         "resources": asdict(f4_resources), "fitting_code": model_code,
                         "limitations": {"MIXED": "zero fitting support in every fit; inference is unvalidated",
                                         "native_references": "F4-A1 has no eligible KZT or UAH final fragments; TRY is also unavailable in fold 1",
                                         "fold_3_TRY_REAL": "zero retained fragments in all three variants"},
                         "variants": coverage}
    coverage_sha = fingerprint(approved_coverage)
    coverage_path = state / "approved-f4-coverage.json"
    if coverage_path.exists():
        pinned_json(coverage_path, coverage_sha)
    else:
        atomic_json(coverage_path, approved_coverage)
    summary_path = state / "training-summary.json"
    if summary_path.exists():
        result = json.loads(summary_path.read_bytes())
        if result["f4_coverage_sha256"] != coverage_sha:
            raise ValueError("Existing Training summary uses different F4 coverage")
        verify_scope(directory, scope, plan, expected_sha256=result["publication"]["release_sha256"])
        return result

    result = json.loads((state / "training-preliminary.json").read_bytes())
    if result["plan_sha256"] != APPROVED_PLAN or result["common"]["counts"]["players"] != len(scope.accounts):
        raise ValueError("Completed Training summary differs from the approved plan")
    binding = CommonBinding(**pinned_json(state / "common-binding.json", result["common"]["common_sha256"]))
    if binding.scope_sha256 != scope.sha256 or tuple(binding.ordered_accounts) != scope.accounts:
        raise ValueError("Common binding differs from locked Training")
    stage = {"plan": APPROVED_PLAN, "common": binding.sha256, "fit_scope": fit.sha256}
    vocab = {}
    for name, policy in f3.POLICIES.items():
        job = f"{policy.tokens}-{policy.matching}"
        discovery = result["f3"]["discovery"][job]
        vocab[name] = f3.read_freeze(state / "f3-discovery" / f"{job}.json", discovery["sha256"], name, fit_scope=fit)
    vocab_shas = {name: value.sha256 for name, value in vocab.items()}
    evidence = AccountEvidence(OUTPUT, scope, locked, identity, plan)
    common, numerical, accounts = [], [], {}
    for (shard, digest), members in zip(binding.shards, plan["shards"], strict=True):
        members_evidence = [(key, evidence.read(key)) for key in members]
        accounts.update(members_evidence)
        checkpoint = StageCheckpoint.open(state / "common" / shard, {
            "plan": APPROVED_PLAN, "shard": shard, "scope": scope.sha256,
            "accounts": [(key, artifact.sha256) for key, artifact in members_evidence],
        }, expected_sha256=digest)
        common.append(checkpoint)
        numerical.append(StageCheckpoint.open(state / "numerical-base" / shard, stage | {
            "common_shard": digest, "vocabularies": vocab_shas,
        }))
    sensitivity = StageCheckpoint.open(state / "f3-sensitivity", stage | {
        "numerical": [artifact.sha256 for artifact in numerical],
    }).record["evidence"]
    aliases = {f"{name}-S": name for name, row in sensitivity.items()
               if row["classification"] == "exact_structural_scoring_equivalence" and row["equal_scoring_within_profile"]}
    if aliases != result["f3"]["aliases"] or tuple(accounts) != scope.accounts:
        raise ValueError("Completed sensitivity or numerical roster evidence differs")

    def load_emissions(key, *, metadata_only=False):
        return f4.read_account(accounts[key].directory / "f4_emissions.json.gz", metadata_only=metadata_only)

    result.update(f4_coverage_sha256=coverage_sha, f4_coverage=str(coverage_path))
    roster = [(key, evidence.strata[key]) for key in scope.accounts]
    print("Authenticated completed Training Common and F0–F3 checkpoints", flush=True)
    return finish_training(scope, plan, directory, resources, state, binding, common, accounts, numerical, fit,
                           roster, vocab, aliases, load_emissions, coverage, stage | {"f4_coverage_sha256": coverage_sha},
                           result, approved_f4_resources=f4_resources, coverage_path=coverage_path)
