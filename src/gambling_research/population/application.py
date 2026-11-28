"""Apply the approved Training dependencies to the two exact locked holdouts."""
from collections import Counter
from dataclasses import asdict, replace
import json

from gambling_research.features.publication import file_sha256

from . import f3, f4, markers
from .checkpoint import ResourceGuard, StageCheckpoint, TrainingResourceConfig, atomic_json, restricted_directory
from .execution import prepare_scope
from .extract import numerical_shard, write_table
from .plan import (CONFIGS, account_code_fingerprints, code_fingerprints, execution_scope,
                   persist_plan, runtime_fingerprint)
from .profile_markers import _analysis_inputs, scoped_marker_dictionary
from .publish import check_application_contract, profile_release
from .release import ReleaseAccess, open_release
from .scope import (APPROVED_APPLICATION, APPROVED_TRAINING_FREEZE, APPROVED_TRAINING_RELEASE, OUTPUT,
                    TrainingFitScope, fingerprint, pinned_json, prove_membership, roster_metadata, shards)
from .training import APPROVED_PLAN


def _training_inputs(locked, freeze_sha):
    if freeze_sha != APPROVED_TRAINING_FREEZE:
        raise PermissionError("Held-out admission requires the exact owner-approved Training freeze")
    scope, _ = execution_scope("full-training", locked)
    directory = OUTPUT / scope.purpose
    plan = pinned_json(directory / "plans" / f"{APPROVED_PLAN}.json", APPROVED_PLAN)
    if (scope.sha256 != plan["scope_sha256"] or runtime_fingerprint() != plan["runtime"]
            or {path.name: file_sha256(path) for path in CONFIGS} != plan["account_inputs"]["configs"]):
        raise ValueError("Current provider, configuration or runtime differs from approved Training")
    state = directory / APPROVED_PLAN
    access = ReleaseAccess(scope.dataset, "train", scope.purpose, scope.roster_sha256, freeze_sha)
    training = open_release(state / "restricted-release", expected_sha256=APPROVED_TRAINING_RELEASE, access_scope=access)
    records = training._manifest["dependencies"]
    training._dependencies(records)
    paths = {name: training.directory / record["path"] for name, record in records.items()
             if name not in {"common-binding", "f2-cache-inventory"}}
    freeze = pinned_json(paths["freeze"], freeze_sha)
    fit = TrainingFitScope.from_scope(scope, locked)
    if freeze["fit_scope_sha256"] != fit.sha256 or freeze["roster_sha256"] != scope.roster_sha256:
        raise ValueError("Frozen dependencies differ from their Training fit scope")

    vocab, models = {}, {}
    for name, policy in f3.POLICIES.items():
        row = pinned_json(paths[name], freeze["learned_artifacts_sha256"][name])
        vocab[name] = f3.FrozenVocabulary.bind(name, row["vocabulary"], row["scoped_discovery_sha256"], row["lifetime"])
        if (row["representation"] != name or row["lifetime"] != "training" or row["ordered_vocabulary_sha256"] != vocab[name].sha256
                or freeze["f3"][name] != vocab[name].sha256 or row["matching"] != policy.matching or row["token_policy"] != policy.tokens):
            raise ValueError("Frozen F3 scoring identity differs from Training")
    for name in f4.POLICIES:
        models[name] = f4.read_frozen(paths[name], freeze["f4"][name]["sha256"], name, fit_scope=fit)
    registry_path = paths["marker-registry"]
    registry = pinned_json(registry_path, freeze["marker_registry_sha256"])
    if registry["fit_scope_sha256"] != fit.sha256 or registry["temporary"] or len(registry["rules"]) != 56:
        raise ValueError("Frozen thresholds must be the exact Training rules")
    expected = {}
    for view_id, view in training._manifest["views"].items():
        if json.loads(view_id)[0] == "markers":
            if expected.keys() & view["dictionary"].keys():
                raise ValueError("Training marker identities are duplicated")
            expected.update(view["dictionary"])
    catalog = markers.load_pilot_catalog()
    summary = json.loads((state / "training-summary.json").read_bytes())
    unresolved = {row["marker_id"]: row for row in summary["markers"]["unresolved"]}
    statuses = Counter(row["status"] for row in unresolved.values())
    if (len(expected) != 234 or set(catalog.entries) - expected.keys() != unresolved.keys()
            or statuses != {"model_state_rebinding_requires_owner_review": 18, "numerical_source_unavailable": 48}):
        raise ValueError("Deferred and excluded marker inventory differs from the approved Training candidate")
    excluded = {name: {"definition": catalog.entries[name], **row} for name, row in unresolved.items()}
    catalog = replace(catalog, entries={name: row for name, row in catalog.entries.items() if name in expected})
    frozen_registry = markers.FrozenMarkerRegistry(registry_path.read_bytes(), freeze["marker_registry_sha256"])
    return scope, plan, training, freeze, paths, fit, vocab, models, catalog, expected, excluded, registry, frozen_registry


