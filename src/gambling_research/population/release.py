"""Publish and read authenticated partition-scoped population Parquet data."""

from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import file_digest, sha256
import json
from pathlib import Path
import os
import re
import shutil
import sqlite3
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from gambling_research.features.common_parquet import ROW_GROUP_SIZE
from gambling_research.features.marker_publication import table_sha256, validate_scores
from gambling_research.features.publication import (
    CURRENT, GENERATIONS, _replace_link, _writer_lock, feature_bundle_directory, file_sha256,
)
from .scope import APPROVED_APPLICATION, APPROVED_TRAINING_FREEZE, fingerprint


_FORMAT = "population-partition-release-v1"
_ROLES = frozenset({"features", "markers", "coverage", "history"})
_IDENT = re.compile(r"[A-Za-z0-9_.-]+")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_KEYS = {"player_id", "session_id", "transition_id", "comparison_ordinal"}
_RESERVED = _KEYS | {"split", "split_version", "source_package", "source_sha256",
                    "outcome", "outcomes", "self_exclusion", "account_id", "observation_id"}


def _json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def _digest(value):
    return isinstance(value, str) and bool(_DIGEST.fullmatch(value))


def _name(value):
    if not isinstance(value, str) or not _IDENT.fullmatch(value) or value in {".", ".."}:
        raise ValueError("Invalid release component name")
    return value


def _scope(value):
    if not isinstance(value, str):
        raise ValueError("Invalid observation scope")
    return "/".join(_name(piece) for piece in value.split("/"))


def _artifact_name(name):
    if not isinstance(name, str) or not name or name.startswith("/"):
        raise ValueError("Release artifacts require relative paths")
    return tuple(_name(piece) for piece in name.split("/"))


@contextmanager
def _regular(root, relative):
    """Open a regular file without following a symlink in the artifact path."""
    parts = _artifact_name(relative)
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    directory = os.open(root, flags)
    try:
        for part in parts[:-1]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError("Release artifact must be a regular file")
            yield source
    finally:
        os.close(directory)


@contextmanager
def _verified(root, record):
    if not isinstance(record, dict) or not _digest(record.get("sha256")):
        raise ValueError("Invalid release artifact identity")
    try:
        with _regular(root, record["path"]) as source:
            identity = os.fstat(source.fileno())
            if file_digest(source, "sha256").hexdigest() != record["sha256"]:
                raise ValueError(f"Release artifact digest differs for {record['path']}")
            source.seek(0)
            yield source
            current = os.fstat(source.fileno())
            if (identity.st_size, identity.st_mtime_ns, identity.st_ctime_ns) != (
                current.st_size, current.st_mtime_ns, current.st_ctime_ns
            ):
                raise ValueError("Release artifact changed during verification")
    except OSError as exc:
        raise ValueError(f"Unable to open release artifact {record.get('path')}") from exc


def _raw(root, record):
    with _verified(root, record) as handle:
        return handle.read()


def _arrow_schema(schema):
    return schema.serialize().to_pybytes().hex()


def _schema_from_wire(schema):
    return pa.ipc.read_schema(pa.BufferReader(bytes.fromhex(schema)))


def _schema_matches(actual, expected):
    return (actual.equals(expected) and actual.metadata == expected.metadata
            and all(physical.metadata == declared.metadata
                    for physical, declared in zip(actual, expected, strict=True)))


def _read_table(root, record, schema):
    with _verified(root, record) as handle:
        with pq.ParquetFile(handle) as parquet:
            if parquet.metadata.num_rows != record["rows"]:
                raise ValueError("Release shard row count differs")
            table = parquet.read()
    expected = _schema_from_wire(schema)
    if not _schema_matches(table.schema, expected):
        raise ValueError("Release shard schema differs")
    # Parquet's list/map container names can differ from the declared Arrow
    # names while all typed children and their nullability match.
    if not table.schema.equals(expected, check_metadata=True):
        table = pa.Table.from_arrays(table.columns, schema=expected)
    table.validate(full=True)
    for field, column in zip(table.schema, table.columns, strict=True):
        if not field.nullable and column.null_count:
            raise ValueError(f"Release column has unpermitted nulls in {field.name}")
    return table


def _grid_id(partition, scope):
    return json.dumps([_name(partition), _scope(scope)], separators=(",", ":"))


