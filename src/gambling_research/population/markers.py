"""Authenticated marker descriptors, temporary Training calibration, and frozen scoring."""

from collections import Counter
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from math import isfinite, lcm
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import monotonic, process_time

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ..features import marker_publication as publication
from ..features.common_parquet import ROW_GROUP_SIZE
from ..features.f4_session_fit import _digest as model_digest
from ..features.publication import file_sha256
from .release import _verified
from .scope import TrainingFitScope, document_bytes, fingerprint


AMENDMENT_SHA256 = "03e058d1d3fe567cb0e22cd875ad30d5e7e23b45810f9877f11aad8cfafc03ff"
_OPERATORS = {">", ">=", "<", "<=", "=="}
_CONDITIONS = {"all": "1", "nonzero": "value <> 0", "positive": "value > 0", "negative": "value < 0"}


@dataclass(frozen=True, slots=True)
class MarkerCatalog:
    entries: dict
    rules: dict
    selection: dict
    accepted_sha256: str


def _pinned_json(directory, name, expected):
    with _verified(directory, {"path": name, "sha256": expected}) as handle:
        return json.load(handle)


def load_pilot_catalog():
    """Open the selected catalog, keeping unsupported/deferred evidence in the original registries."""
    from audit import behavioral_marker_review_amendment as amendment

    base = amendment.BASE_MARKER / "bundle"
    delta = base.parent.parent / "behavioral-markers-phase-b-amended-v1/bundle"
    original = _pinned_json(base, "manifest.json", amendment.BASE_BINDING["manifest_sha256"])
    overlay = _pinned_json(delta, "manifest.json", AMENDMENT_SHA256)
    if overlay["base_phase_b"] != amendment.BASE_BINDING:
        raise ValueError("Marker amendment is not bound to the approved base catalog")
    dictionary = _pinned_json(base, "marker_dictionary.json", original["artifacts_sha256"]["marker_dictionary.json"])
    registry = _pinned_json(base, "threshold_registry.json", original["artifacts_sha256"]["threshold_registry.json"])
    selection = _pinned_json(base, "selection_manifest.json", original["artifacts_sha256"]["selection_manifest.json"])
    updates = _pinned_json(delta, "marker_dictionary_delta.json",
                           overlay["artifacts_sha256"]["marker_dictionary_delta.json"])
    rule_updates = _pinned_json(delta, "threshold_registry_delta.json",
                                overlay["artifacts_sha256"]["threshold_registry_delta.json"])
    markers = dictionary["markers"]
    for identifier in updates["demoted_markers"]:
        del markers[identifier]
    markers.update(updates["markers"])
    rules = registry["rules"]
    for identifier in rule_updates["demoted_rule_ids"]:
        del rules[identifier]
    rules.update(rule_updates["rules"])
    if set(rules) != {entry["rule_id"] for entry in markers.values()}:
        raise ValueError("Amended marker catalog and threshold registry differ")
    return MarkerCatalog(markers, rules, selection["phase_a_definitions"], AMENDMENT_SHA256)


def _selection_parts(catalog):
    return {source_id: {
        (part.get("definition_updates") or {}).get("marker_id", source_id): part
        for part in (parent, *parent.get("additional", ()))
    } for source_id, parent in catalog.selection.items()}


def _rule(catalog, entry):
    selected = catalog.rules[entry["rule_id"]]
    return {"class": selected["type"], "operator": selected["operator"], "threshold": selected["threshold"]}


def _descriptor(record, values):
    from audit.behavioral_marker_phase_a import Marker

    supporting = {name: record.get(name, {}) for name in ("null_reasons", "support_evidence")}
    return Marker({name: value for name, value in record.items() if name not in supporting}, values, supporting)


def _adapt(original, descriptor, inputs, rule):
    from types import SimpleNamespace
    from audit import marker_phase_b_f01, marker_phase_b_f234

    owner = marker_phase_b_f01 if descriptor.definition["family"] in {"F0", "F1"} else marker_phase_b_f234
    return owner.adapt(original, descriptor, SimpleNamespace(inputs=inputs), rule)


