"""Immutable catch22 run estimates shared by the six session F2 representations."""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import distribution
from itertools import count, islice
import json
import math
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

import pyarrow as pa
import pyarrow.parquet as pq

from . import time_series
from .common_parquet import (
    MANIFEST, MANIFEST_DIGEST, ROW_GROUP_SIZE, _is_digest, _json_bytes, _read_regular, _runtime, _verified_bytes,
)
from .family_publication import _document_names
from .publication import _writer_lock, file_sha256
from .time_series import CHARACTERISTICS, SIGNALS, _catch22


CACHE_VERSION = "f2-session-run-cache-v1"
BACKEND_VERSION = "1.0.2"
MINIMUM_RUN_LENGTH = 24
LENGTH_THRESHOLDS = (8, 24, 40, 48, 79)
LENGTH_FLOORS = {
    "SC_FluctAnal_2_rsrangefit_50_1_logi_prop_r1": 40,
    "SC_FluctAnal_2_dfa_50_1_2_logi_prop_r1": 79,
}
PREDECESSOR_SIGNALS = {"stake_change", "inter_round_seconds"}
METHODS = ("unweighted", "sample_count", "sqrt_count")
RUNS_FILE = "runs.parquet"
SCHEMA_FILE = "schema_dictionary.json"
_POLICIES = ("A", "B")
_FUNDINGS = {"REAL", "BONUS", "MIXED"}
_RUN_ID_FIELDS = (
    "player_id", "session_id", "block_id", "funding_source", "signal", "first_position", "last_position",
    "first_source_order", "last_source_order", "predecessor_position", "finite_samples",
    "source_sha256", "samples_sha256", "configuration_sha256", "backend_sha256",
)
_DIGEST_FIELDS = ("source_sha256", "samples_sha256", "configuration_sha256", "backend_sha256")
_COUNT_FIELDS = ("finite_estimates", "length_unavailable_estimates", "backend_nonfinite_estimates")
_SCHEMA = pa.schema(
    [
        pa.field(name, pa.string(), nullable=False)
        for name in ("player_id", "session_id", "block_id", "run_id", "funding_source", "signal")
    ]
    + [pa.field("policies", pa.list_(pa.field("element", pa.string(), nullable=False)), nullable=False)]
    + [
        pa.field(name, pa.int64(), nullable=name == "predecessor_position")
        for name in ("first_position", "last_position", "first_source_order", "last_source_order",
                     "predecessor_position", "finite_samples")
    ]
    + [pa.field("status", pa.string(), nullable=False)]
    + [pa.field(name, pa.int64(), nullable=False) for name in _COUNT_FIELDS]
    + [pa.field(name, pa.string(), nullable=False) for name in _DIGEST_FIELDS]
    + [pa.field(name, pa.float64()) for name in CHARACTERISTICS],
    metadata={b"cache_version": CACHE_VERSION.encode("ascii")},
)
_FIELD_NAMES = frozenset(_SCHEMA.names)
_METRIC_NAMES = (
    "total_requests", "unique_runs", "repeated_runs", "catch22_calls", "reused_catch22_calls",
    "short_runs", "constant_runs", "length_unavailable_estimates", "backend_nonfinite_estimates",
)
_MANIFEST_FIELDS = {"format_version", "calculation", "runtime", "row_count", "document_names", "artifacts_sha256"}


def _options(wrapper_sha256):
    return {
        "catch24": False,
        "mask_nans": False,
        "normalization": "pycatch22 internal z-scoring with legacy extreme-scale safeguards",
        "minimum_run_length": MINIMUM_RUN_LENGTH,
        "structural_length_thresholds": list(LENGTH_THRESHOLDS),
        "minimum_characteristic_lengths": dict(LENGTH_FLOORS),
        "characteristics": list(CHARACTERISTICS),
        "legacy_wrapper_sha256": wrapper_sha256,
    }


