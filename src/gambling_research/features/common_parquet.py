"""Typed common session tables in coherent immutable Parquet generations."""

from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from itertools import groupby
import json
from math import isfinite
from numbers import Integral, Real
import os
from pathlib import Path
import platform
import re
import shutil
import stat
from tempfile import TemporaryDirectory
from typing import Iterable, Mapping
from uuid import uuid4

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .activity_topology import ACTIVITY_GAP_MINUTES, VERSION as TOPOLOGY_VERSION
from .common_data import validate_common_account
from .common_fields import FIELDS, IDENTITY_VERSION, PRIMARY_KEYS, SCHEMA_VERSION
from .monetary_export import EUR_DECIMAL_PRECISION, EUR_DECIMAL_SCALE
from .publication import (
    CURRENT, GENERATIONS, _replace_link, _writer_lock, feature_bundle_directory, file_sha256,
)


DICTIONARY = "schema_dictionary.json"
MANIFEST = "provenance.json"
MANIFEST_DIGEST = "provenance.sha256"
ROW_GROUP_SIZE = 8192
EUR_DECIMAL_TYPE = pa.decimal128(EUR_DECIMAL_PRECISION, EUR_DECIMAL_SCALE)
_INT64_MIN, _INT64_MAX = -(2**63), 2**63 - 1
_ARROW_TYPES = {
    "string": pa.string(),
    "int64": pa.int64(),
    "bool": pa.bool_(),
    "timestamp_ns_utc": pa.timestamp("ns", tz="UTC"),
    "float64": pa.float64(),
    "decimal128_38_2": EUR_DECIMAL_TYPE,
}
_REQUIRED_METADATA = {
    "dataset_identity", "identity_policy_version", "topology", "fx_snapshot",
    "source_fingerprints", "code_fingerprints", "scope", "coverage",
}
_MANIFEST_FIELDS = {"generation_id", "schema_version", "runtime", "row_counts", "artifacts_sha256"}


@dataclass(frozen=True, slots=True)
class CommonGeneration:
    directory: Path
    tables: dict[str, pa.Table]
    manifest: dict
    dictionary: dict


def parquet_schema(name: str) -> pa.Schema:
    """Return the explicit Arrow/Parquet schema for one common table."""
    return pa.schema(
        [pa.field(field, _ARROW_TYPES[spec["type"]], nullable=spec["nullable"])
         for field, spec in FIELDS[name].items()],
        metadata={"common_schema_version": SCHEMA_VERSION, "logical_table": f"common/{name}"},
    )


def _metadata_for(manifest: Mapping) -> dict:
    return {key: value for key, value in manifest.items() if key not in _MANIFEST_FIELDS}


def _check_metadata(metadata: Mapping) -> None:
    if not _REQUIRED_METADATA <= set(metadata) or _MANIFEST_FIELDS.intersection(metadata):
        raise ValueError("Common generation requires dataset, identity, topology, FX, fingerprints, scope and coverage metadata")
    if any(metadata[field] is None for field in _REQUIRED_METADATA):
        raise ValueError("Required common generation metadata cannot be null")
    topology, fx = metadata["topology"], metadata["fx_snapshot"]
    if (not isinstance(topology, Mapping) or topology.get("version") != TOPOLOGY_VERSION
            or topology.get("activity_gap_minutes") != ACTIVITY_GAP_MINUTES
            or type(topology.get("gaming_gap_minutes")) not in {int, float}
            or not isfinite(topology["gaming_gap_minutes"]) or topology["gaming_gap_minutes"] <= 0):
        raise ValueError("Invalid declared common topology or session gap parameters")
    if (not isinstance(fx, Mapping) or not isinstance(fx.get("version"), str)
            or not fx["version"] or not _is_digest(fx.get("sha256"))):
        raise ValueError("Common generation requires the fixed FX version and SHA-256 fingerprint")
    if metadata["identity_policy_version"] != IDENTITY_VERSION:
        raise ValueError("Common generation identity policy differs from the common schema")