def _view_id(role, family, representation, scope, partition):
    if role not in _ROLES:
        raise ValueError("Unknown population release role")
    return json.dumps([role, _name(family), _scope(representation), _scope(scope), _name(partition)],
                      separators=(",", ":"))


def _check_keys(table):
    names = table.column_names
    if (len(names) not in {2, 3} or names[0] != "player_id"
            or names[1] not in {"session_id", "transition_id"}
            or (len(names) == 3 and names[2] != "comparison_ordinal")):
        raise ValueError("Invalid population observation key columns")
    for name, column in zip(names, table.columns, strict=True):
        expected = pa.int64() if name == "comparison_ordinal" else pa.string()
        if column.type != expected or column.null_count:
            raise ValueError("Invalid population observation key type or value")


def _same_ordered_keys(table, keys):
    # Payload schemas retain their original field metadata. The common
    # projection requires exact key types and array values.
    return all(name in table.column_names and table[name].equals(keys[name]) for name in keys.column_names)


@dataclass(frozen=True, slots=True)
class ReleaseAccess:
    """Caller-held authorization for one exact release scope and permitted roles."""

    dataset: str
    partition: str
    purpose: str
    roster_sha256: str
    freeze_sha256: str | None = None
    roles: frozenset[str] = _ROLES

    def __post_init__(self):
        for value in (self.dataset, self.partition, self.purpose):
            _name(value)
        if not _digest(self.roster_sha256) or (self.freeze_sha256 is not None and not _digest(self.freeze_sha256)):
            raise ValueError("Invalid release access fingerprint")
        if self.partition not in {"train", "validation", "internal_test"}:
            raise ValueError("Unknown release partition")
        if self.partition != "train" and (self.freeze_sha256 is None or self.purpose != "frozen-application"):
            raise PermissionError("Holdout access requires an exact frozen application grant")
        if not isinstance(self.roles, frozenset) or not self.roles <= _ROLES:
            raise ValueError("Invalid release access roles")

    def binding(self):
        return {name: value for name, value in asdict(self).items() if name != "roles"}


@dataclass(frozen=True, slots=True)
class ReleaseBatch:
    shard: str
    keys: pa.Table
    values: pa.Table
    dictionary: dict
    provenance: dict


def _check_values(table, role):
    for field, column in zip(table.schema, table.columns, strict=True):
        if field.name.lower() in _RESERVED:
            raise ValueError(f"Reserved identity or context field in {role}")
        if role == "features":
            if not (pa.types.is_integer(field.type) or pa.types.is_floating(field.type)
                    or pa.types.is_decimal(field.type)):
                raise ValueError(f"Feature payload has a nonnumerical column in {field.name}")
            if pa.types.is_floating(field.type) and pc.any(pc.invert(pc.is_finite(column))).as_py():
                raise ValueError(f"Feature payload has nonfinite values in {field.name}")
        elif role == "markers":
            validate_scores(field, column)


