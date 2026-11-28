"""Assemble and verify an immutable restricted profile generation."""
import json
from time import monotonic, process_time

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from audit.marker_candidates_f01 import HISTORY_SCOPE_KEYS
from gambling_research.features import f3_session_matrices, f4_session_matrices
from gambling_research.features.family_publication import _dictionary
from gambling_research.features.publication import file_sha256

from . import f012
from .checkpoint import atomic_json, directory_bytes, restricted_directory
from .extract import F2_VARIANTS, common_tables, family_file, observation_tables
from .plan import PORTFOLIO
from .release import ReleaseAccess, ReleaseWriter, open_release
from .scope import ACCEPTED, fingerprint

_REPRESENTATIONS = {"F0": "F0/session-aggregates-v1", "F1": "F1/session-behavior-v1",
                    "F1-GAME": "F1/session-behavior-game-aware-v1"}


def _destination(path, context, observation_key):
    source = pq.read_table(path / "destination_history.parquet")
    filtered = source.filter(pc.equal(source["scope"], context))
    columns = [observation_key if name == "observation_id" else name for name in filtered.column_names]
    return filtered.rename_columns(columns).drop_columns(["scope"])


def _table_records(shards, filename):
    for shard in shards:
        yield shard.directory.name, shard.directory / filename


def _controls(common, accounts, table):
    for shard in common:
        members = shard.record["evidence"]["accounts"]
        yield shard.directory.name, pa.concat_tables(
            [pq.read_table(accounts[key].directory / family_file("F1", table)) for key in members])


def _frozen_paths(state, vocab, models, model_paths=None):
    directory = restricted_directory(state / "application-dependencies")
    artifacts = {}
    for name, binding in vocab.items():
        path = directory / f"{name}-vocabulary.json"
        record = {"representation": name, "scoped_discovery_sha256": binding.source_sha256,
                  "lifetime": binding.lifetime, "ordered_vocabulary_sha256": binding.sha256,
                  "matching": binding.policy.matching, "token_policy": binding.policy.tokens,
                  "vocabulary": binding.vocabulary}
        if not path.exists():
            atomic_json(path, record)
        elif file_sha256(path) != fingerprint(record):
            raise ValueError("Profile vocabulary differs on resume")
        artifacts[name] = path
    for name, model in models.items():
        path = (ACCEPTED / "f4-session-v1" / f"fit-{name}-natural/final/frozen_models.json"
                if model_paths is None else model_paths[name])
        if file_sha256(path) != model.sha256:
            raise ValueError("Frozen F4 timing reference digest differs")
        artifacts[name] = path
    return artifacts


def f2_cache_inventory(common_sha256, numerical):
    """Describe the exact run and diagnostic shards underlying all weighting variants."""
    names = ("f2_runs.parquet", "f2_block_diagnostics.parquet")
    return {"common_sha256": common_sha256, "run_schema_sha256": fingerprint(str(f012.F2_RUN_SCHEMA)),
            "shards": [{"id": shard.directory.name, "numerical_checkpoint_sha256": shard.sha256,
                        "common_checkpoint_sha256": shard.record["evidence"]["common_checkpoint_sha256"],
                        "run_rows": shard.record["evidence"]["f2_runs"],
                        "cache_artifacts_sha256": {name: shard.record["files"][name] for name in names}}
                       for shard in numerical]}


def check_application_contract(training, application, partition):
    """Require the same logical views, dictionaries and schemas after substituting the partition."""
    for section in ("keys", "views"):
        def scoped(manifest, expected):
            result = {}
            for identifier, entry in manifest[section].items():
                parts = json.loads(identifier)
                if (parts[0] if section == "keys" else parts[-1]) != expected:
                    raise ValueError("Release contract contains an unexpected partition")
                fields = ("schema",) if section == "keys" else ("schema", "value_schema", "columns", "dictionary", "dependencies")
                contract = {field: entry[field] for field in fields if field in entry}
                if "projection" in entry:
                    proof = entry["projection"]
                    if len(proof["alias_proof"]) != len(entry["shard_order"]):
                        raise ValueError("Release projection lacks an exact proof for every shard")
                    contract["projection"] = {"source": json.loads(proof["source"])[:-1],
                                              "columns": proof["columns"], "alias_kind": proof["alias_kind"]}
                result[tuple(parts[1:] if section == "keys" else parts[:-1])] = fingerprint(contract)
            return result

        reference = scoped(training, "train")
        held = scoped(application, partition)
        if reference != held:
            changed = sorted(key for key in reference.keys() | held.keys() if reference.get(key) != held.get(key))
            raise ValueError(f"Frozen application contract differs for {len(changed)} {section}: {changed[:3]}")