def _pilot_descriptors(pilot, catalog):
    from audit import behavioral_marker_phase_a, behavioral_marker_review_amendment as amendment

    definitions = behavioral_marker_phase_a.definitions(pilot)
    promoted = {_identifier(item): _descriptor(*item)
                for item in (*amendment._f1_descriptors(pilot.inputs, {
                    "promotions": {"F1": {"funding": ["REAL", "BONUS", "MIXED"]}},
                }), *amendment._f4_descriptors(pilot.inputs, {
                    "promotions": {"F4": {"representations": ["F4-A1", "F4-A2", "F4-B2"]}},
                }))}
    for identifier, entry in catalog.entries.items():
        original = entry["phase_a_marker_id"]
        if identifier in promoted:
            yield identifier, replace(promoted[identifier], definition=entry)
        else:
            marker = replace(definitions[original], definition=entry)
            yield identifier, _adapt(original, marker, pilot.inputs, _rule(catalog, entry))


def _identifier(item):
    return item[0]["marker_id"]


def verify_pilot_markers(pilot, *, expected_sha256=AMENDMENT_SHA256, accepted_bundle=None):
    """Rebuild every active descriptor and compare exact pilot values and coverage."""
    from audit import behavioral_marker_phase_b as phase_b, behavioral_marker_review_amendment as amendment
    from audit import marker_phase_a_stats as stats

    catalog = load_pilot_catalog()
    if expected_sha256 != catalog.accepted_sha256:
        raise ValueError("Pilot marker digest differs from the accepted amendment")
    if accepted_bundle is None:
        base, _ = amendment._base_generation(pilot)
        directory = amendment.BASE_MARKER.parent / "behavioral-markers-phase-b-amended-v1/bundle"
        accepted_bundle = amendment._read_overlay(directory, base, expected_manifest_sha256=expected_sha256)
    if (accepted_bundle.dictionary["markers"] != catalog.entries
            or accepted_bundle.manifest["input_provenance"] != pilot.provenance):
        raise ValueError("Pilot marker definitions or exact dependency identities differ")
    start, cpu = monotonic(), process_time()
    cells, coverage_cells, grids = 0, 0, set()
    for identifier, descriptor in _pilot_descriptors(pilot, catalog):
        entry = catalog.entries[identifier]
        values = descriptor.values
        keys = publication.key_table(values.index)
        layout = accepted_bundle.dictionary["grids"][entry["grid"]]
        expected = accepted_bundle.values[entry["grid"]]
        coverage = accepted_bundle.coverage[entry["grid"]]
        if not keys.equals(expected.select(layout["keys"])) or not keys.equals(coverage.select(layout["keys"])):
            raise ValueError(f"Pilot marker keys differ for {identifier}")
        scores = stats.evaluate(stats.Sample.from_series(values).values, _rule(catalog, entry))
        if not expected[identifier].combine_chunks().equals(publication.score_array(scores)):
            raise ValueError(f"Pilot marker values differ for {identifier}")
        rebuilt = phase_b._coverage(scores, descriptor.supporting, keys, Counter())
        if rebuilt.to_pylist() != coverage[identifier].to_pylist():
            raise ValueError(f"Pilot marker coverage differs for {identifier}")
        cells += len(scores)
        coverage_cells += len(rebuilt)
        grids.add(entry["grid"])
    return {"manifest_sha256": expected_sha256, "markers": len(catalog.entries), "grids": len(grids),
            "values": cells, "coverage": coverage_cells,
            "population_rules": sum(rule["type"] == "population" for rule in catalog.rules.values()),
            "wall_seconds": monotonic() - start, "cpu_seconds": process_time() - cpu}