class Release:
    """Pin a generation; read one verified logical shard at a time."""

    def __init__(self, directory, manifest, manifest_sha256, access_scope):
        if (manifest.get("format") != _FORMAT or manifest.get("scope") != access_scope.binding()
                or not re.fullmatch(r"[0-9a-f]{32}", manifest.get("generation_id", ""))):
            raise ValueError("Release format, authorization or generation differs")
        if not all(isinstance(manifest.get(name), dict) for name in ("keys", "views", "dependencies", "provenance")):
            raise ValueError("Invalid release manifest")
        self.directory = directory
        self.manifest_sha256 = manifest_sha256
        self._manifest = manifest
        self._access = access_scope

    def _permit(self, partition, role=None):
        if partition != self._access.partition or (role is not None and role not in self._access.roles):
            raise PermissionError("The requested partition or role is outside the release authorization")

    def _dependencies(self, names):
        for name in names:
            record = self._manifest["dependencies"].get(name)
            if record is None:
                raise ValueError(f"Missing frozen release dependency {name}")
            with _verified(self.directory, record):
                pass

    def _values(self, identity, keys, position, seen):
        if identity in seen:
            raise ValueError("Cyclic release projection")
        entry = self._manifest["views"][identity]
        role, family, _, _, partition = json.loads(identity)
        self._permit(partition, role)
        projection = entry.get("projection")
        if projection is None:
            record = entry["shards"][position]
            table = _read_table(self.directory, record, entry["schema"])
            if not _same_ordered_keys(table, keys):
                raise ValueError("Release observation keys differ from the common shard")
            values = table.drop_columns(keys.column_names)
        else:
            source = projection["source"]
            source_parts = json.loads(source)
            if source_parts[:2] != [role, family] or source_parts[-2:] != json.loads(identity)[-2:]:
                raise ValueError("Release projection crosses a role or observation grid")
            values = self._values(source, keys, position, seen | {identity})
            columns = projection["columns"]
            names = []
            arrays = []
            for target, original in columns:
                field = values.schema.field(original)
                names.append(field.with_name(target))
                arrays.append(values[original])
            values = pa.Table.from_arrays(arrays, schema=pa.schema(names)) if names else values.select([])
            proof = projection.get("alias_proof")
            if role == "markers" and (
                    projection.get("alias_kind") not in {"structural_f3", "occupancy_k2", "loss_threshold"}
                    or not proof or (projection["alias_kind"] == "occupancy_k2" and projection.get("actual_k") != 2)):
                raise ValueError("Invalid authenticated marker alias")
            if proof is not None and proof[position]["values_sha256"] != table_sha256(values):
                raise ValueError("Release alias score proof differs")
        _check_values(values, role)
        if not _schema_matches(values.schema.remove_metadata(), _schema_from_wire(entry["value_schema"])):
            raise ValueError(f"Release logical value schema differs for {identity}")
        if not values.column_names == entry["columns"]:
            raise ValueError("Release logical column order differs")
        return values

    def _verify_view_dependencies(self, identity, seen):
        if identity in seen:
            raise ValueError("Cyclic release projection")
        entry = self._manifest["views"][identity]
        self._dependencies(entry["dependencies"])
        if entry.get("projection") is not None:
            self._verify_view_dependencies(entry["projection"]["source"], seen | {identity})

    def _read(self, role, family, representation, scope, partition):
        self._permit(partition, role)
        identity = _view_id(role, family, representation, scope, partition)
        entry = self._manifest["views"][identity]
        grid = self._manifest["keys"][_grid_id(partition, scope)]
        return self._batches(identity, entry, grid)

    def _verify_freeze(self):
        if self._access.freeze_sha256 is None:
            return
        freeze = self._manifest["dependencies"].get("freeze")
        if freeze is None or freeze.get("sha256") != self._access.freeze_sha256:
            raise ValueError("Release freeze does not match the partition authorization")
        content = json.loads(_raw(self.directory, freeze))
        if self._access.partition != "train":
            if content.get("lifetime") != "training" or content.get("dataset") != self._access.dataset:
                raise PermissionError("Holdout release requires an eligible authenticated Training freeze")
            if content.get("release_eligible") is not True:
                approval = self._manifest["dependencies"].get("training-freeze-approval")
                if (self._access.freeze_sha256 != APPROVED_TRAINING_FREEZE
                        or self._access.partition not in APPROVED_APPLICATION["partitions"]
                        or approval is None or approval["sha256"] != fingerprint(APPROVED_APPLICATION)
                        or json.loads(_raw(self.directory, approval)) != APPROVED_APPLICATION):
                    raise PermissionError("Holdout release requires the owner-approved exact Training freeze")
        if content.get("lifetime") == "temporary_profile" and (
                content.get("release_eligible") is not False or self._manifest["provenance"].get("release_eligible") is not False):
            raise PermissionError("Temporary profile dependencies require a restricted profile publication")

    def _batches(self, identity, entry, grid):
        self._verify_freeze()
        self._verify_view_dependencies(identity, set())
        if entry["shard_order"] != grid["shard_order"]:
            raise ValueError("Release view and common shard inventories differ")
        for position, (shard, record) in enumerate(zip(grid["shard_order"], grid["shards"], strict=True)):
            keys = _read_table(self.directory, record, grid["schema"])
            _check_keys(keys)
            if table_sha256(keys) != record["ordered_keys_sha256"]:
                raise ValueError("Ordered common keys fingerprint differs")
            values = self._values(identity, keys, position, set())
            yield ReleaseBatch(shard, keys, values, entry["dictionary"], {
                **self._manifest["provenance"], **entry["provenance"],
                "generation_id": self._manifest["generation_id"], "release_manifest_sha256": self.manifest_sha256,
                "dependencies": {name: self._manifest["dependencies"][name]["sha256"]
                                 for name in entry["dependencies"]},
            })

    def read_features(self, family, representation, scope, partition):
        return self._read("features", family, representation, scope, partition)

    def read_markers(self, family, representation, scope, partition):
        return self._read("markers", family, representation, scope, partition)

    def read_coverage(self, family, representation, scope, partition):
        return self._read("coverage", family, representation, scope, partition)

    def read_history(self, namespace, scope, partition):
        return self._read("history", "history", namespace, scope, partition)

    def verify(self):
        """Read all authorized views and check per-grid cross-shard key uniqueness."""
        with TemporaryDirectory(prefix="population-keycheck-") as work:
            with sqlite3.connect(Path(work) / "keys.sqlite") as db:
                db.execute("CREATE TABLE keys(key TEXT PRIMARY KEY) WITHOUT ROWID")
                db.execute("CREATE TABLE players(player TEXT PRIMARY KEY) WITHOUT ROWID")
                key_counts = {}
                for identity, grid in self._manifest["keys"].items():
                    partition, _ = json.loads(identity)
                    if partition != self._access.partition:
                        continue
                    db.execute("DELETE FROM keys")
                    db.execute("DELETE FROM players")
                    count = 0
                    for record in grid["shards"]:
                        table = _read_table(self.directory, record, grid["schema"])
                        _check_keys(table)
                        if table_sha256(table) != record["ordered_keys_sha256"]:
                            raise ValueError("Ordered common keys fingerprint differs")
                        rows = zip(*(column.to_pylist() for column in table.columns), strict=True)
                        try:
                            db.executemany("INSERT INTO keys VALUES (?)", ((json.dumps(row),) for row in rows))
                            db.executemany("INSERT INTO players VALUES (?)",
                                           ((key,) for key in set(table["player_id"].to_pylist())))
                        except sqlite3.IntegrityError as exc:
                            raise ValueError("Duplicate observation key or cross-shard account") from exc
                        count += table.num_rows
                    key_counts[identity] = count
                views = {}
                for identity in self._manifest["views"]:
                    role, family, representation, scope, partition = json.loads(identity)
                    if role in self._access.roles and partition == self._access.partition:
                        views[identity] = sum(batch.keys.num_rows for batch in
                                              self._read(role, family, representation, scope, partition))
        return {"keys": key_counts, "views": views}