def _training_only(metadata: Mapping) -> bool:
    scope = metadata["scope"]
    return (scope.get("kind") if isinstance(scope, Mapping) else scope) == "training_only_pilot"


def _check_split_binding(counts: Mapping, metadata: Mapping) -> None:
    players, splits = counts["players"], counts["splits"]
    if splits not in {0, players}:
        raise ValueError("Common split membership must cover every account or be empty")
    if splits and not metadata.get("split_manifest"):
        raise ValueError("Common splits require the separately locked split manifest identity")
    if _training_only(metadata) and (not 1 <= players <= 240 or not splits):
        raise ValueError("Training-only publication requires 1 to 240 assigned Training accounts")


def _check_account(tables: Mapping, seen: Mapping, metadata: Mapping) -> None:
    if set(tables) != set(FIELDS):
        raise ValueError("Common account must supply each recognized table")
    if tables["splits"]:
        validate_common_account(tables)
    else:
        validate_common_account({name: rows for name, rows in tables.items() if name != "splits"})
    player = tables["players"][0]
    topology = metadata["topology"]
    if player["fx_snapshot_version"] != metadata["fx_snapshot"]["version"]:
        raise ValueError("Common player FX version differs from the declared snapshot")
    if any(row["session_definition_version"] != topology["version"] for row in tables["sessions"]):
        raise ValueError("Common session version differs from the declared topology")
    if any(row["topology_version"] != topology["version"]
           or row["gaming_gap_minutes"] != topology["gaming_gap_minutes"] for row in tables["gaming_blocks"]):
        raise ValueError("Common gaming block differs from the declared topology or gaming gap")
    for name, key in PRIMARY_KEYS.items():
        for row in tables[name]:
            identifier = row[key]
            if identifier in seen[name]:
                raise ValueError(f"Duplicate primary key in common/{name}")
            seen[name].add(identifier)
    if _training_only(metadata):
        assignments = tables["splits"]
        if len(assignments) != 1 or assignments[0]["split"] != "train":
            raise ValueError("Training-only common generation contains a non-Training account")
    split_manifest = metadata.get("split_manifest")
    if isinstance(split_manifest, Mapping) and "split_version" in split_manifest:
        if any(row["split_version"] != split_manifest["split_version"] for row in tables["splits"]):
            raise ValueError("Common assignment version does not match the locked split")


def _strict_value(value, spec: Mapping):
    if value is None:
        if not spec["nullable"]:
            raise ValueError("Null in a required field")
        return None

    kind = spec["type"]
    if kind == "string" and not isinstance(value, str):
        raise TypeError("Expected a string")
    if kind == "bool" and not isinstance(value, bool):
        raise TypeError("Expected a Boolean")
    if kind == "int64":
        if not isinstance(value, Integral) or isinstance(value, bool):
            raise TypeError("Expected an integer without coercion")
        if not _INT64_MIN <= value <= _INT64_MAX:
            raise OverflowError("Integer does not fit int64")
        value = int(value)
    if kind == "timestamp_ns_utc":
        if isinstance(value, datetime):
            if value.utcoffset() != timedelta(0):
                raise ValueError("Expected a normalized UTC timestamp")
            value = pd.Timestamp(value).value
        if not isinstance(value, Integral) or isinstance(value, bool):
            raise TypeError("Expected UTC timestamp or integer nanoseconds")
        if not _INT64_MIN < value <= _INT64_MAX:
            raise OverflowError("UTC timestamp does not fit nanosecond precision")
        value = int(value)
    if kind == "float64":
        if not isinstance(value, Real) or isinstance(value, bool):
            raise TypeError("Expected a real number")
        if isinstance(value, Integral):
            value = int(value)
        if not isfinite(value) or float(value) != value:
            raise ValueError("Expected a finite, exactly representable Float64 value")
        value = float(value)
    if kind == "decimal128_38_2":
        if not isinstance(value, Decimal):
            raise TypeError("Expected a Decimal")
        if not value.is_finite() or value.as_tuple().exponent != -EUR_DECIMAL_SCALE:
            raise ValueError("Expected a finite Decimal with explicit two-decimal export precision")
        if len(value.as_tuple().digits) > EUR_DECIMAL_PRECISION:
            raise OverflowError("Decimal does not fit decimal128(38, 2)")

    allowed = spec["allowed"]
    if isinstance(allowed, (list, tuple)) and value not in allowed:
        raise ValueError("Field value is outside the declared categories")
    return value


