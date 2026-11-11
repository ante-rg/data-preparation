"""Load all histories as strings, retaining order, blanks and source bytes/hash."""
from dataclasses import dataclass, field
from pathlib import Path
import csv
import hashlib
import io
import json
import pandas as pd

SUPPORT_FILES = {"account_currency.csv", "issues.csv"}

@dataclass
class PlayerFile:
    path: Path
    sha256: str
    columns: list[str]
    raw: pd.DataFrame
    structural_issues: list[dict] = field(default_factory=list)
    record_numbers: list[int] = field(default_factory=list)

@dataclass
class Dataset:
    files: list[PlayerFile]
    manifest: dict
    currencies: list[dict]
    source_issues: list[dict]
    metadata_issues: list[str] = field(default_factory=list)


def load_file(path: Path) -> PlayerFile:
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    issues = []
    rows = []
    columns = []
    record_numbers = []
    try:
        reader = csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        columns = next(reader, [])
        if not columns:
            issues.append({"code": "empty_header"})
        if len(columns) != len(set(columns)):
            issues.append({"code": "duplicate_columns"})
        for record, row in enumerate(reader, 2):
            if len(row) != len(columns):
                issues.append({"code": "row_width", "csv_record": record, "width": len(row)})
            rows.append(row)
            record_numbers.append(record)
    except (UnicodeDecodeError, csv.Error) as exc:
        issues.append({"code": "csv_parse_error", "message": str(exc)})
    # Malformed records are reported, never padded/truncated into valid events.
    valid_rows = [row for row in rows if len(row) == len(columns)]
    frame = pd.DataFrame(valid_rows, columns=columns, dtype="string")
    return PlayerFile(path, digest, columns, frame, issues, [n for n, row in zip(record_numbers, rows) if len(row) == len(columns)])


def load_dataset(directory: Path) -> Dataset:
    """Discover histories independently of the manifest, so extra files are audited."""
    if not directory.is_dir():
        raise ValueError(f"Not a directory: {directory}")
    metadata_issues = []
    manifest = {}
    manifest_path = directory / "manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text())
            if not isinstance(manifest, dict):
                raise ValueError("expected an object")
        except (ValueError, UnicodeError) as exc:
            metadata_issues.append(f"manifest.json: {exc}")
            manifest = {}
    def support(name):
        path = directory / name
        if not path.exists():
            metadata_issues.append(f"Missing {name}")
            return []
        loaded = load_file(path)
        if loaded.structural_issues:
            metadata_issues.append(f"Malformed {name}: {loaded.structural_issues}")
        return loaded.raw.to_dict("records")
    files = [load_file(p) for p in sorted(directory.glob("*.csv")) if p.name not in SUPPORT_FILES]
    if not files:
        metadata_issues.append("No player CSV files discovered")
    return Dataset(files, manifest, support("account_currency.csv"), support("issues.csv"), metadata_issues)
