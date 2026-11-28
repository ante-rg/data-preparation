"""Profile marker descriptor extraction, calibration and frozen evaluation by shard."""
from collections import Counter, defaultdict
from dataclasses import asdict, replace
import json
from time import monotonic, process_time

import pyarrow as pa
import pyarrow.parquet as pq

from audit.f2_session_pilot import _variant_configuration
from audit.marker_phase_a_inputs import FAMILY_TABLES, indexed
from gambling_research.features.f3_v2_pilot import _stability_subsets
from gambling_research.features.marker_publication import key_table
from gambling_research.features.publication import file_sha256

from . import f012, f3, markers
from .checkpoint import StageCheckpoint, atomic_json, restricted_directory
from .extract import F01_REPS, F2_VARIANTS, family_file, write_table
from .scope import fingerprint


def _analysis_inputs(common, numerical, vocabularies, numerical_sha256, *, models=None):
    # The marker role only reads common tables needed by accepted descriptors.
    rows = {name: pq.read_table(common.directory / f"{name}.parquet") for name in (
        "players", "sessions", "gaming_blocks", "session_links", "context",
    )}
    shared = {name: indexed(rows[name], key) for name, key in (
        ("players", "player_id"), ("sessions", "session_id"), ("gaming_blocks", "block_id"),
        ("session_links", "transition_id"), ("context", "context_id"),
    )}
    shared["adjacent_links"] = shared["session_links"].loc[shared["session_links"]["structurally_eligible"]]
    sources = {"common": shared, "history": pq.read_table(numerical.directory / "destination_history.parquet").to_pandas()}
    learned = {}
    models = {} if models is None else models
    for name in (*F01_REPS, *F2_VARIANTS, *vocabularies, *models):
        dictionary = f012.representation_dictionary(name) if name not in vocabularies and name not in models else None
        entry = {"dictionary": dictionary, "manifest": {}, "documents": {}}
        physical = "F1-GAME" if name == "F1" else name
        for logical, table in FAMILY_TABLES.items():
            values = pq.read_table(numerical.directory / family_file(physical, table))
            if name == "F1":
                fields = dictionary["tables"][table]["fields"]
                values = values.select([field["name"] for field in fields])
            entry[logical] = indexed(values, values.column_names[1])
        if name in F2_VARIANTS:
            entry["manifest"]["configuration"] = _variant_configuration(name.removeprefix("F2-"))
        if name in vocabularies:
            freeze = vocabularies[name]
            evidence = freeze.vocabulary
            digest = markers.vocabulary_digest(evidence)
            entry["manifest"] = {
                "publication_sha256": numerical_sha256,
                "configuration": {"matching": freeze.policy.matching, "token_policy": freeze.policy.tokens,
                                  "vocabulary_selection": "portfolio" if freeze.policy.portfolio else "global"},
                "artifacts_sha256": {"vocabulary.json": digest},
                "fitted_artifact_dependencies": {"frozen_vocabularies": freeze.source_sha256},
            }
            entry["documents"]["vocabulary.json"] = evidence
            learned[name] = markers.LearnedSource(numerical_sha256, digest, markers.learned_schema_digest(entry))
        if name in models:
            model = models[name]
            entry["manifest"]["publication_sha256"] = numerical_sha256
            entry["documents"]["frozen_models.json"] = json.loads(model._raw)
            learned[name] = markers.LearnedSource(numerical_sha256, model.sha256, markers.learned_schema_digest(entry),
                                                  model.states, fingerprint(model.state_order))
        sources[name] = entry
    return sources, learned


def _groups(catalog):
    result = defaultdict(list)
    for identifier, definition in catalog.entries.items():
        if catalog.rules[definition["rule_id"]]["type"] == "population":
            result[definition["grid"]].append(identifier)
    return result