def _make_table(name: str, rows: list[Mapping]) -> pa.Table:
    fields = FIELDS[name]
    schema = parquet_schema(name)
    columns = {field: [] for field in fields}
    for row in rows:
        if row.keys() != fields.keys():
            raise ValueError(f"Field names differ from the common/{name} schema")
        for field, spec in fields.items():
            try:
                columns[field].append(_strict_value(row[field], spec))
            except (TypeError, ValueError, OverflowError) as exc:
                raise type(exc)(f"Invalid common/{name}.{field}: {exc}") from exc
    return pa.Table.from_arrays(
        [pa.array(columns[field.name], type=field.type, safe=True) for field in schema], schema=schema,
    )


def _json_bytes(value) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _schema_dictionary() -> dict:
    ownership = {
        "sessions": {"player_id": "players.player_id"},
        "gaming_blocks": {"player_id": "players.player_id", "session_id": "sessions.session_id"},
        "session_links": {
            "player_id": "players.player_id", "from_session_id": "sessions.session_id",
            "to_session_id": "sessions.session_id",
        },
        "context": {
            "player_id": "players.player_id", "session_id": "sessions.session_id",
            "transition_id": "session_links.transition_id",
        },
        "outcomes": {"player_id": "players.player_id"},
        "splits": {"player_id": "players.player_id"},
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "tables": {
            f"common/{name}": {
                "primary_key": [PRIMARY_KEYS[name]],
                "foreign_keys": ownership.get(name, {}),
                "fields": [dict(spec, name=field, physical_type=str(_ARROW_TYPES[spec["type"]]))
                           for field, spec in fields.items()],
            }
            for name, fields in FIELDS.items()
        },
    }


def _table_file(name: str) -> str:
    return f"{name}.parquet"


def _required_artifacts() -> set[str]:
    return {DICTIONARY, *map(_table_file, FIELDS)}


def _runtime() -> dict:
    return {
        "python": platform.python_version(),
        "dependencies": {"pyarrow": pa.__version__, "pandas": pd.__version__, "numpy": np.__version__},
    }


def _stage_tables(stage: Path, accounts: Iterable[Mapping], metadata: Mapping) -> dict:
    seen = {name: set() for name in FIELDS}
    counts = dict.fromkeys(FIELDS, 0)
    with ExitStack() as stack:
        writers = {
            name: stack.enter_context(pq.ParquetWriter(stage / _table_file(name), parquet_schema(name), version="2.6"))
            for name in FIELDS
        }
        for supplied in accounts:
            if not FIELDS.keys() - {"splits"} <= supplied.keys() <= FIELDS.keys():
                raise ValueError("Missing or unknown common account table")
            tables = {name: supplied.get(name, []) for name in FIELDS}
            _check_account(tables, seen, metadata)
            for name, rows in tables.items():
                counts[name] += len(rows)
                for start in range(0, len(rows), ROW_GROUP_SIZE):
                    writers[name].write_table(_make_table(name, rows[start:start + ROW_GROUP_SIZE]))
    _check_split_binding(counts, metadata)
    return counts


def _verify_shape(name: str, parquet: pq.ParquetFile, expected_rows: int) -> None:
    if not parquet.schema_arrow.equals(parquet_schema(name), check_metadata=True):
        raise ValueError(f"Unexpected Parquet schema for common/{name}")
    if parquet.metadata.num_rows != expected_rows:
        raise ValueError(f"Unexpected Parquet row count for common/{name}")