def profile_release(state, scope, plan, binding, common, numerical, accounts, vocab, models,
                    marker_artifacts, guard, *, model_paths=None, aliases=None, fit_scope=None, coverage_sha256=None,
                    coverage_path=None, approved_dependencies=None, training_manifest=None):
    marker_registry, catalog, marker_shards, _ = marker_artifacts
    started = monotonic(), process_time()
    application = approved_dependencies is not None
    temporary = fit_scope is None
    aliases = {} if aliases is None else aliases
    if application:
        frozen_dependencies = approved_dependencies
        freeze_sha = file_sha256(frozen_dependencies["freeze"])
    else:
        artifacts = _frozen_paths(state, vocab, models, model_paths)
        freeze = {"lifetime": "temporary_profile" if temporary else "training", "release_eligible": False, "dataset": scope.dataset,
                  "common_sha256": binding.sha256,
                  "roster_sha256": scope.roster_sha256, "marker_registry_sha256": file_sha256(marker_registry),
                  "f3": {name: frozen.sha256 for name, frozen in vocab.items()},
                  "f4": {name: {"sha256": frozen.sha256, "purpose": "accepted pilot frozen-application timing reference"
                                if temporary else "complete Training scientific fit"}
                         for name, frozen in models.items()}}
        if not temporary:
            freeze.update(fit_scope_sha256=fit_scope.sha256, f4_coverage_sha256=coverage_sha256,
                          f3_structural_aliases=aliases,
                          learned_artifacts_sha256={name: file_sha256(path) for name, path in artifacts.items()})
        freeze_path = state / ("profile-freeze.json" if temporary else "training-freeze-candidate.json")
        freeze_sha = fingerprint(freeze)
        if not freeze_path.exists():
            atomic_json(freeze_path, freeze)
        elif file_sha256(freeze_path) != freeze_sha:
            raise ValueError("Profile freeze differs")
        frozen_dependencies = {"freeze": freeze_path, "portfolio": PORTFOLIO, "marker-registry": marker_registry, **artifacts}
        if not temporary:
            coverage = coverage_path or state / "f4-coverage/coverage.json"
            if file_sha256(coverage) != coverage_sha256:
                raise ValueError("F4 structural coverage evidence differs")
            frozen_dependencies.update({"training-f4-coverage": coverage,
                                        "training-f3-sensitivity": state / "f3-sensitivity/checkpoint.json"})
    access = ReleaseAccess(scope.dataset, scope.partition, scope.purpose, scope.roster_sha256, freeze_sha)
    output = state / "restricted-release"
    receipt_path = state / "release-receipt.json"
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_bytes())
        release = open_release(output, expected_sha256=receipt["release_sha256"], access_scope=access)
        release.verify()
        return receipt | {"reused": True}

    validation_path = state / "common-binding.json"
    cache_inventory = f2_cache_inventory(binding.sha256, numerical)
    cache_path = state / "f2-cache-inventory.json"
    if not cache_path.exists():
        atomic_json(cache_path, cache_inventory)
    elif file_sha256(cache_path) != fingerprint(cache_inventory):
        raise ValueError("F2 cache inventory differs on resume")
    dependencies = {"common-binding": validation_path, "f2-cache-inventory": cache_path, **frozen_dependencies}
    payload_class = {"purpose": scope.purpose, "common_sha256": binding.sha256,
                     "scope_sha256": scope.sha256, "plan_sha256": fingerprint(plan), "release_eligible": application}
    with ReleaseWriter(output, access_scope=access, provenance=payload_class,
                       generation_id=fingerprint(payload_class)[:32]) as writer:
        for name, path in dependencies.items():
            writer.add_dependency(name, path, expected_sha256=file_sha256(path))
        for grid in ("state", "transition"):
            writer.add_keys(scope.partition, grid, ((shard.directory.name,
                observation_tables(common_tables(shard.directory))[grid]) for shard in common))
        for context, observation_key in HISTORY_SCOPE_KEYS.items():
            grid = f"destination_history/{context}"
            keys = ["player_id", observation_key, "comparison_ordinal"]
            writer.add_keys(scope.partition, grid, ((shard.directory.name,
                _destination(shard.directory, context, observation_key).select(keys)) for shard in numerical))
            writer.add_view("history", "history", "f1-destination-opportunity-v1", grid, scope.partition,
                ((shard.directory.name, _destination(shard.directory, context, observation_key)) for shard in numerical),
                dictionary={"context": context, "source": "accepted F1 past-only destination opportunity ledger"},
                dependencies=("common-binding",))

        for rep in ("F0", "F1-GAME", "F1", *F2_VARIANTS, *vocab, *models):
            guard.check()
            name = _REPRESENTATIONS.get(rep, rep)
            family = rep[:2]
            sources = ["common-binding", "portfolio"]
            if rep in vocab:
                dictionary = _dictionary(f3_session_matrices.table_specs(vocab[rep].vocabulary),
                                         {"family": rep, "family_version": "session-patterns-v1"})
                sources.append(rep)
            elif rep in models:
                dictionary = _dictionary(f4_session_matrices.table_specs(models[rep].states),
                                         {"family": rep, "family_version": "session-hmm-v1"})
                sources.append(rep)
                if not temporary:
                    sources.append("training-f4-coverage")
            else:
                dictionary = f012.representation_dictionary(rep)
                if rep in F2_VARIANTS:
                    sources.append("f2-cache-inventory")
            for grid in ("state", "transition"):
                for role, table in (("features", grid + "s"), ("coverage", grid + "_coverage")):
                    if rep == "F1":
                        keys = dictionary["tables"][table]["primary_key"]
                        columns = [field["name"] for field in dictionary["tables"][table]["fields"]
                                   if field["name"] not in keys]
                        writer.add_projection(role, family, name, grid, scope.partition,
                            source=(role, family, _REPRESENTATIONS["F1-GAME"], grid, scope.partition),
                            columns=columns, dictionary=dictionary, dependencies=sources,
                            alias_control=_controls(common, accounts, table),
                            provenance={"projection": "exact ordered standalone original control schema"})
                    elif rep in aliases:
                        keys = dictionary["tables"][table]["primary_key"]
                        columns = [field["name"] for field in dictionary["tables"][table]["fields"]
                                   if field["name"] not in keys]
                        controls = ((shard, pq.read_table(path)) for shard, path in
                                    _table_records(numerical, family_file(rep, table)))
                        writer.add_projection(role, family, name, grid, scope.partition,
                            source=(role, family, aliases[rep], grid, scope.partition),
                            columns=columns, dictionary=dictionary, dependencies=(*sources, "training-f3-sensitivity"),
                            alias_control=controls,
                            provenance={"projection": "verified equivalent F3 matching and ordered scores"})
                    else:
                        writer.add_view(role, family, name, grid, scope.partition,
                                        _table_records(numerical, family_file(rep, table)),
                                        dictionary=dictionary, dependencies=sources)
        if marker_shards:
            layouts = marker_shards[0].record["evidence"]["grids"]
            if any(item.record["evidence"]["grids"].keys() != layouts.keys() for item in marker_shards):
                raise ValueError("Marker shard inventory does not match the frozen registry")
            for grid, layout in layouts.items():
                identifiers = [column for column in layout["columns"] if column in catalog.entries]
                first = catalog.entries[identifiers[0]]
                marker_scope = first["observation_scope"]
                if marker_scope == "session_history" and not any(
                        json.loads(key)[1] == marker_scope for key in writer.manifest["keys"]):
                    writer.add_keys(scope.partition, marker_scope, ((shard.directory.name,
                        observation_tables(common_tables(shard.directory))["state"]) for shard in common))
                rep = _REPRESENTATIONS.get(first["representation"], first["representation"])
                marker_dictionary = {identifier: catalog.entries[identifier] for identifier in identifiers}
                marker_dependencies = ["common-binding", "marker-registry"]
                if rep in F2_VARIANTS:
                    marker_dependencies.append("f2-cache-inventory")
                if rep in vocab or rep in models:
                    marker_dependencies.append(rep)
                if rep in models and not temporary:
                    marker_dependencies.append("training-f4-coverage")
                writer.add_view("markers", first["family"], rep, marker_scope, scope.partition,
                    _table_records(marker_shards, f"{fingerprint(grid)}.markers.parquet"),
                    dictionary=marker_dictionary, dependencies=marker_dependencies)
                coverage_scope = f"marker/{marker_scope}"
                if not any(json.loads(key)[1] == coverage_scope for key in writer.manifest["keys"]):
                    coverage_paths = _table_records(marker_shards, f"{fingerprint(grid)}.coverage.parquet")
                    key_columns = [column for column in layout["columns"] if column not in catalog.entries]
                    writer.add_keys(scope.partition, coverage_scope, ((shard, pq.read_table(path, columns=key_columns))
                                                                       for shard, path in coverage_paths))
                writer.add_view("coverage", first["family"], rep, coverage_scope, scope.partition,
                    _table_records(marker_shards, f"{fingerprint(grid)}.coverage.parquet"),
                    dictionary=marker_dictionary, dependencies=marker_dependencies)
        publish_start = monotonic()
        if application:
            check_application_contract(training_manifest, writer.manifest, scope.partition)
        digest = writer.publish()
        activation_seconds = monotonic() - publish_start
    read_started = monotonic(), process_time()
    verified = open_release(output, expected_sha256=digest, access_scope=access).verify()
    report = {"release_sha256": digest, "freeze_sha256": freeze_sha, "temporary": temporary,
              "view_count": len(verified["views"]), "grids": len(verified["keys"]), "reused": False,
              "activation_wall_seconds": activation_seconds, "read_back_wall_seconds": monotonic() - read_started[0],
              "read_back_cpu_seconds": process_time() - read_started[1], "wall_seconds": monotonic() - started[0],
              "cpu_seconds": process_time() - started[1], "bytes": directory_bytes(output)}
    atomic_json(receipt_path, report)
    return report