def open_release(path, *, expected_sha256, access_scope):
    """Open a pinned generation or its atomically activated publication root."""
    if not _digest(expected_sha256) or not isinstance(access_scope, ReleaseAccess):
        raise ValueError("A pinned manifest and release access grant are required")
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Release directory may not be a symlink")
    pinned = feature_bundle_directory(path)
    payload = _raw(pinned, {"path": "manifest.json", "sha256": expected_sha256})
    manifest = json.loads(payload)
    if pinned.name != manifest.get("generation_id"):
        raise ValueError("Release directory does not match its manifest generation")
    release = Release(pinned, manifest, expected_sha256, access_scope)
    release._verify_freeze()
    return release


class ReleaseWriter:
    """Write one restricted scoped generation and verify it before activation."""

    def __init__(self, directory, *, access_scope, provenance, generation_id=None):
        if not isinstance(access_scope, ReleaseAccess) or not isinstance(provenance, Mapping):
            raise ValueError("Release publication requires authorization and provenance")
        directory = Path(directory)
        raw = Path(__file__).resolve().parents[3] / "data/raw"
        if directory.is_symlink() or directory.resolve().is_relative_to(raw):
            raise ValueError("Unsafe release publication destination")
        self.directory = directory
        self.access = access_scope
        self.generation_id = uuid4().hex if generation_id is None else generation_id
        if not re.fullmatch(r"[0-9a-f]{32}", self.generation_id):
            raise ValueError("Invalid release generation identity")
        self.manifest = {
            "format": _FORMAT, "generation_id": self.generation_id, "scope": access_scope.binding(),
            "keys": {}, "views": {}, "dependencies": {}, "provenance": dict(provenance),
        }
        self._stage = None
        self._temporary = None

    def __enter__(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.directory.stat().st_mode & 0o077:
            raise PermissionError("Release root must be owner-only")
        self._temporary = TemporaryDirectory(prefix=".staged-release-", dir=self.directory)
        self._stage = Path(self._temporary.name) / self.generation_id
        self._stage.mkdir(mode=0o700)
        return self

    def __exit__(self, *exc):
        self._temporary.cleanup()
        self._stage = None

    def _target(self, name):
        path = self._stage.joinpath(*_artifact_name(name))
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        return path

    def _record(self, name, path):
        return {"path": name, "sha256": file_sha256(path)}

    def _write(self, name, table):
        path = self._target(name)
        table.validate(full=True)
        pq.write_table(table, path, version="2.6", row_group_size=ROW_GROUP_SIZE, compression="zstd")
        return self._record(name, path) | {"rows": table.num_rows}

    def add_dependency(self, name, path, *, expected_sha256):
        _name(name)
        if name in self.manifest["dependencies"] or not _digest(expected_sha256):
            raise ValueError("Duplicate dependency or invalid digest")
        relative = f"dependencies/{name}"
        target = self._target(relative)
        with _verified(Path(path).parent, {"path": Path(path).name, "sha256": expected_sha256}) as source:
            with target.open("xb") as destination:
                shutil.copyfileobj(source, destination)
        record = self._record(relative, target)
        if record["sha256"] != expected_sha256:
            raise ValueError("Copied release dependency does not match the expected digest")
        self.manifest["dependencies"][name] = record

    def _permit(self, partition, role=None):
        if partition != self.access.partition or (role is not None and role not in self.access.roles):
            raise PermissionError("The requested partition or role is outside the publication authorization")

    def add_keys(self, partition, scope, shards):
        self._permit(partition)
        grid_id = _grid_id(partition, scope)
        if grid_id in self.manifest["keys"]:
            raise ValueError("Duplicate release key grid")
        order, records, schema = [], [], None
        grid_index = len(self.manifest["keys"])
        for shard, raw in shards:
            _name(shard)
            table = _to_table(raw)
            _check_keys(table)
            schema = schema or _arrow_schema(table.schema)
            if _arrow_schema(table.schema) != schema or shard in order:
                raise ValueError("Inconsistent release key schema or duplicate shard")
            order.append(shard)
            record = self._write(f"keys/{grid_index}/{shard}.parquet", table)
            records.append(record | {"ordered_keys_sha256": table_sha256(table)})
        if not order:
            raise ValueError("Release key grid requires a shard inventory")
        self.manifest["keys"][grid_id] = {"shard_order": order, "shards": records, "schema": schema}

    def _view(self, role, family, representation, scope, partition, dictionary, dependencies, provenance):
        self._permit(partition, role)
        identity = _view_id(role, family, representation, scope, partition)
        if identity in self.manifest["views"]:
            raise ValueError("Duplicate logical release view")
        grid = self.manifest["keys"][_grid_id(partition, scope)]
        dependencies = tuple(dependencies)
        if not set(dependencies) <= self.manifest["dependencies"].keys():
            raise ValueError("View declares an unpublished release dependency")
        entry = {"dictionary": dictionary, "dependencies": list(dependencies), "provenance": provenance or {},
                 "shard_order": grid["shard_order"]}
        return identity, entry, grid

    def add_view(self, role, family, representation, scope, partition, shards, *, dictionary,
                 dependencies=(), provenance=None):
        identity, entry, grid = self._view(role, family, representation, scope, partition, dictionary,
                                           dependencies, provenance)
        records, schema, value_schema, columns = [], None, None, None
        view_index = len(self.manifest["views"])
        for ((shard, raw), expected, key_record) in zip(shards, grid["shard_order"], grid["shards"], strict=True):
            if shard != expected:
                raise ValueError("Release view shard order differs from the common grid")
            table = _to_table(raw)
            keys = _read_table(self._stage, key_record, grid["schema"])
            if not _same_ordered_keys(table, keys):
                raise ValueError("Release view observation keys differ from the common shard")
            values = table.drop_columns(keys.column_names)
            _check_values(values, role)
            schema = schema or _arrow_schema(table.schema)
            value_schema = value_schema if value_schema is not None else _arrow_schema(values.schema.remove_metadata())
            columns = columns if columns is not None else values.column_names
            if schema != _arrow_schema(table.schema):
                raise ValueError("Inconsistent schema between release view shards")
            records.append(self._write(f"views/{view_index}/{shard}.parquet", table))
        self.manifest["views"][identity] = entry | {
            "schema": schema, "columns": columns, "value_schema": value_schema, "shards": records,
        }

    def add_projection(self, role, family, representation, scope, partition, *, source, columns, dictionary,
                       dependencies=(), provenance=None, alias_control=None, alias_kind=None, actual_k=None):
        """Publish an ordered projection. Marker aliases require a separately evaluated control."""
        identity, entry, grid = self._view(role, family, representation, scope, partition, dictionary,
                                           dependencies, provenance)
        source = _view_id(*source)
        parent = self.manifest["views"][source]
        source_parts = json.loads(source)
        if source_parts[:2] != [role, family] or source_parts[-2:] != [scope, partition]:
            raise ValueError("Projection must preserve the release role and observation grid")
        if isinstance(columns, Mapping):
            columns = list(columns.items())
        else:
            columns = [(name, name) for name in columns]
        if (len({name for name, _ in columns}) != len(columns)
                or any(original not in parent["columns"] for _, original in columns)):
            raise ValueError("Invalid release projection column mapping")
        if role == "markers" and (alias_kind not in {"structural_f3", "occupancy_k2", "loss_threshold"}
                                   or alias_control is None or (alias_kind == "occupancy_k2" and actual_k != 2)):
            raise ValueError("Marker alias requires structural approval and an independent control")
        release = Release(self._stage, self.manifest, None, self.access)
        value_schema, proof = None, [] if alias_control is not None else None
        controls = iter(alias_control) if alias_control is not None else None
        for position, (shard, key_record) in enumerate(zip(grid["shard_order"], grid["shards"], strict=True)):
            keys = _read_table(self._stage, key_record, grid["schema"])
            values = release._values(source, keys, position, set())
            projected = values.select([original for _, original in columns]).rename_columns([name for name, _ in columns])
            _check_values(projected, role)
            declared = _arrow_schema(projected.schema.remove_metadata())
            value_schema = declared if value_schema is None else value_schema
            if declared != value_schema:
                raise ValueError("Projection schema differs across shards")
            if controls is not None:
                control_shard, control = next(controls, (None, None))
                if control_shard != shard:
                    raise ValueError("Alias control does not cover every ordered shard")
                control = _to_table(control)
                if not _same_ordered_keys(control, keys) or not control.drop_columns(keys.column_names).equals(projected, check_metadata=True):
                    raise ValueError("Alias control differs in keys, values or evaluability")
                proof.append({"values_sha256": table_sha256(projected), "control_sha256": table_sha256(control)})
        if controls is not None and next(controls, None) is not None:
            raise ValueError("Alias control includes unexpected shards")
        self.manifest["views"][identity] = entry | {
            "columns": [name for name, _ in columns], "value_schema": value_schema,
            "projection": {"source": source, "columns": columns, "alias_kind": alias_kind,
                           "actual_k": actual_k, "alias_proof": proof},
        }

    def publish(self):
        """Verify before atomic activation and recover a matching orphan generation."""
        if not self.manifest["keys"] or not self.manifest["views"]:
            raise ValueError("Release publication requires ordered keys and logical views")
        registered_freeze = self.manifest["dependencies"].get("freeze", {}).get("sha256")
        if self.access.freeze_sha256 != registered_freeze:
            raise ValueError("Release freeze does not match the partition grant")
        payload = _json_bytes(self.manifest)
        pin = sha256(payload).hexdigest()
        self._target("manifest.json").write_bytes(payload)
        open_release(self._stage, expected_sha256=pin, access_scope=self.access).verify()
        with _writer_lock(self.directory):
            generation_dir = self.directory / GENERATIONS
            generation_dir.mkdir(mode=0o700, exist_ok=True)
            if generation_dir.is_symlink():
                raise ValueError("Unsafe generation directory")
            destination = generation_dir / self.generation_id
            if destination.exists():
                open_release(destination, expected_sha256=pin, access_scope=self.access).verify()
            else:
                os.replace(self._stage, destination)
            relative = Path(GENERATIONS) / self.generation_id
            _replace_link(relative.as_posix(), self.directory / CURRENT, Path(self._temporary.name))
        return pin


def _to_table(value):
    if isinstance(value, pa.Table):
        return value
    path = Path(value)
    with _regular(path.parent, path.name) as handle:
        with pq.ParquetFile(handle) as parquet:
            return parquet.read()