def _activate(stage: Path, directory: Path, generation_id: str, scratch: Path) -> Path:
    with _writer_lock(directory):
        previous = feature_bundle_directory(directory)
        if previous != directory:
            if not (previous / DICTIONARY).is_file():
                raise ValueError("Output directory publishes a different kind of generation")
        elif (directory / MANIFEST).exists():
            raise ValueError("Output directory contains an unmanaged publication")
        generations = directory / GENERATIONS
        generations.mkdir(mode=0o700, exist_ok=True)
        if generations.is_symlink():
            raise ValueError("Common generations directory cannot be a symlink")
        relative = Path(GENERATIONS) / generation_id
        destination = directory / relative
        os.replace(stage, destination)
        try:
            _replace_link(relative.as_posix(), directory / CURRENT, scratch)
        finally:
            if feature_bundle_directory(directory) != destination:
                shutil.rmtree(destination)
    return destination


def publish_common(directory: Path, accounts: Iterable[Mapping], *, metadata: Mapping) -> Path:
    """Validate and stage complete account batches, then activate one generation."""
    _check_metadata(metadata)
    directory = Path(directory)
    if directory.is_symlink():
        raise ValueError("Common output directory cannot be a symlink")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    generation_id = uuid4().hex
    with TemporaryDirectory(prefix=".stage-", dir=directory) as work:
        scratch = Path(work)
        stage = scratch / "generation"
        stage.mkdir(mode=0o700)
        counts = _stage_tables(stage, accounts, metadata)
        (stage / DICTIONARY).write_bytes(_json_bytes(_schema_dictionary()))
        for name, count in counts.items():
            with pq.ParquetFile(stage / _table_file(name)) as parquet:
                _verify_shape(name, parquet, count)
        manifest_bytes = _json_bytes({
            **metadata,
            "generation_id": generation_id,
            "schema_version": SCHEMA_VERSION,
            "runtime": _runtime(),
            "row_counts": counts,
            "artifacts_sha256": {name: file_sha256(stage / name) for name in sorted(_required_artifacts())},
        })
        (stage / MANIFEST).write_bytes(manifest_bytes)
        (stage / MANIFEST_DIGEST).write_text(sha256(manifest_bytes).hexdigest() + "\n", encoding="ascii")
        return _activate(stage, directory, generation_id, scratch)


def _read_regular(path: Path) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError(f"Invalid common artifact: {path.name}")
            return handle.read()
    except OSError as exc:
        raise ValueError(f"Missing or inaccessible common artifact: {path.name}") from exc


def _verified_bytes(path: Path, digest: str) -> bytes:
    payload = _read_regular(path)
    if sha256(payload).hexdigest() != digest:
        raise ValueError(f"Common artifact SHA-256 mismatch: {path.name}")
    return payload


def _read_table(path: Path, name: str, digest: str, expected_count: int | None = None) -> pa.Table:
    # Arrow reads the exact immutable byte string whose digest was checked.
    payload = _verified_bytes(path, digest)
    with pq.ParquetFile(pa.BufferReader(payload)) as parquet:
        count = parquet.metadata.num_rows if expected_count is None else expected_count
        _verify_shape(name, parquet, count)
        table = parquet.read()
    for field, column in zip(table.schema, table.columns, strict=True):
        if not field.nullable and column.null_count:
            raise ValueError(f"Unexpected nulls in common/{name}.{field.name}")
    return table


def _records(table: pa.Table):
    for batch in table.to_batches(max_chunksize=ROW_GROUP_SIZE):
        yield from batch.to_pylist()