def _score_frozen_markers(root, common, numerical, vocab, models, catalog, expected, registry, frozen, guard):
    source_bindings = registry["source_bindings"]
    numerical_sha = fingerprint([item.sha256 for item in numerical])
    scored = []
    for shared, features in zip(common, numerical, strict=True):
        guard.check()

        def score(stage):
            inputs, learned = _analysis_inputs(shared, features, vocab, numerical_sha, models=models)
            described = markers.describe_markers(inputs, catalog, learned_sources=learned)
            resolved = {name: evidence.definition for name, evidence in described.descriptors.items()
                        if evidence.definition["family"] in {"F3", "F4"}}
            dictionary = scoped_marker_dictionary(catalog.entries | resolved, registry["rules"], frozen.sha256)
            if described.unresolved or fingerprint(dictionary) != fingerprint(expected):
                raise ValueError("Frozen holdout marker identities differ from the Training dictionary")
            values, resources = markers.score_markers(inputs, described, catalog, frozen,
                expected_sha256=frozen.sha256, source_bindings=source_bindings)
            grids = {}
            for grid, (scores, coverage) in values.items():
                identifier = fingerprint(grid)
                write_table(stage / f"{identifier}.markers.parquet", scores)
                write_table(stage / f"{identifier}.coverage.parquet", coverage)
                grids[grid] = {"columns": scores.column_names, "rows": scores.num_rows}
            return {"grids": grids, "resources": resources}

        shard, _ = StageCheckpoint.run(root / features.directory.name, {
            "numerical": numerical_sha, "common_shard": shared.sha256, "numerical_shard": features.sha256,
            "freeze": APPROVED_TRAINING_FREEZE, "dictionary": fingerprint(expected),
        }, score)
        scored.append(shard)
    return scored