@lru_cache(maxsize=1)
def _calculation():
    package = distribution("pycatch22")
    if package.version != BACKEND_VERSION:
        raise ValueError(f"F2 requires pycatch22 {BACKEND_VERSION}")
    artifacts = {
        str(path): file_sha256(package.locate_file(path)) for path in (package.files or ())
        if path.name.startswith("catch22_C.") or str(path) in {"pycatch22/__init__.py", "pycatch22/catch22.py"}
    }
    if len(artifacts) != 3:
        raise ValueError("Cannot fingerprint the installed pycatch22 wrapper and extension")
    backend = {"package": package.name, "version": package.version, "artifacts_sha256": artifacts}
    options = _options(file_sha256(Path(time_series.__file__)))
    return {
        "backend": backend,
        "backend_sha256": sha256(_json_bytes(backend)).hexdigest(),
        "configuration": options,
        "configuration_sha256": sha256(_json_bytes(options)).hexdigest(),
    }


def _check_calculation(calculation):
    if not isinstance(calculation, dict) or set(calculation) != {
        "backend", "configuration", "backend_sha256", "configuration_sha256",
    }:
        raise ValueError("Invalid F2 cache calculation provenance")
    options = calculation["configuration"]
    wrapper = options.get("legacy_wrapper_sha256") if isinstance(options, dict) else None
    if not _is_digest(wrapper) or options != _options(wrapper):
        raise ValueError("Unexpected F2 cache calculation configuration")
    backend = calculation["backend"]
    if (not isinstance(backend, dict) or backend.get("package") != "pycatch22"
            or backend.get("version") != BACKEND_VERSION):
        raise ValueError("Unexpected F2 cache backend")
    artifacts = backend.get("artifacts_sha256")
    required = {"pycatch22/__init__.py", "pycatch22/catch22.py"}
    if (not isinstance(artifacts, dict) or len(artifacts) != 3 or not required <= set(artifacts)
            or not next(iter(set(artifacts) - required)).startswith("catch22_C.")
            or not all(_is_digest(value) for value in artifacts.values())):
        raise ValueError("Invalid F2 cache backend artifacts")
    for name in ("backend", "configuration"):
        if sha256(_json_bytes(calculation[name])).hexdigest() != calculation[f"{name}_sha256"]:
            raise ValueError(f"Invalid F2 cache {name} fingerprint")


def _run_id(fields):
    identity = [CACHE_VERSION, *(fields[name] for name in _RUN_ID_FIELDS)]
    return sha256(_json_bytes(identity)).hexdigest()


def _check_range(fields):
    first, last = fields["first_position"], fields["last_position"]
    first_order, last_order = fields["first_source_order"], fields["last_source_order"]
    predecessor, length = fields["predecessor_position"], fields["finite_samples"]
    if (not all(type(number) is int for number in (first, last, first_order, last_order, length))
            or not 0 <= first <= last or not 1 <= length <= last - first + 1
            or not 1 <= length <= last_order - first_order + 1
            or (length == 1) != (first == last)
            or (length == 1) != (first_order == last_order)):
        raise ValueError("Invalid F2 run source range")
    if fields["signal"] in PREDECESSOR_SIGNALS:
        if not (type(predecessor) is int and 0 <= predecessor < first):
            raise ValueError("A finite predecessor-based run needs its initial predecessor position")
    elif predecessor is not None:
        raise ValueError("Unexpected predecessor position for an intrinsic round sample")


def _validate_run_identity(fields):
    if (any(not isinstance(fields[name], str) or not fields[name] for name in ("player_id", "session_id", "block_id"))
            or fields["funding_source"] not in _FUNDINGS or fields["signal"] not in SIGNALS
            or not all(_is_digest(fields[name]) for name in _DIGEST_FIELDS)):
        raise ValueError("Invalid F2 run identity")
    _check_range(fields)