def _verify_relations(tables: Mapping, metadata: Mapping) -> None:
    # Groups are streamed in publisher order. At most one Python row group per
    # table and the current account's records need to be decoded for validation.
    grouped = {
        name: groupby(_records(table), key=lambda row: row["player_id"])
        for name, table in tables.items() if name != "players"
    }
    pending = {name: next(iterator, None) for name, iterator in grouped.items()}
    seen = {name: set() for name in FIELDS}
    for player in _records(tables["players"]):
        account = {"players": [player]}
        for name, group in pending.items():
            if group is not None and group[0] == player["player_id"]:
                account[name] = list(group[1])
                pending[name] = next(grouped[name], None)
            else:
                account[name] = []
        _check_account(account, seen, metadata)
        for name, rows in account.items():
            for row in rows:
                for field, spec in FIELDS[name].items():
                    _strict_value(row[field], spec)
    if any(group is not None for group in pending.values()):
        raise ValueError("Orphaned or out-of-order common account records")


def _check_manifest(manifest: dict, directory: Path) -> None:
    if (not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION
            or manifest.get("generation_id") != directory.name):
        raise ValueError("Invalid common publication manifest or generation identity")
    expected = manifest.get("artifacts_sha256")
    if (not isinstance(expected, dict) or set(expected) != _required_artifacts()
            or any(not _is_digest(digest) for digest in expected.values())):
        raise ValueError("Invalid common artifact manifest")
    counts = manifest.get("row_counts")
    if (not isinstance(counts, dict) or set(counts) != set(FIELDS)
            or any(type(n) is not int or n < 0 for n in counts.values())):
        raise ValueError("Invalid common manifest row counts")
    metadata = _metadata_for(manifest)
    _check_metadata(metadata)
    _check_split_binding(counts, metadata)


def _is_digest(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def read_common(directory: Path) -> CommonGeneration:
    """Read all common tables from one pinned generation and verify joins."""
    directory = Path(directory)
    pinned = feature_bundle_directory(directory)
    if pinned == directory:
        raise ValueError("No activated common generation")
    digest = _read_regular(pinned / MANIFEST_DIGEST).decode("ascii").strip()
    manifest = json.loads(_verified_bytes(pinned / MANIFEST, digest))
    _check_manifest(manifest, pinned)
    digests = manifest["artifacts_sha256"]
    dictionary = json.loads(_verified_bytes(pinned / DICTIONARY, digests[DICTIONARY]))
    if dictionary != json.loads(_json_bytes(_schema_dictionary())):
        raise ValueError("Common schema dictionary differs from the declared schema")
    tables = {
        name: _read_table(pinned / _table_file(name), name, digests[_table_file(name)], manifest["row_counts"][name])
        for name in FIELDS
    }
    _verify_relations(tables, _metadata_for(manifest))
    return CommonGeneration(pinned, tables, manifest, dictionary)


def _validate_split_rows(rows: list[Mapping]) -> None:
    seen = set()
    versions = set()
    for row in rows:
        player = row["player_id"]
        if not _is_digest(player) or player in seen:
            raise ValueError("Invalid or duplicate research account in the standalone split manifest")
        if not row["split_version"].strip():
            raise ValueError("Split manifest requires a split version")
        seen.add(player)
        versions.add(row["split_version"])
    if len(versions) != 1:
        raise ValueError("Standalone split manifest requires one split version")


def write_split_parquet(path: Path, rows: Iterable[Mapping]) -> None:
    """Write the complete membership table to a caller-owned staging file."""
    records = list(rows)
    table = _make_table("splits", records)
    _validate_split_rows(records)
    with Path(path).open("xb") as handle:
        pq.write_table(table, handle, version="2.6", row_group_size=ROW_GROUP_SIZE)


def read_split_parquet(path: Path, *, expected_sha256: str) -> pa.Table:
    """Read exact verified bytes of the separately locked membership table."""
    table = _read_table(Path(path), "splits", expected_sha256)
    records = table.to_pylist()
    _validate_split_rows(records)
    for row in records:
        _strict_value(row["split"], FIELDS["splits"]["split"])
    return table