def vocabulary_digest(entries):
    """Identity of vocabulary order, including stable tokens and modifiers."""
    encoded = json.dumps(entries, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return sha256(encoded).hexdigest()


def _motif_identity(item):
    return tuple(item["tokens"]), item["modifier_position"], item["modifier"]


@dataclass(frozen=True, slots=True)
class LearnedSource:
    """An independently pinned logical numerical source and its learned identity."""

    publication_sha256: str
    learned_sha256: str
    schema_sha256: str
    actual_k: int | None = None
    state_order_sha256: str | None = None


def learned_schema_digest(data):
    """Fingerprint ordered numerical and coverage columns, key roles and input types."""
    return fingerprint({name: {"keys": list(data[name].index.names),
                               "fields": list(zip(data[name].columns, map(str, data[name].dtypes), strict=True))}
                        for name in ("state", "transition", "state_coverage", "transition_coverage")})


def _require_learned(data, source, family):
    if source is None:
        raise ValueError("Learned marker source is missing an authenticated dependency binding")
    if any(not isinstance(digest, str) or len(digest) != 64
           or any(character not in "0123456789abcdef" for character in digest)
           for digest in (source.publication_sha256, source.learned_sha256, source.schema_sha256)):
        raise ValueError("Invalid learned marker dependency fingerprint")
    if (data["manifest"].get("publication_sha256") != source.publication_sha256
            or learned_schema_digest(data) != source.schema_sha256):
        raise ValueError("Learned numerical publication or ordered column schema differs")
    if family == "F3":
        vocabulary = data["documents"]["vocabulary.json"]
        if vocabulary_digest(vocabulary) != source.learned_sha256:
            raise ValueError("Ordered marker vocabulary identity differs")
        distinct = {_motif_identity(item): item for item in vocabulary}
        if len(distinct) != len(vocabulary) or len({item["id"] for item in vocabulary}) != len(vocabulary):
            raise ValueError("Duplicate motif identity in learned marker source")
        return distinct
    model = data["documents"]["frozen_models.json"]
    actual = model["selected_states"]
    if (type(actual) is not int or not 1 <= actual <= 4 or model_digest(model) != source.learned_sha256
            or actual != source.actual_k or fingerprint(model["state_order"]) != source.state_order_sha256):
        raise ValueError("Marker model identity, actual K or state ordering differs")
    for scope in ("state", "transition"):
        if not data[f"{scope}_coverage"]["frozen_model_sha256"].eq(source.learned_sha256).all():
            raise ValueError("Marker coverage belongs to a different fitted model")
    return model


def _resolve_f3(inputs, definition, motifs):
    from audit import marker_candidates_f234 as candidates

    old = definition["motif"]
    motif = motifs.get(_motif_identity(old))
    if motif is None:
        return None
    variant = definition["representation"]
    scope, metric = publication.CONCEPT_COLUMNS[definition["concept_id"]]
    manifest = inputs[variant]["manifest"]
    configuration = manifest["configuration"]
    if scope != definition["scope"] or configuration["matching"] != definition["matching_policy"]:
        raise ValueError("F3 marker matching policy or observation scope differs")
    # The token policy is a scientific dependency even for identical ordered motifs.
    if configuration["token_policy"] != definition["token_policy"]:
        raise ValueError("F3 marker token policy differs from the approved descriptor")
    record, values = candidates._f3_motif(
        inputs, variant, motif, definition["motif_name"], definition["funding"],
        definition["related_concept_id"], metric,
    )
    definition = definition | {name: record[name] for name in (
        "motif", "source", "formula", "vocabulary_sha256", "frozen_vocabulary_set_sha256",
    )} | {"equivalent_in_pilot_to": None, "storage": {"kind": "scope_specific"}}
    descriptor = _descriptor(record, values)
    return replace(descriptor, definition=definition)


def _resolve_f4(inputs, definition, source, model):
    from audit import marker_candidates_f234 as candidates

    variant = definition["representation"]
    old_model = definition["frozen_model_sha256"]
    number = definition["frozen_model_state"]
    if number is not None and (old_model != source.learned_sha256 or number > source.actual_k):
        return None
    record, values = candidates._f4_hypothesis(
        inputs, variant, (source.learned_sha256, model), definition["scope"],
        state_number=number, direction=definition["direction"],
        minimum_rounds=definition.get("minimum_modeled_rounds", 50),
        half_coverage=definition.get("minimum_eligible_round_fraction") == 0.5,
        funding=definition["funding"],
    )
    updated = definition | {name: record[name] for name in ("source", "formula", "frozen_model_sha256", "state_order")}
    updated |= {"actual_k": source.actual_k, "storage": {"kind": "scope_specific"}}
    return replace(_descriptor(record, values), definition=updated)


@dataclass(frozen=True, slots=True)
class DescribedMarkers:
    descriptors: dict
    unresolved: tuple
    telemetry: dict


def describe_markers(inputs, catalog, *, learned_sources=None):
    """Construct accepted descriptors for one complete-account shard."""
    from audit import marker_candidates_f01, marker_candidates_f234

    started, cpu = monotonic(), process_time()
    desired = {entry["phase_a_marker_id"] for entry in catalog.entries.values()}
    numerical = {}
    if all(name in inputs for name in ("F0", "F1", "F1-GAME", "history")):
        numerical.update({item[0]["marker_id"]: _descriptor(*item) for item in marker_candidates_f01.build(inputs)
                          if item[0]["marker_id"] in desired or item[0]["marker_id"] in catalog.entries})
    if all(name in inputs for name in marker_candidates_f234.F2_VARIANTS):
        numerical.update({item[0]["marker_id"]: _descriptor(*item) for item in marker_candidates_f234._f2(inputs)
                          if item[0]["marker_id"] in desired})
    learned_sources = {} if learned_sources is None else learned_sources
    learned = {}
    for entry in catalog.entries.values():
        rep, family = entry["representation"], entry["family"]
        if rep in learned_sources and rep in inputs and family in {"F3", "F4"} and rep not in learned:
            learned[rep] = _require_learned(inputs[rep], learned_sources[rep], family)
    descriptors, unresolved = {}, []
    for identifier, entry in catalog.entries.items():
        family, rep = entry["family"], entry["representation"]
        descriptor, reason = None, "numerical_source_unavailable"
        if family == "F3" and rep in learned:
            descriptor = _resolve_f3(inputs, entry, learned[rep])
            reason = "motif_absent_from_ordered_vocabulary"
        elif family == "F4" and rep in learned:
            source = learned_sources[rep]
            descriptor = _resolve_f4(inputs, entry, source, learned[rep])
            reason = "model_state_rebinding_requires_owner_review"
        elif family in {"F0", "F1", "F2"}:
            original = entry["phase_a_marker_id"]
            marker = numerical.get(identifier, numerical.get(original))
            if marker is not None:
                descriptor = replace(marker, definition=entry)
        elif rep in inputs:
            reason = "learned_dependency_not_authenticated"
        if descriptor is None or descriptor.values is None:
            unresolved.append({"marker_id": identifier, "representation": rep, "status": reason})
            continue
        if not descriptor.values.index.is_unique:
            raise ValueError(f"Duplicate keys in marker descriptor {identifier}")
        descriptors[identifier] = descriptor
    return DescribedMarkers(descriptors, tuple(unresolved), {
        "descriptor_wall_seconds": monotonic() - started, "descriptor_cpu_seconds": process_time() - cpu,
        "descriptors": len(descriptors), "unresolved": len(unresolved),
    })


def descriptor_grid(described, keys, marker_ids):
    """Materialize a bounded calibration shard on its exact common keys."""
    result = keys
    for identifier in marker_ids:
        values = described.descriptors[identifier].values
        if not publication.key_table(values.index).equals(keys):
            raise ValueError("Calibration descriptor differs from its authenticated observation keys")
        result = result.append_column(identifier, pa.array(values, type=pa.float64(), from_pandas=True))
    return result


@dataclass(frozen=True, slots=True)
class DescriptorShard:
    path: Path
    sha256: str
    keys_sha256: str
    keys: tuple[str, ...]
    accounts: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DescriptorSlice:
    fit_scope_sha256: str
    source_bindings: tuple[tuple[str, str], ...]
    shards: tuple[DescriptorShard, ...]

    @property
    def sha256(self):
        # Paths locate evidence; ordered identities bind its contents.
        return fingerprint({"fit_scope_sha256": self.fit_scope_sha256, "source_bindings": self.source_bindings,
                            "shards": [{key: value for key, value in asdict(shard).items() if key != "path"}
                                       for shard in self.shards]})


def write_descriptor_shard(path, table, *, keys, accounts):
    """Write a checkpoint payload. The stage must pin the returned identity before using it."""
    path = Path(path)
    with path.open("xb") as handle:
        pq.write_table(table, handle, row_group_size=ROW_GROUP_SIZE, version="2.6", compression="zstd")
    return DescriptorShard(path, file_sha256(path), publication.table_sha256(table.select(keys)), tuple(keys),
                           tuple(accounts))


def _validate_fit(fit, evidence, expected_sha256, subsamples):
    if not isinstance(fit, TrainingFitScope) or evidence.fit_scope_sha256 != fit.sha256:
        raise PermissionError("Marker calibration requires the exact authorized Training fit scope")
    if not evidence.shards or not evidence.source_bindings or evidence.sha256 != expected_sha256:
        raise ValueError("Missing or stale calibration evidence manifest")
    if len(set(fit.ordered_accounts)) != len(fit.ordered_accounts):
        raise ValueError("Calibration scope has duplicate accounts")
    if tuple(account for shard in evidence.shards for account in shard.accounts) != fit.ordered_accounts:
        raise PermissionError("Calibration shards do not cover the exact Training roster in order")
    members = frozenset(fit.ordered_accounts)
    target = (4 * len(members) + 2) // 5
    if len(subsamples) != 10 or any(len(subset) != target or not subset <= members for subset in subsamples):
        raise ValueError("Calibration requires ten in-scope 80% stability subsamples")
    if (len(dict(evidence.source_bindings)) != len(evidence.source_bindings)
            or any(not name or not isinstance(digest, str) or len(digest) != 64
                   or any(character not in "0123456789abcdef" for character in digest)
                   for name, digest in evidence.source_bindings)):
        raise ValueError("Invalid calibration source bindings")


def _load_descriptor(db, evidence, identifier):
    db.execute("CREATE TABLE observations(key TEXT PRIMARY KEY, player TEXT, value REAL) WITHOUT ROWID")
    for shard in evidence.shards:
        with _verified(shard.path.parent, {"path": shard.path.name, "sha256": shard.sha256}) as handle:
            with pq.ParquetFile(handle) as column_source:
                table = column_source.read(columns=[*shard.keys, identifier])
        keys = table.select(shard.keys)
        if publication.table_sha256(keys) != shard.keys_sha256:
            raise ValueError("Calibration shard ordered observation keys differ")
        players = keys["player_id"].to_pylist()
        if not set(players) <= set(shard.accounts) or any(column.null_count for column in keys.columns):
            raise PermissionError("Calibration shard contains out-of-scope observations or invalid keys")
        if table[identifier].type != pa.float64():
            raise ValueError("Calibration descriptor must use the accepted float input representation")
        values = table[identifier].to_pylist()
        rows = zip(zip(*(col.to_pylist() for col in keys.columns), strict=True), players, values, strict=True)
        try:
            db.executemany("INSERT INTO observations VALUES (?,?,?)",
                           ((json.dumps(key), player, value if value is not None and isfinite(value) else None)
                            for key, player, value in rows))
        except sqlite3.IntegrityError as exc:
            raise ValueError("Duplicate calibration observation key") from exc
    db.execute("CREATE INDEX by_value ON observations(value, player)")


def _quantile(db, condition, percentile, subsets):
    # One externally sorted pass serves the full sample and all stability replicates.
    filter_sql = f"value IS NOT NULL AND ({_CONDITIONS[condition]})"
    counts = dict(db.execute(f"SELECT player, count(*) FROM observations WHERE {filter_sql} GROUP BY player"))
    accounts = [counts.keys(), *(counts.keys() & members for members in subsets)]
    denominator = lcm(*set(counts.values()))
    per_account = {player: denominator // n for player, n in counts.items()}
    targets = [(denominator * len(members) * percentile + 99) // 100 for members in accounts]
    totals = [0] * len(accounts)
    results = [None] * len(accounts)
    memberships = {key: [i for i, members in enumerate(accounts) if key in members] for key in counts}
    open_targets = sum(bool(members) for members in accounts)
    for value, player in db.execute(f"SELECT value, player FROM observations WHERE {filter_sql} ORDER BY value, player"):
        for number in memberships[player]:
            if results[number] is None:
                totals[number] += per_account[player]
                if totals[number] >= targets[number]:
                    results[number] = value
                    open_targets -= 1
        if open_targets == 0:
            break
    return results, [{"accounts": len(members), "observations": sum(counts[key] for key in members)}
                     for members in accounts], filter_sql


def calibrate(fit, evidence, *, expected_sha256, identifier, rule, subsamples, work_directory=None):
    """Calibrate the approved equal-account cutoff using an external sorted descriptor slice."""
    _validate_fit(fit, evidence, expected_sha256, subsamples)
    condition = rule["calibration_slice"]
    percentile = rule["percentile"]
    operator = rule["operator"]
    if (rule["type"] != "population" or rule["weighting"] != "account" or condition not in _CONDITIONS
            or type(percentile) is not int or not 1 <= percentile <= 100 or operator not in _OPERATORS):
        raise ValueError("Calibration requires an approved equal-account population rule")
    started, cpu = monotonic(), process_time()
    with TemporaryDirectory(prefix="marker-sort-", dir=work_directory) as work:
        db_path = Path(work) / "descriptor.sqlite"
        with sqlite3.connect(db_path) as db:
            db.execute("PRAGMA temp_store=FILE")
            db.execute("PRAGMA cache_size=-4096")
            _load_descriptor(db, evidence, identifier)
            extracted = monotonic()
            thresholds, support, filter_sql = _quantile(db, condition, percentile, subsamples)
            threshold, *replicate_cutoffs = thresholds
            quantile_done = monotonic()
            unique = db.execute(f"SELECT count(DISTINCT value) FROM observations WHERE {filter_sql}").fetchone()[0]
            count, finite, zeros = db.execute(
                "SELECT count(*), count(value), coalesce(sum(value=0),0) FROM observations"
            ).fetchone()
            ties = db.execute("SELECT count(*) FROM observations WHERE value=?", (threshold,)).fetchone()[0]
            replicates = []
            for replicate, (cutoff, diagnostic) in enumerate(zip(replicate_cutoffs, support[1:], strict=True), 1):
                usable = cutoff is not None and not (cutoff == 0 and operator == ">=")
                positives = db.execute(f"SELECT count(*) FROM observations WHERE value {operator} ?",
                                       (cutoff,)).fetchone()[0] if usable else None
                replicates.append(diagnostic | {"replicate": replicate, "threshold": cutoff, "usable": usable,
                                                "full_fit_positive_prevalence": positives / finite if usable else None})
            prevalence = [r["full_fit_positive_prevalence"] for r in replicates if r["usable"]]
            flags = []
            if support[0]["accounts"] < 10:
                flags.append("fewer_than_ten_calibration_accounts")
            if unique < 2:
                flags.append("fewer_than_two_distinct_calibration_values")
            if len(prevalence) < 8:
                flags.append("fewer_than_eight_usable_subsamples")
            if prevalence and max(prevalence) - min(prevalence) > 0.10:
                flags.append("prevalence_range_above_ten_percentage_points")
            if threshold == 0 and operator == ">=":
                flags.append("inclusive_upper_zero_unsupported")
            if threshold is None:
                flags.append("empty_calibration_slice")
            db.commit()
        storage = db_path.stat().st_size
    return {"marker_id": identifier, "type": "population", "calibration_slice": condition,
            "weighting": "account", "percentile": percentile, "operator": operator, "threshold": threshold,
            "lifetime": "temporary_profile" if fit.temporary else "training_candidate",
            "release_eligible": False, "fit_scope_sha256": fit.sha256, "descriptor_slice_sha256": evidence.sha256,
            "source_bindings": dict(evidence.source_bindings), "counts": support[0],
            "observed_rows": count, "finite_rows": finite, "zeros": zeros, "exact_ties": ties,
            "usable": threshold is not None and not flags, "flags": flags, "stability": replicates,
            "telemetry": {"extraction_wall_seconds": extracted - started,
                          "quantile_and_subsample_wall_seconds": quantile_done - extracted,
                          "wall_seconds": monotonic() - started, "cpu_seconds": process_time() - cpu,
                          "spill_bytes": storage}}


@dataclass(frozen=True, slots=True)
class FrozenMarkerRegistry:
    payload: bytes
    sha256: str

    @classmethod
    def bind(cls, rules, *, catalog_sha256, fit_scope_sha256, source_bindings, temporary):
        if not source_bindings or any(rule.get("fit_scope_sha256", fit_scope_sha256) != fit_scope_sha256
                                     for rule in rules.values()):
            raise ValueError("Thresholds do not share one authenticated marker fit scope")
        payload = document_bytes({"rules": rules, "catalog_sha256": catalog_sha256,
                                  "fit_scope_sha256": fit_scope_sha256, "source_bindings": source_bindings,
                                  "temporary": temporary, "release_eligible": False})
        return cls(payload, sha256(payload).hexdigest())

    def apply(self, expected_sha256, *, source_bindings, final=False):
        if sha256(self.payload).hexdigest() != self.sha256 or expected_sha256 != self.sha256:
            raise ValueError("Frozen marker registry digest differs")
        manifest = json.loads(self.payload)
        if manifest["source_bindings"] != source_bindings:
            raise ValueError("Frozen marker registry source identities differ")
        if final and not manifest["release_eligible"]:
            raise PermissionError("Profile and candidate thresholds cannot be activated for release")
        return manifest["rules"]


def score_markers(inputs, described, catalog, frozen, *, expected_sha256, source_bindings):
    """Score one shard with a pinned frozen registry, preserving nullable indications and support."""
    from audit import behavioral_marker_phase_b as phase_b, marker_phase_a_stats as stats

    rules = frozen.apply(expected_sha256, source_bindings=source_bindings)
    if json.loads(frozen.payload)["catalog_sha256"] != catalog.accepted_sha256:
        raise ValueError("Frozen marker registry refers to a different approved catalog")
    start, cpu = monotonic(), process_time()
    grids = {}
    for identifier, marker in described.descriptors.items():
        entry = catalog.entries[identifier]
        rule = _rule(catalog, entry)
        if rule["class"] == "population":
            calibrated = rules.get(identifier)
            if calibrated is None or not calibrated["usable"]:
                continue
            if calibrated["source_bindings"] != source_bindings or rule["operator"] != calibrated["operator"]:
                raise ValueError("Frozen marker calibration binding differs")
            rule["threshold"] = calibrated["threshold"]
        if entry["family"] in {"F0", "F1"}:
            current = _adapt(entry["phase_a_marker_id"], marker, inputs, rule)
        else:
            current = marker
        sample = stats.Sample.from_series(current.values)
        scores = stats.evaluate(sample.values, rule)
        keys = publication.key_table(current.values.index)
        pair = grids.setdefault(entry["grid"], (keys, keys))
        if not pair[0].select(keys.column_names).equals(keys):
            raise ValueError("Frozen marker descriptors disagree on ordered observation keys")
        evidence = phase_b._coverage(scores, current.supporting, keys, Counter())
        grids[entry["grid"]] = (pair[0].append_column(identifier, publication.score_array(scores)),
                                pair[1].append_column(identifier, evidence))
    return grids, {"wall_seconds": monotonic() - start, "cpu_seconds": process_time() - cpu}
