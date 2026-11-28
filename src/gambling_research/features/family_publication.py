"""Typed feature families bound to the accepted common observation keys."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .common_parquet import (
    MANIFEST, MANIFEST_DIGEST, ROW_GROUP_SIZE, CommonGeneration, _ARROW_TYPES,
    _is_digest, _json_bytes, _read_regular, _runtime, _strict_value, _verified_bytes,
)
from .monetary_export import export_eur_aggregate
from .publication import (
    CURRENT, GENERATIONS, _replace_link, _writer_lock, feature_bundle_directory, file_sha256,
)


DICTIONARY = "feature_dictionary.json"
_FORMAT = "session-feature-family-v1"
_TABLE_KEYS = {
    "states": "session_id",
    "transitions": "transition_id",
    "state_coverage": "session_id",
    "transition_coverage": "transition_id",
}
_COMMON_PROJECTIONS = {
    "players": ("player_id",),
    "splits": ("player_id", "split", "split_version"),
    "sessions": ("player_id", "session_id"),
    "session_links": ("player_id", "transition_id", "structurally_eligible"),
}
_PREDICTORS = {"states", "transitions"}
_NUMERIC_TYPES = {"int64", "float64", "decimal128_38_2"}
_FIELD_TYPES = _NUMERIC_TYPES | {"bool", "string", "list_string"}
_LIST_STRING = pa.list_(pa.field("element", pa.string(), nullable=False))
_DERIVED = {
    "format_version", "generation_id", "common_generation", "locked_split_sha256", "scope",
    "runtime", "row_counts", "artifacts_sha256", "document_names",
}


@dataclass(frozen=True, slots=True)
class FamilyGeneration:
    directory: Path
    tables: dict[str, pa.Table]
    manifest: dict
    dictionary: dict
    documents: dict


def _schema(key, fields):
    if key not in _TABLE_KEYS.values() or set(fields) & {"player_id", "session_id", "transition_id"}:
        raise ValueError("Invalid family observation key or payload field names")
    columns = [pa.field(name, pa.string(), nullable=False) for name in ("player_id", key)]
    for name, spec in fields.items():
        if spec["type"] not in _FIELD_TYPES or type(spec["nullable"]) is not bool:
            raise ValueError(f"Invalid physical declaration for family field {name}")
        physical = _LIST_STRING if spec["type"] == "list_string" else _ARROW_TYPES[spec["type"]]
        columns.append(pa.field(name, physical, nullable=spec["nullable"]))
    return pa.schema(columns)


def encode_table(key, fields, rows) -> pa.Table:
    """Encode the family payload, applying the final monetary export boundary."""
    schema = _schema(key, fields)
    specs = {name: dict(spec, allowed=spec.get("allowed")) for name, spec in fields.items()}
    columns = {name: [] for name in schema.names}
    for row in rows:
        if row.keys() != columns.keys():
            raise ValueError("Family row fields differ from the declared schema")
        for name in ("player_id", key):
            value = row[name]
            if not _is_digest(value):
                raise ValueError(f"Invalid research key in family field {name}")
            columns[name].append(value)
        for name, spec in specs.items():
            value = row[name]
            try:
                if spec["type"] == "decimal128_38_2":
                    value = export_eur_aggregate(value, spec["rounding"])
                if spec["type"] == "list_string" and value is not None:
                    if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) for item in value):
                        raise TypeError("Expected a list of strings")
                columns[name].append(_strict_value(value, spec))
            except (TypeError, ValueError, OverflowError) as exc:
                raise type(exc)(f"Invalid family field {name}: {exc}") from exc
    return pa.Table.from_arrays(
        [pa.array(columns[field.name], type=field.type, safe=True) for field in schema],
        schema=schema,
    )


def _metadata_check(metadata):
    if any(not isinstance(metadata.get(name), str) or not metadata[name].strip()
           for name in ("family", "family_version")):
        raise ValueError("Family identity and version are required")
    if not isinstance(metadata.get("configuration"), dict):
        raise ValueError("Family configuration must be a JSON object")
    for name in ("source_fingerprints", "fitted_artifact_dependencies"):
        if name == "fitted_artifact_dependencies" and name not in metadata:
            continue
        fingerprints = metadata.get(name)
        if (not isinstance(fingerprints, dict) or (name == "source_fingerprints" and not fingerprints)
                or not all(isinstance(key, str) and key and _is_digest(value)
                           for key, value in fingerprints.items())):
            raise ValueError(f"Invalid family metadata {name}")


def _read_manifest(directory):
    fingerprint = _read_regular(directory / MANIFEST_DIGEST).decode("ascii").strip()
    if not _is_digest(fingerprint):
        raise ValueError("Invalid generation manifest digest")
    return json.loads(_verified_bytes(directory / MANIFEST, fingerprint)), fingerprint


def _common_binding(common):
    if not isinstance(common, CommonGeneration):
        raise TypeError("Family publication requires a verified common generation")
    manifest, fingerprint = _read_manifest(common.directory)
    if manifest != common.manifest or manifest.get("generation_id") != common.directory.name:
        raise ValueError("Common generation manifest changed or differs from the supplied generation")
    split = manifest.get("split_manifest")
    if not isinstance(split, dict) or not _is_digest(split.get("sha256")):
        raise ValueError("Family publication requires a locked split fingerprint")
    projections = {}
    for name, columns in _COMMON_PROJECTIONS.items():
        filename = f"{name}.parquet"
        digest = manifest["artifacts_sha256"].get(filename)
        if not _is_digest(digest):
            raise ValueError(f"Missing common artifact digest for {name}")
        payload = _verified_bytes(common.directory / filename, digest)
        with pq.ParquetFile(pa.BufferReader(payload)) as parquet:
            projection = parquet.read(columns=columns)
        if not projection.equals(common.tables[name].select(columns)):
            raise ValueError(f"Cached common {name} projection differs from the verified artifact")
        projections[name] = projection

    players = projections["players"]["player_id"].to_pylist()
    assignments = projections["splits"]
    if assignments["player_id"].to_pylist() != players or not players:
        raise ValueError("Locked split must cover the complete common account roster in order")
    scope = manifest["scope"]
    kind = scope.get("kind") if isinstance(scope, dict) else scope
    if kind == "training_only_pilot" and any(value != "train" for value in assignments["split"].to_pylist()):
        raise ValueError("Family pilot contains a non-Training account")
    binding = {
        "common_generation": {"id": manifest["generation_id"], "sha256": fingerprint},
        "locked_split_sha256": split["sha256"],
        "scope": scope,
    }
    links = projections["session_links"]
    expected = {"session_id": projections["sessions"],
                "transition_id": links.filter(links["structurally_eligible"])}
    return binding, expected


def _dictionary(table_specs, metadata):
    if set(table_specs) != set(_TABLE_KEYS):
        raise ValueError("Family must provide states, transitions and both coverage tables")
    tables = {}
    for name, (key, fields) in table_specs.items():
        if key != _TABLE_KEYS[name]:
            raise ValueError(f"Incorrect common observation key for {name}")
        schema = _schema(key, fields)
        role = "predictor" if name in _PREDICTORS else "diagnostic"
        descriptions = [
            {"name": column, "role": "key", "type": "string", "physical_type": "string",
             "nullable": False, "unit": "key", "definition": f"Accepted common {column}"}
            for column in ("player_id", key)
        ]
        for field, spec in fields.items():
            required = {"definition", "unit"}
            if role == "predictor":
                required.update(("null_rule", "zero_rule"))
                if spec["type"] not in _NUMERIC_TYPES:
                    raise ValueError(f"Nonnumerical predictor field {field}")
            if spec["type"] == "decimal128_38_2":
                required.add("rounding")
            if not required <= set(spec):
                raise ValueError(f"Incomplete family dictionary for {field}")
            descriptions.append(dict(spec, name=field, role=role, physical_type=str(schema.field(field).type)))
        tables[name] = {"primary_key": ["player_id", key], "fields": descriptions}
    return {"family": metadata["family"], "family_version": metadata["family_version"], "tables": tables}


def _check_table(table, schema, name):
    if not isinstance(table, pa.Table) or not table.schema.equals(schema, check_metadata=True):
        raise ValueError(f"Family Parquet schema does not match the declaration for {name}")
    table.validate(full=True)
    for field, column in zip(schema, table.columns, strict=True):
        if not field.nullable and column.null_count:
            raise ValueError(f"Unexpected nulls in {name}.{field.name}")
        if pa.types.is_floating(field.type) and pc.any(pc.invert(pc.is_finite(column))).as_py():
            raise ValueError(f"Nonfinite values in {name}.{field.name}")
        if pa.types.is_list(field.type) and pc.list_flatten(column).null_count:
            raise ValueError(f"Unexpected null list elements in {name}.{field.name}")


def _check_alignment(expected, table_specs, tables):
    if set(tables) != set(table_specs):
        raise ValueError("Family tables differ from the declared table set")
    for name, (key, fields) in table_specs.items():
        table = tables[name]
        _check_table(table, _schema(key, fields), name)
        if not all(table[column].equals(expected[key][column]) for column in ("player_id", key)):
            raise ValueError(f"Incorrect common observation keys or row order in {name}")


def _document_names(names):
    if any(not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*\.json", name)
           or name in {DICTIONARY, MANIFEST} for name in names):
        raise ValueError("Invalid or reserved family document name")
    return sorted(names)


def _activate(stage, directory, generation_id, scratch, family):
    with _writer_lock(directory):
        previous = feature_bundle_directory(directory)
        if previous != directory:
            manifest, _ = _read_manifest(previous)
            if manifest.get("format_version") != _FORMAT or manifest.get("family") != family:
                raise ValueError("Output directory publishes a different generation type or family")
        elif (directory / MANIFEST).exists():
            raise ValueError("Output directory contains an unmanaged publication")
        relative = Path(GENERATIONS) / generation_id
        destination = directory / relative
        destination.parent.mkdir(mode=0o700, exist_ok=True)
        if destination.parent.is_symlink():
            raise ValueError("Generation directory cannot be a symlink")
        os.replace(stage, destination)
        try:
            _replace_link(relative.as_posix(), directory / CURRENT, scratch)
        finally:
            if feature_bundle_directory(directory) != destination:
                shutil.rmtree(destination)
    return destination


def publish_family(directory, common, table_specs, tables, *, metadata, documents) -> Path:
    """Publish a coherent feature family aligned to an already verified common generation."""
    _metadata_check(metadata)
    if set(metadata) & _DERIVED:
        raise ValueError("Family metadata attempts to override generation provenance")
    binding, expected = _common_binding(common)
    dictionary = _dictionary(table_specs, metadata)
    _check_alignment(expected, table_specs, tables)
    document_names = _document_names(documents)
    directory = Path(directory)
    if directory.is_symlink() or directory.resolve().is_relative_to(Path(__file__).resolve().parents[3] / "data/raw"):
        raise ValueError("Use a family output directory outside the raw data tree")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    generation_id = uuid4().hex
    with TemporaryDirectory(prefix=".stage-", dir=directory) as work:
        scratch = Path(work)
        stage = scratch / "generation"
        stage.mkdir(mode=0o700)
        for name, table in tables.items():
            pq.write_table(table, stage / f"{name}.parquet", version="2.6", row_group_size=ROW_GROUP_SIZE)
        (stage / DICTIONARY).write_bytes(_json_bytes(dictionary))
        for name in document_names:
            (stage / name).write_bytes(_json_bytes(documents[name]))
        artifacts = {path.name: file_sha256(path) for path in sorted(stage.iterdir())}
        manifest = {
            **metadata, **binding,
            "format_version": _FORMAT,
            "generation_id": generation_id,
            "runtime": _runtime(),
            "row_counts": {name: table.num_rows for name, table in tables.items()},
            "document_names": document_names,
            "artifacts_sha256": artifacts,
        }
        payload = _json_bytes(manifest)
        (stage / MANIFEST).write_bytes(payload)
        (stage / MANIFEST_DIGEST).write_text(sha256(payload).hexdigest() + "\n", encoding="ascii")
        _read_generation(stage, table_specs, binding, expected, generation_id)
        return _activate(stage, directory, generation_id, scratch, metadata["family"])


def _read_generation(directory, table_specs, binding, expected, generation_id):
    manifest, _ = _read_manifest(directory)
    if (not isinstance(manifest, dict) or manifest.get("format_version") != _FORMAT
            or manifest.get("generation_id") != generation_id):
        raise ValueError("Invalid family generation identity or format")
    _metadata_check(manifest)
    if any(manifest.get(key) != value for key, value in binding.items()):
        raise ValueError("Family does not match the pinned common generation or locked split")
    document_names = manifest.get("document_names")
    if (not isinstance(document_names, list) or document_names != _document_names(document_names)
            or len(set(document_names)) != len(document_names)):
        raise ValueError("Invalid family document inventory")
    artifacts = manifest.get("artifacts_sha256")
    if (not isinstance(artifacts, dict)
            or set(artifacts) != {DICTIONARY, *document_names, *(f"{name}.parquet" for name in table_specs)}
            or not all(_is_digest(digest) for digest in artifacts.values())):
        raise ValueError("Invalid family artifact manifest")
    dictionary = json.loads(_verified_bytes(directory / DICTIONARY, artifacts[DICTIONARY]))
    if dictionary != json.loads(_json_bytes(_dictionary(table_specs, manifest))):
        raise ValueError("Family dictionary does not match the supplied contract")
    documents = {
        name: json.loads(_verified_bytes(directory / name, artifacts[name])) for name in document_names
    }
    tables = {}
    for name in table_specs:
        filename = f"{name}.parquet"
        payload = _verified_bytes(directory / filename, artifacts[filename])
        with pq.ParquetFile(pa.BufferReader(payload)) as parquet:
            tables[name] = parquet.read()
    if {name: table.num_rows for name, table in tables.items()} != manifest.get("row_counts"):
        raise ValueError("Family row counts do not match the generation manifest")
    _check_alignment(expected, table_specs, tables)
    return FamilyGeneration(directory, tables, manifest, dictionary, documents)


def read_family(directory, common, table_specs) -> FamilyGeneration:
    """Verify and decode one pinned family generation against the accepted common keys."""
    directory = Path(directory)
    pinned = feature_bundle_directory(directory)
    if pinned == directory:
        raise ValueError("No activated family generation")
    binding, expected = _common_binding(common)
    return _read_generation(pinned, table_specs, binding, expected, pinned.name)