class RunCache:
    """Collect one estimate row per equivalent source-aligned finite run."""

    def __init__(self):
        self._calculation = _calculation()
        self._rows = {}
        self._counts = Counter()

    def add(self, block, run, *, source_sha256):
        """Register a finite signal run and calculate catch22 only if newly eligible."""
        if run.policy not in _POLICIES:
            raise ValueError("Unknown F2 segmentation policy")
        values = run.values
        if not values or not all(math.isfinite(sample) for sample in values):
            raise ValueError("F2 run needs consecutive finite Float64 samples")
        fields = {
            "player_id": block["player_id"], "session_id": block["session_id"],
            "block_id": block["block_id"], "funding_source": block["funding_source"], "signal": run.signal,
            "first_position": run.first_position, "last_position": run.last_position,
            "first_source_order": run.first_source_order, "last_source_order": run.last_source_order,
            "predecessor_position": run.predecessor_position, "finite_samples": len(values),
            "source_sha256": source_sha256,
            "samples_sha256": sha256(struct.pack(f">{len(values)}d", *values)).hexdigest(),
            "configuration_sha256": self._calculation["configuration_sha256"],
            "backend_sha256": self._calculation["backend_sha256"],
        }
        _validate_run_identity(fields)
        run_id = _run_id(fields)
        existing = self._rows.get(run_id)
        if existing is not None and run.policy in existing["policies"]:
            raise ValueError("An F2 run was supplied twice for the same segmentation policy")

        if existing is not None:
            self._counts["total_requests"] += 1
            self._counts["repeated_runs"] += 1
            self._counts["reused_catch22_calls"] += existing["status"] == "evaluated"
            existing["policies"] = list(_POLICIES)
            return run_id

        if len(values) < MINIMUM_RUN_LENGTH:
            status = "short"
        elif min(values) == max(values):
            status = "constant"
        else:
            status = "evaluated"

        estimates = dict.fromkeys(CHARACTERISTICS)
        lengths_unavailable = backend_nonfinite = 0
        if status == "evaluated":
            for name, value in zip(CHARACTERISTICS, _catch22(values), strict=True):
                if len(values) < LENGTH_FLOORS.get(name, MINIMUM_RUN_LENGTH):
                    if math.isfinite(value):
                        raise ValueError(f"Pinned catch22 returned a value below the required run length for {name}")
                    lengths_unavailable += 1
                elif math.isfinite(value):
                    estimates[name] = float(value)
                else:
                    backend_nonfinite += 1
        self._counts["total_requests"] += 1
        self._counts["unique_runs"] += 1
        self._counts["catch22_calls" if status == "evaluated" else f"{status}_runs"] += 1
        self._counts["length_unavailable_estimates"] += lengths_unavailable
        self._counts["backend_nonfinite_estimates"] += backend_nonfinite
        self._rows[run_id] = fields | {
            "run_id": run_id,
            "policies": [run.policy],
            "status": status,
            "finite_estimates": sum(value is not None for value in estimates.values()),
            "length_unavailable_estimates": lengths_unavailable,
            "backend_nonfinite_estimates": backend_nonfinite,
        } | estimates
        return run_id

    def rows(self):
        return (row | {"policies": row["policies"].copy()} for row in self._rows.values())

    def statistics(self):
        return {name: self._counts[name] for name in _METRIC_NAMES}


def _check_table(table, calculation):
    if not table.schema.equals(_SCHEMA, check_metadata=True):
        raise ValueError("Unexpected F2 cache Parquet schema")
    table.validate(full=True)
    if any(column.null_count for field, column in zip(_SCHEMA, table.columns, strict=True) if not field.nullable):
        raise ValueError("Unexpected nulls in F2 cache identity or coverage")
    seen = set()
    for batch in table.to_batches(max_chunksize=ROW_GROUP_SIZE):
        for row in batch.to_pylist():
            _validate_run_identity(row)
            key, status, length = row["run_id"], row["status"], row["finite_samples"]
            if key != _run_id(row) or key in seen or row["policies"] not in (["A"], ["B"], list(_POLICIES)):
                raise ValueError("Invalid or duplicate F2 cache run identity or policy membership")
            seen.add(key)
            if any(row[f"{name}_sha256"] != calculation[f"{name}_sha256"] for name in ("backend", "configuration")):
                raise ValueError("Run calculation fingerprint differs from the F2 cache manifest")
            finite = sum(row[name] is not None for name in CHARACTERISTICS)
            floors = sum(length < floor for floor in LENGTH_FLOORS.values())
            if any(row[name] is not None and (not math.isfinite(row[name]) or length < LENGTH_FLOORS.get(
                    name, MINIMUM_RUN_LENGTH)) for name in CHARACTERISTICS):
                raise ValueError("Unexpected nonfinite or length-ineligible F2 estimate")
            if status == "evaluated":
                expected = (finite, floors, len(CHARACTERISTICS) - finite - floors)
            else:
                expected = (0, 0, 0)
            if (status not in {"short", "constant", "evaluated"} or (status == "short") != (length < MINIMUM_RUN_LENGTH)
                    or (status != "evaluated" and finite)
                    or tuple(row[name] for name in _COUNT_FIELDS) != expected):
                raise ValueError("Invalid F2 cache eligibility or estimate coverage")


