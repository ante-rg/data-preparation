"""Load all histories as strings, retaining order, blanks and source bytes/hash."""
from dataclasses import dataclass, field
from pathlib import Path
import csv
import hashlib
import io
import json
from collections.abc import Sequence, Iterator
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
    relative_path: str | None = None

    @property
    def source_id(self) -> str:
        return self.relative_path or self.path.name

@dataclass
class Dataset:
    files: Sequence[PlayerFile]
    manifest: dict
    currencies: list[dict]
    source_issues: list[dict]
    metadata_issues: list[str] = field(default_factory=list)
    manifests: dict[str, dict] = field(default_factory=dict)
    metadata_warnings: list[str] = field(default_factory=list)
    source_readmes: dict[str, str] = field(default_factory=dict)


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


class HistoryFiles(Sequence):
    """Reiterable lazy sequence: at most the currently visited history is loaded."""
    def __init__(self, paths: list[Path], root: Path):
        self.paths = paths
        self.root = root

    def __len__(self) -> int:
        return len(self.paths)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return HistoryFiles(self.paths[index], self.root)
        loaded = load_file(self.paths[index])
        loaded.relative_path = self.paths[index].relative_to(self.root).as_posix()
        return loaded

    def __iter__(self) -> Iterator[PlayerFile]:
        for index in range(len(self)):
            yield self[index]


def discover_files(directory: Path) -> list[Path]:
    """Ignore hidden/lock files; reject symlinks rather than leaving the input root."""
    if not directory.is_dir():
        raise ValueError(f"Not a directory: {directory}")
    paths = []
    for path in sorted(directory.rglob("*")):
        if any(part.startswith(".") for part in path.relative_to(directory).parts):
            continue
        if path.is_symlink():
            raise ValueError(f"Symlink raw input is unsupported: {path}")
        if path.is_file():
            paths.append(path)
    return paths


def load_dataset(directory: Path) -> Dataset:
    """Recursively discover histories; metadata file references are relative to their owner folder.

    A manifest's membership/totals apply only to its listed files and direct folder,
    never implicitly to unrelated descendant cohorts. Currency mappings can name
    explicit descendant paths. No currency is inferred from a folder number.
    """
    paths = discover_files(directory)
    metadata_issues, warnings, manifests, currencies, source_issues = [], [], {}, [], []
    readmes = {}
    for path in paths:
        if path.name.lower() == "readme.md":
            try:
                readmes[path.relative_to(directory).as_posix()] = path.read_text(encoding="utf-8-sig")
            except UnicodeError as exc:
                warnings.append(f"Unable to read source documentation {path.relative_to(directory)}: {exc}")
        elif path.name == "manifest.json":
            owner = path.parent.relative_to(directory).as_posix()
            try:
                manifest = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(manifest, dict) or not isinstance(manifest.get("files", []), list):
                    raise ValueError("expected an object with a files list")
                files = manifest.get("files", [])
                if any(not isinstance(row, dict) or not isinstance(row.get("file"), str) for row in files):
                    raise ValueError("manifest file entries require file paths")
                manifests[owner] = manifest
            except (ValueError, UnicodeError) as exc:
                metadata_issues.append(f"{path.relative_to(directory)}: {exc}")
        elif path.name in SUPPORT_FILES:
            loaded = load_file(path)
            needed = {"file", "player_id", "currency"} if path.name == "account_currency.csv" else {"file"}
            if loaded.structural_issues or not needed.issubset(loaded.columns):
                metadata_issues.append(f"Malformed {path.relative_to(directory)}: required columns {sorted(needed)}; {loaded.structural_issues}")
                continue
            for row in loaded.raw.to_dict("records"):
                local = Path(row["file"])
                resolved = path.parent / local
                if local.is_absolute() or ".." in local.parts:
                    metadata_issues.append(f"Invalid metadata file reference: {path.relative_to(directory)}: {local}")
                    continue
                row["file"] = resolved.relative_to(directory).as_posix()
                (currencies if path.name == "account_currency.csv" else source_issues).append(row)
    histories = [p for p in paths if p.suffix.lower() == ".csv" and p.name not in SUPPORT_FILES]
    owners = sorted({p.parent for p in histories})
    for owner in owners:
        relative = owner.relative_to(directory).as_posix()
        if relative not in manifests:
            warnings.append(f"{relative}: no manifest supplied; source integrity/completeness unverified")
    if not histories:
        metadata_issues.append("No player CSV files discovered")
    return Dataset(HistoryFiles(histories, directory), manifests.get(".", {}), currencies,
                   source_issues, metadata_issues, manifests, warnings, readmes)