def apply_freeze(identity, locked, freeze_sha):
    inputs = _training_inputs(locked, freeze_sha)
    base_scope, base_plan, training, freeze, paths, fit, vocab, models, catalog, expected, excluded, registry, frozen = inputs
    resources = TrainingResourceConfig(**base_plan["resources"])
    final = restricted_directory(OUTPUT / "final-release" / freeze_sha)
    approval = final / "training-freeze-approval.json"
    exclusions = final / "excluded-marker-definitions.json"
    for path, value in ((approval, APPROVED_APPLICATION), (exclusions, excluded)):
        if path.exists():
            pinned_json(path, fingerprint(value))
        else:
            atomic_json(path, value)
    paths["training-freeze-approval"] = approval
    code = code_fingerprints()
    learned = {name: file_sha256(path) for name, path in paths.items()}
    partitions = {"train": {"accounts": len(base_scope.accounts), "plan_sha256": APPROVED_PLAN,
                            "release": str(training.directory.parent.parent.relative_to(OUTPUT)),
                            "manifest_sha256": APPROVED_TRAINING_RELEASE}}
    for partition, size in APPROVED_APPLICATION["partitions"].items():
        members = tuple(sorted(key for key, row in locked.rows.items() if row["split"] == partition))
        if len(members) != size:
            raise PermissionError("Holdout roster differs from the exact approved locked partition")
        scope = replace(base_scope, accounts=members, partition=partition, purpose="frozen-application",
                        output_root=str(OUTPUT / partition))
        prove_membership(scope, locked)
        roster = {"purpose": scope.purpose, "partition": partition, "ordered_accounts": members,
                  "split_sha256": scope.split_sha256, "selection": "complete-locked-partition"}
        account_inputs = base_plan["account_inputs"] | {
            "code_sha256": fingerprint(account_code_fingerprints(code)), "freeze_sha256": freeze_sha,
        }
        plan = base_plan | {"scope": asdict(scope), "scope_sha256": scope.sha256, "roster_sha256": scope.roster_sha256,
                            "roster_manifest_sha256": fingerprint(roster), "profile_roster": roster_metadata(scope, locked, ()),
                            "shards": shards(members, resources.shard_accounts), "code": code, "account_inputs": account_inputs,
                            "approved_frozen_dependencies": learned}
        plan_sha = fingerprint(plan)
        directory, _ = persist_plan(scope, roster, plan)
        state = directory / plan_sha
        print(f"{partition}: pinned plan {plan_sha} for {len(members)} accounts", flush=True)
        receipt = state / "application-summary.json"
        access = ReleaseAccess(scope.dataset, partition, scope.purpose, scope.roster_sha256, freeze_sha)
        if receipt.exists():
            summary = json.loads(receipt.read_bytes())
            release = open_release(state / "restricted-release", expected_sha256=summary["publication"]["release_sha256"],
                                   access_scope=access)
            check_application_contract(training._manifest, release._manifest, partition)
        else:
            state, binding, common, accounts, report = prepare_scope(directory, scope, plan, identity, locked, resources,
                                                                      freeze_sha256=freeze_sha)
            with ResourceGuard(directory / "resource-numerical.json", resources, "frozen_numerical") as guard:
                numerical = []
                for shared in common:
                    guard.check()
                    shard, _ = numerical_shard(
                        state / "numerical" / shared.directory.name,
                        {"plan": plan_sha, "common_shard": shared.sha256, "frozen": learned},
                        shared, [accounts[key] for key in shared.record["evidence"]["accounts"]], vocab, models,
                    )
                    numerical.append(shard)
            with ResourceGuard(directory / "resource-markers.json", resources, "frozen_markers") as guard:
                scored = _score_frozen_markers(state / "markers/scoring", common, numerical, vocab, models,
                                               catalog, expected, registry, frozen, guard)
            with ResourceGuard(directory / "resource-publication.json", resources, "frozen_publication") as guard:
                publication = profile_release(state, scope, plan, binding, common, numerical, accounts, vocab, models,
                    (paths["marker-registry"], replace(catalog, entries=expected), scored, {}), guard,
                    aliases=freeze["f3_structural_aliases"], fit_scope=fit, approved_dependencies=paths,
                    training_manifest=training._manifest)
            summary = {"partition": partition, "plan_sha256": plan_sha, "freeze_sha256": freeze_sha,
                       "common": {key: val for key, val in report.items() if key != "new_keys"}, "publication": publication}
            atomic_json(receipt, summary)
        partitions[partition] = {"accounts": size, "plan_sha256": plan_sha,
                                 "release": str((state / "restricted-release").relative_to(OUTPUT)),
                                 "manifest_sha256": summary["publication"]["release_sha256"]}
        print(f"{partition}: published {partitions[partition]['manifest_sha256']}", flush=True)
    index = {"freeze_sha256": freeze_sha, "split_sha256": base_scope.split_sha256, "accounts": 10000,
             "partitions": partitions, "excluded_marker_definitions_sha256": fingerprint(excluded),
             "approval_sha256": fingerprint(APPROVED_APPLICATION)}
    # Keep a complete staged index until the independent publication audit passes.
    atomic_json(final / "candidate-index.json", index)
    return {"status": "published_partitions", "index": str(final / "candidate-index.json"), "partitions": partitions}