def _dictionary():
    return {
        "format_version": CACHE_VERSION,
        "primary_key": ["run_id"],
        "identity_fields": list(_RUN_ID_FIELDS),
        "fields": [{"name": field.name, "type": str(field.type), "nullable": field.nullable} for field in _SCHEMA],
        "position_reference": "Zero-based positions in the admitted source history, inclusive endpoints.",
        "statuses": {
            "short": "Fewer than 24 consecutive finite samples.",
            "constant": "At least 24 consecutive finite samples with the same Float64 value.",
            "evaluated": "At least 24 consecutive finite samples with nonconstant Float64 values.",
        },
        "samples_sha256": "SHA-256 of the ordered big-endian Float64 samples before backend normalization.",
        "null_estimates": "Not evaluated, below the characteristic length floor, or nonfinite backend estimate.",
    }


def _cache_document_names(names):
    names = _document_names(names)
    if SCHEMA_FILE in names:
        raise ValueError("Reserved F2 cache document name")
    return names


@dataclass(frozen=True)
class VerifiedRunCache:
    directory: Path
    manifest: dict
    manifest_sha256: str
    table: pa.Table
    documents: dict


def publish_cache(directory, rows, *, metadata, documents):
    """Verify every artifact in a private stage and activate a new cache exactly once."""
    directory = Path(directory)
    if directory.resolve().is_relative_to(Path(__file__).resolve().parents[3] / "data/raw"):
        raise ValueError("Use an F2 cache directory outside the raw data tree")
    if directory.exists() or directory.is_symlink():
        raise ValueError("Choose a new immutable F2 cache destination")
    if set(metadata) & _MANIFEST_FIELDS:
        raise ValueError("F2 cache metadata attempts to override derived provenance")
    names = _cache_document_names(documents)
    calculation = _calculation()
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".f2-cache-", dir=directory.parent) as work:
        stage = Path(work) / "cache"
        stage.mkdir(mode=0o700)
        row_count = 0
        rows = iter(rows)
        with pq.ParquetWriter(stage / RUNS_FILE, _SCHEMA, version="2.6") as writer:
            while batch := list(islice(rows, ROW_GROUP_SIZE)):
                if any(row.keys() != _FIELD_NAMES for row in batch):
                    raise ValueError("F2 cache row fields differ from the typed schema")
                writer.write_table(pa.Table.from_pylist(batch, schema=_SCHEMA))
                row_count += len(batch)
        (stage / SCHEMA_FILE).write_bytes(_json_bytes(_dictionary()))
        for name in names:
            (stage / name).write_bytes(_json_bytes(documents[name]))
        manifest = {
            **metadata, "format_version": CACHE_VERSION, "calculation": calculation, "runtime": _runtime(),
            "row_count": row_count, "document_names": names,
            "artifacts_sha256": {name: file_sha256(stage / name) for name in (RUNS_FILE, SCHEMA_FILE, *names)},
        }
        payload = _json_bytes(manifest)
        digest = sha256(payload).hexdigest()
        (stage / MANIFEST).write_bytes(payload)
        (stage / MANIFEST_DIGEST).write_text(digest + "\n", encoding="ascii")
        read_cache(stage, expected_manifest_sha256=digest)
        with _writer_lock(directory.parent):
            if directory.exists() or directory.is_symlink():
                raise ValueError("Choose a new immutable F2 cache destination")
            os.rename(stage, directory)
    return directory


