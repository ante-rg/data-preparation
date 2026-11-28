"""Read the bounded, authenticated Phase B marker publication."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from gambling_research.features.publication import file_sha256


VERSION = "behavioral-markers-phase-b-v1"
VALUES = pa.int8()
STATUS = pa.struct([
    pa.field("evaluability", pa.string(), nullable=False),
    pa.field("null_reasons", pa.list_(pa.string()), nullable=False),
    pa.field("evidence", pa.map_(pa.string(), pa.string()), nullable=False),
])
CONCEPT_COLUMNS = {
    "MOTIF_PRESENT": ("state", "presence"),
    "MOTIF_APPEARANCE": ("transition", "appearance"),
    "MOTIF_DISAPPEARANCE": ("transition", "disappearance"),
}


def read_json(path):
    return json.loads(path.read_bytes())


def key_table(index):
    return pa.table({
        name: pa.array(index.get_level_values(name),
                       type=pa.int64() if name == "comparison_ordinal" else pa.string())
        for name in index.names
    })


def observation_keys(pilot, scope):
    common = pilot.inputs["common"]
    if scope in {"state", "session_history"}:
        return key_table(common["sessions"].index)
    if scope == "transition":
        return key_table(common["adjacent_links"].index)
    if scope.startswith("destination_history/"):
        from audit.marker_candidates_f01 import HISTORY_SCOPE_KEYS

        context = scope.split("/", 1)[1]
        key = HISTORY_SCOPE_KEYS[context]
        history = pilot.inputs["history"]
        rows = history.loc[history["scope"].eq(context)].rename(columns={"observation_id": key})
        return key_table(rows.set_index(["player_id", key, "comparison_ordinal"], verify_integrity=True).index)
    raise ValueError(f"Unknown marker observation scope: {scope}")


def grid_identity(representation, scope):
    return f"{representation}:{scope}"


def score_array(scores):
    if not np.isin(scores, [-1, 0, 1]).all():
        raise ValueError("Invalid marker score")
    return pa.array(scores, mask=scores == -1, type=VALUES)


def validate_scores(field, column):
    if field.type != VALUES or not field.nullable or any(value not in (None, 0, 1) for value in column.to_pylist()):
        raise ValueError(f"Invalid nullable marker column: {field.name}")


def table_sha256(table):
    """Fingerprint canonical Arrow values and ordered keys without retaining them in JSON."""
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table.combine_chunks())
    return sha256(sink.getvalue()).hexdigest()



def alias_values_sha256(keys, column):
    # Arrow buffers can contain different hidden bytes under the same null bitmap.
    canonical = pa.array(column.to_pylist(), type=VALUES)
    return table_sha256(keys.append_column("score", canonical))


def _read_file(directory, name, digest):
    path = directory / name
    if Path(name).name != name or path.is_symlink() or not path.is_file() or file_sha256(path) != digest:
        raise ValueError(f"Marker artifact fingerprint differs: {name}")
    return path


def f3_binding(pilot, definition):
    variant = definition["representation"]
    scope, metric = CONCEPT_COLUMNS[definition["concept_id"]]
    if definition["scope"] != scope:
        raise ValueError("F3 marker scope differs from the source statistic")
    data = pilot.inputs[variant]
    vocabulary = data["documents"]["vocabulary.json"]
    motif = definition["motif"]
    config = data["manifest"]["configuration"]
    if (motif not in vocabulary
            or config["matching"] != definition["matching_policy"]
            or config["token_policy"] != definition["token_policy"]):
        raise ValueError("F3 source vocabulary or token policy differs")
    vocabulary_sha = pilot.provenance["f3_vocabulary_sha256"][variant]
    if vocabulary_sha != definition["vocabulary_sha256"]:
        raise ValueError("F3 source vocabulary fingerprint differs")
    name = f"{motif['id']}_{metric}"
    frame = data[scope]
    keys = key_table(frame.index)
    if name not in frame or not keys.equals(observation_keys(pilot, scope)):
        raise ValueError("F3 source column or observation keys differ")
    return {
        "kind": "f3_reference", "family": "F3", "variant": variant, "scope": scope,
        "source_column": name, "motif": motif, "token_policy": config["token_policy"],
        "tokenization_configuration": config, "matching_policy": config["matching"],
        "vocabulary_sha256": vocabulary_sha,
        "frozen_vocabulary_set_sha256": pilot.provenance["f3_freeze_sha256"],
        "publication_sha256": pilot.provenance["family_manifests"][variant],
        "ordered_keys_sha256": table_sha256(keys),
    }


@dataclass
class MarkerBundle:
    """A verified marker generation with resolved physical and logical columns."""

    manifest: dict
    dictionary: dict
    values: dict
    coverage: dict

    def read(self, representation, scope, marker_ids=None, *, coverage=False):
        key = grid_identity(representation, scope)
        table = (self.coverage if coverage else self.values)[key]
        if marker_ids is None:
            return table
        keys = self.dictionary["grids"][key]["keys"]
        if not set(marker_ids) <= (set(table.column_names) - set(keys)):
            raise KeyError("Marker is not part of the requested representation")
        return table.select([*keys, *marker_ids])


def _resolve_f3(binding, definition, pilot):
    actual = f3_binding(pilot, definition)
    if binding != actual:
        raise ValueError("F3 reference binding differs from the authenticated publication")
    frame = pilot.inputs[binding["variant"]][binding["scope"]]
    series = frame[binding["source_column"]]
    if not series.dropna().isin([0, 1]).all():
        raise ValueError("F3 source has values outside the marker domain")
    return pa.array(series, type=VALUES, from_pandas=True)


def _resolve_alias(binding, definition, primary, column, keys, pilot, registry):
    target = primary["storage"]
    if binding["values_sha256"] != alias_values_sha256(keys, column):
        raise ValueError("Alias values or ordered keys differ")
    if binding["kind"] == "f3_pilot_alias":
        reference = binding["source"]
        candidate = _resolve_f3(reference, definition, pilot)
        if (pilot.provenance["f3_equivalences"].get(reference["variant"]) != target["variant"]
                or reference["vocabulary_sha256"] != target["vocabulary_sha256"]
                or reference["source_column"] != target["source_column"]
                or not column.equals(pa.chunked_array([candidate]))):
            raise ValueError("F3 sensitivity equivalence differs")
    elif binding["kind"] in {"occupancy_alias", "loss_threshold_alias"}:
        rule = registry["rules"][definition["rule_id"]]
        primary_rule = registry["rules"][primary["rule_id"]]
        if binding["kind"] == "occupancy_alias":
            valid = (definition["representation"] == primary["representation"]
                     and definition["scope"] == primary["scope"] == "transition"
                     and definition["funding"] == primary["funding"]
                     and definition["frozen_model_sha256"] == primary["frozen_model_sha256"]
                     and {definition["frozen_model_state"], primary["frozen_model_state"]} == {1, 2}
                     and definition["minimum_evidence"] == primary["minimum_evidence"]
                     and {rule["operator"], primary_rule["operator"]} == {">=", "<="}
                     and {rule["threshold"], primary_rule["threshold"]} == {0.10, -0.10})
        else:
            valid = (definition["representation"] == primary["representation"]
                     and definition["scope"] == primary["scope"] == "state"
                     and definition["funding"] == primary["funding"]
                     and {definition["concept_id"], primary["concept_id"]} == {"LOSS_STREAK", "LONG_LOSS_STREAK"}
                     and rule["operator"] == primary_rule["operator"] == ">="
                     and rule["threshold"] == primary_rule["threshold"] == 10
                     and definition["minimum_evidence"] == primary["minimum_evidence"])
        if not valid:
            raise ValueError("Algebraic or threshold alias has incompatible rules")
    else:
        raise ValueError("Unknown marker alias type")
    return column


def _read_generation(directory, pilot, *, expected_manifest_sha256=None):
    manifest_path = directory / "manifest.json"
    receipt = directory / "manifest.sha256"
    if directory.is_symlink() or manifest_path.is_symlink() or receipt.is_symlink():
        raise ValueError("Marker generation must use regular files")
    actual = file_sha256(manifest_path)
    if receipt.read_text().strip() != actual or (expected_manifest_sha256 and actual != expected_manifest_sha256):
        raise ValueError("Marker manifest fingerprint differs")
    manifest = read_json(manifest_path)
    if manifest["version"] != VERSION or manifest["input_provenance"] != pilot.provenance:
        raise ValueError("Marker generation differs from the authenticated Training pilot")
    artifacts = {name: _read_file(directory, name, pin) for name, pin in manifest["artifacts_sha256"].items()}
    if {path.name for path in directory.iterdir()} != set(artifacts) | {"manifest.json", "manifest.sha256"}:
        raise ValueError("Unexpected marker generation inventory")
    dictionary = read_json(artifacts["marker_dictionary.json"])
    registry = read_json(artifacts["threshold_registry.json"])
    selection = read_json(artifacts["selection_manifest.json"])
    if (dictionary["version"] != VERSION or registry["version"] != VERSION or selection["version"] != VERSION
            or registry["selection_sha256"] != manifest["artifacts_sha256"]["selection_manifest.json"]):
        raise ValueError("Marker selection or registry version differs")

    coverages, columns, expected_keys = {}, {}, {}
    definitions = dictionary["markers"]
    for name, layout in dictionary["grids"].items():
        if name != grid_identity(layout["representation"], layout["scope"]):
            raise ValueError("Marker grid identity differs")
        keys = expected_keys[name] = observation_keys(pilot, layout["scope"])
        names = list(layout["markers"])
        if layout["keys"] != keys.column_names or not names or len(set(names)) != len(names):
            raise ValueError("Marker grid key or column inventory differs")
        for ident in names:
            definition = definitions[ident]
            if definition["grid"] != name or definition["rule_id"] not in registry["rules"]:
                raise ValueError("Marker registry entry differs from its grid")
        file = layout["values_path"]
        table = pq.read_table(artifacts[file]) if file else keys
        expected_physical = [ident for ident in names if definitions[ident]["storage"]["kind"] == "physical"]
        if table.column_names != [*keys.column_names, *expected_physical] or not table.select(keys.column_names).equals(keys):
            raise ValueError(f"Marker table keys or physical schema differ: {name}")
        for ident in expected_physical:
            validate_scores(table.schema.field(ident), table[ident])
            columns[ident] = table[ident]
        coverage = pq.read_table(artifacts[layout["coverage_path"]])
        if (coverage.column_names != [*keys.column_names, *names]
                or not coverage.select(keys.column_names).equals(keys)
                or any(not coverage[ident].type.equals(STATUS) or coverage[ident].null_count for ident in names)):
            raise ValueError(f"Marker coverage table schema or keys differ: {name}")
        coverages[name] = coverage

    for ident, definition in definitions.items():
        if definition["storage"]["kind"] == "f3_reference":
            columns[ident] = pa.chunked_array([_resolve_f3(definition["storage"], definition, pilot)])

    values = {}
    for name, layout in dictionary["grids"].items():
        keys = expected_keys[name]
        table = keys
        for ident in layout["markers"]:
            definition = definitions[ident]
            binding = definition["storage"]
            if ident in columns:
                column = columns[ident]
            else:
                primary = definitions[binding["target_marker_id"]]
                column = _resolve_alias(binding, definition, primary, columns[binding["target_marker_id"]],
                                        keys, pilot, registry)
            statuses = coverages[name][ident].combine_chunks().field("evaluability").to_pylist()
            if any(status != ("unresolved" if score is None else "present" if score else "evaluated_absence")
                   for score, status in zip(column.to_pylist(), statuses, strict=True)):
                raise ValueError(f"Marker coverage evaluability differs: {ident}")
            table = table.append_column(pa.field(ident, VALUES, nullable=True), column)
        values[name] = table
    return MarkerBundle(manifest, dictionary, values, coverages)


def open_markers(directory, *, expected_manifest_sha256=None):
    """Verify the published bundle and its exact numerical dependencies once."""
    from audit.marker_phase_a_inputs import authenticate

    return _read_generation(Path(directory) / "bundle", authenticate(),
                            expected_manifest_sha256=expected_manifest_sha256)


def read_markers(directory, representation, scope, marker_ids=None, *, coverage=False,
                 expected_manifest_sha256=None):
    """Read a typed family-specific grid with references and aliases materialized."""
    return open_markers(directory, expected_manifest_sha256=expected_manifest_sha256).read(
        representation, scope, marker_ids, coverage=coverage)