def scoped_marker_dictionary(entries, rules, registry_sha256):
    """Expose the exact threshold and provenance used by each published profile marker."""
    result = {}
    for identifier, definition in entries.items():
        rule = rules.get(identifier)
        if rule is None:
            result[identifier] = definition
            continue
        result[identifier] = definition | {
            "threshold": rule["threshold"],
            "operator": rule["operator"],
            "calibration_fit_scope_sha256": rule["fit_scope_sha256"],
            "descriptor_slice_sha256": rule["descriptor_slice_sha256"],
            "profile_registry_sha256": registry_sha256,
            "calibration_lifetime": rule["lifetime"],
            "calibration_usable": rule["usable"],
        }
    return result


def profile_markers(root, binding, fit, roster, common_shards, numerical_shards, vocabularies, guard, *, models=None):
    catalog = markers.load_pilot_catalog()
    grids = _groups(catalog)
    source_bindings = {"common": binding.sha256,
                       "numerical": fingerprint([checkpoint.sha256 for checkpoint in numerical_shards]),
                       "catalog": catalog.accepted_sha256}
    fit_binding = {"sources": source_bindings, "fit": fit.sha256}
    learned_options = {"models": models} if models else {}
    descriptors, unresolved = [], {}
    resolved = {}
    extraction = {"new": Counter(), "reused": Counter()}
    for common, numerical in zip(common_shards, numerical_shards, strict=True):
        guard.check()
        accounts = common.record["evidence"]["accounts"]

        def describe(stage):
            inputs, learned = _analysis_inputs(common, numerical, vocabularies, source_bindings["numerical"], **learned_options)
            result = markers.describe_markers(inputs, catalog, learned_sources=learned)
            slices = {}
            for grid, ids in grids.items():
                available = [identifier for identifier in ids if identifier in result.descriptors]
                if not available:
                    continue
                first = result.descriptors[available[0]]
                keys = key_table(first.values.index)
                file = f"descriptor-{fingerprint(grid)}.parquet"
                table = markers.descriptor_grid(result, keys, available)
                shard = markers.write_descriptor_shard(stage / file, table, keys=keys.column_names, accounts=accounts)
                slices[grid] = {key: value for key, value in asdict(shard).items() if key != "path"} | {"file": file}
            learned_definitions = {identifier: evidence.definition for identifier, evidence in result.descriptors.items()
                                   if evidence.definition["family"] in {"F3", "F4"}}
            return {"grids": slices, "available": sorted(result.descriptors), "unresolved": result.unresolved,
                    "learned_definitions": learned_definitions, "resources": result.telemetry}

        checkpoint, reused = StageCheckpoint.run(root / "descriptors" / common.directory.name,
            fit_binding | {"common_shard": common.sha256, "numerical_shard": numerical.sha256}, describe)
        evidence = checkpoint.record["evidence"]
        unresolved.update({item["marker_id"]: item for item in evidence["unresolved"]})
        for identifier, definition in evidence["learned_definitions"].items():
            prior = resolved.setdefault(identifier, definition)
            if prior != definition:
                raise ValueError("Resolved learned marker definitions differ between shards")
        extraction["reused" if reused else "new"].update(evidence["resources"] | {"shards": 1})
        descriptors.append(checkpoint)

    samples = tuple(frozenset(sample) for sample in _stability_subsets(
        tuple(f3.DiscoveryAccount(key, stratum) for key, stratum in roster)))
    all_available = set.intersection(*(set(item.record["evidence"]["available"]) for item in descriptors))
    if any(set(item.record["evidence"]["available"]) != all_available for item in descriptors):
        raise ValueError("Marker support inventory must be stable across authenticated shards")
    rules, calibrating = {}, {"new": Counter(), "reused": Counter()}
    spill = restricted_directory(root / "spill")
    for grid, ids in grids.items():
        eligible = [identifier for identifier in ids if identifier in all_available]
        if not eligible:
            continue
        slices = []
        for shard in descriptors:
            metadata = dict(shard.record["evidence"]["grids"][grid])
            slices.append(markers.DescriptorShard(path=shard.directory / metadata.pop("file"), **metadata))
        evidence = markers.DescriptorSlice(fit.sha256, tuple(source_bindings.items()), tuple(slices))
        for identifier in eligible:
            guard.check()
            rule = catalog.rules[catalog.entries[identifier]["rule_id"]]

            def calibrate(stage):
                result = markers.calibrate(fit, evidence, expected_sha256=evidence.sha256, identifier=identifier,
                                           rule=rule, subsamples=samples, work_directory=spill)
                atomic_json(stage / "rule.json", result)
                return {"marker_id": identifier, "usable": result["usable"], "telemetry": result["telemetry"]}

            checkpoint, reused = StageCheckpoint.run(root / "calibration" / fingerprint(identifier),
                fit_binding | {"descriptor_slice_sha256": evidence.sha256, "rule": rule}, calibrate)
            result = json.loads((checkpoint.directory / "rule.json").read_bytes())
            rules[identifier] = result
            calibrating["reused" if reused else "new"].update(result["telemetry"] | {"rules": 1})
            if not result["usable"]:
                unresolved[identifier] = {"marker_id": identifier,
                                          "representation": catalog.entries[identifier]["representation"],
                                          "status": "scope_calibration_screen", "flags": result["flags"]}
    frozen = markers.FrozenMarkerRegistry.bind(rules, catalog_sha256=catalog.accepted_sha256,
                                               fit_scope_sha256=fit.sha256, source_bindings=source_bindings,
                                               temporary=fit.temporary)
    registry = root / ("profile-registry.json" if fit.temporary else "training-marker-registry.json")
    if registry.exists() and file_sha256(registry) != frozen.sha256:
        raise ValueError("Profile marker registry differs on resume")
    if not registry.exists():
        atomic_json(registry, json.loads(frozen.payload))

    scored, scoring = [], {"new": Counter(), "reused": Counter()}
    for common, numerical in zip(common_shards, numerical_shards, strict=True):
        guard.check()

        def score(stage):
            inputs, learned = _analysis_inputs(common, numerical, vocabularies, source_bindings["numerical"], **learned_options)
            result = markers.describe_markers(inputs, catalog, learned_sources=learned)
            values, resources = markers.score_markers(inputs, result, catalog, frozen,
                                                       expected_sha256=frozen.sha256, source_bindings=source_bindings)
            keys = {}
            write_started, write_cpu = monotonic(), process_time()
            for grid, (scores, coverage) in values.items():
                identifier = fingerprint(grid)
                write_table(stage / f"{identifier}.markers.parquet", scores)
                write_table(stage / f"{identifier}.coverage.parquet", coverage)
                keys[grid] = {"columns": scores.column_names, "rows": scores.num_rows}
            resources |= {"descriptor_rebuild_wall_seconds": result.telemetry["descriptor_wall_seconds"],
                          "descriptor_rebuild_cpu_seconds": result.telemetry["descriptor_cpu_seconds"],
                          "publication_wall_seconds": monotonic() - write_started,
                          "publication_cpu_seconds": process_time() - write_cpu}
            return {"grids": keys, "resources": resources}

        checkpoint, reused = StageCheckpoint.run(root / "scoring" / common.directory.name,
            fit_binding | {"registry": frozen.sha256, "shard": numerical.sha256}, score)
        scoring["reused" if reused else "new"].update(checkpoint.record["evidence"]["resources"] | {"shards": 1})
        scored.append(checkpoint)
    for identifier, record in unresolved.items():
        if fit.temporary and record["representation"].startswith("F4-") and record["status"] == "numerical_source_unavailable":
            record["status"] = "profile_model_binding_pending"
    profile_catalog = replace(catalog, entries=scoped_marker_dictionary(catalog.entries | resolved, rules, frozen.sha256))
    return registry, profile_catalog, scored, {
        "registry_sha256": frozen.sha256, "temporary": fit.temporary, "calibrated_rules": len(rules),
        "usable_rules": sum(rule["usable"] for rule in rules.values()), "unresolved": list(unresolved.values()),
        "descriptor_extraction": extraction, "calibration": calibrating, "scoring": scoring,
    }