def read_cache(directory, *, expected_manifest_sha256=None):
    """Read the exact bytes checked against the cache and optional trusted manifest digest."""
    directory = Path(directory)
    if directory.is_symlink():
        raise ValueError("F2 cache directory cannot be a symlink")
    digest = _read_regular(directory / MANIFEST_DIGEST).decode("ascii").strip()
    if not _is_digest(digest) or (expected_manifest_sha256 is not None and digest != expected_manifest_sha256):
        raise ValueError("F2 cache manifest SHA-256 mismatch")
    manifest = json.loads(_verified_bytes(directory / MANIFEST, digest))
    if not isinstance(manifest, dict) or manifest.get("format_version") != CACHE_VERSION:
        raise ValueError("Unknown F2 cache format")
    _check_calculation(manifest.get("calculation"))
    names = manifest.get("document_names")
    digests = manifest.get("artifacts_sha256")
    if (not isinstance(names, list) or names != _cache_document_names(names) or len(set(names)) != len(names)
            or not isinstance(digests, dict) or set(digests) != {RUNS_FILE, SCHEMA_FILE, *names}
            or not all(_is_digest(value) for value in digests.values())):
        raise ValueError("Invalid F2 cache artifact inventory")
    if json.loads(_verified_bytes(directory / SCHEMA_FILE, digests[SCHEMA_FILE])) != _dictionary():
        raise ValueError("Unexpected F2 cache schema dictionary")
    documents = {name: json.loads(_verified_bytes(directory / name, digests[name])) for name in names}
    payload = _verified_bytes(directory / RUNS_FILE, digests[RUNS_FILE])
    with pq.ParquetFile(pa.BufferReader(payload)) as parquet:
        if type(manifest.get("row_count")) is not int or parquet.metadata.num_rows != manifest["row_count"]:
            raise ValueError("Unexpected F2 cache run count")
        table = parquet.read()
    _check_table(table, manifest["calculation"])
    return VerifiedRunCache(directory, manifest, digest, table, documents)


def _sign_of_root_difference(lengths, split):
    """Compare two sums of square roots exactly at a near-half weight boundary."""
    counts = Counter(lengths[:split])
    counts.subtract(lengths[split:])
    terms = [(length, coefficient) for length, coefficient in counts.items() if coefficient]

    # Roots whose length ratio is a rational square share a square-free radical.
    # Distinct square-free radicals are linearly independent over the rationals.
    # Grouping by ratio detects exact cancellation without factoring the lengths.
    groups = {}
    for length, coefficient in terms:
        for representative in groups:
            common = math.gcd(length, representative)
            numerator, denominator = length // common, representative // common
            a, b = math.isqrt(numerator), math.isqrt(denominator)
            if a * a == numerator and b * b == denominator:
                groups[representative] += Fraction(coefficient * a, b)
                break
        else:
            groups[length] = Fraction(coefficient)
    if not any(groups.values()):
        return 0

    # Use enclosing rational intervals with integer arithmetic. For a nonzero
    # difference the bounds eventually exclude zero, even after Float64 collapse.
    for digits in count(20, 20):
        scale_squared = 10 ** (2 * digits)
        lower = upper = 0
        for length, coefficient in terms:
            scaled = length * scale_squared
            floor = math.isqrt(scaled)
            ceiling = floor if floor * floor == scaled else floor + 1
            low, high = sorted((coefficient * floor, coefficient * ceiling))
            lower += low
            upper += high
        if lower > 0:
            return 1
        if upper < 0:
            return -1


def aggregate_estimates(estimates, method):
    """Return the selected median of finite Float64 values with run sample counts."""
    if method not in METHODS:
        raise ValueError(f"Unknown F2 aggregation method {method}")
    ordered = sorted((float(value), length) for value, length in estimates if value is not None and math.isfinite(value))
    if not ordered:
        return None
    values, lengths = zip(*ordered, strict=True)
    if any(type(length) is not int or not 0 < length < 2**63 for length in lengths):
        raise ValueError("Contributing run lengths must be positive Int64 counts")
    if len(values) == 1:
        return values[0]

    if method == "sqrt_count":
        weights = tuple(map(math.sqrt, lengths))
        total = math.fsum(weights)
        uncertainty = 4 * (len(weights) + 1) * math.ulp(total)
    else:
        weights = (1,) * len(lengths) if method == "unweighted" else lengths
        total = sum(weights)
        uncertainty = 0

    cumulative = 0
    for index, weight in enumerate(weights):
        cumulative += weight
        difference = 2 * cumulative - total
        if method == "sqrt_count" and abs(difference) <= uncertainty:
            difference = _sign_of_root_difference(lengths, index + 1)
        if difference > 0:
            return values[index]
        if difference == 0:
            left, right = values[index], values[index + 1]
            if left == right:
                return left
            return float((Fraction(left) + Fraction(right)) / 2)
    raise ArithmeticError("Positive F2 run weights did not reach their midpoint")
