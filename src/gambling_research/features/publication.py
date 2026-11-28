"""Publish complete feature generations behind one atomic pointer."""
from contextlib import contextmanager, suppress
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from uuid import uuid4


CURRENT = ".current"
GENERATIONS = ".generations"
LOCK = ".publication.lock"
ARTIFACTS = {
    "baseline.csv", "loss_deposit.csv", "win_response.csv", "time_series.csv",
    "time_series_coverage.csv", "combined.csv", "observation_index.csv",
    "feature_dictionary.json", "provenance.json", "README.md",
}
OPTIONAL_ARTIFACTS = {"time_series.csv", "time_series_coverage.csv"}


def file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def feature_bundle_directory(directory: Path) -> Path:
    """Pin one completed generation, including support for legacy flat bundles."""
    pointer = directory / CURRENT
    try:
        target = Path(os.readlink(pointer))
    except FileNotFoundError:
        return directory
    except OSError as exc:
        raise ValueError(f"Invalid feature generation pointer: {pointer}") from exc
    generation = directory / target
    if (target.parent != Path(GENERATIONS) or not re.fullmatch(r"[0-9a-f]{32}", target.name)
            or generation.parent.is_symlink() or generation.is_symlink() or not generation.is_dir()):
        raise ValueError(f"Invalid feature generation pointer: {pointer}")
    return generation


def _is_managed_alias(path: Path) -> bool:
    return path.is_symlink() and os.readlink(path) == f"{CURRENT}/{path.name}"


@contextmanager
def _writer_lock(directory: Path):
    import fcntl

    with (directory / LOCK).open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _replace_link(target: str, destination: Path, scratch: Path) -> None:
    temporary = scratch / destination.name
    temporary.symlink_to(target)
    os.replace(temporary, destination)


def _preserve_legacy(directory: Path, scratch: Path) -> None:
    """Make a hash-verified flat bundle an immutable generation before migration."""
    manifest = directory / "provenance.json"
    if not manifest.is_file():
        return
    try:
        manifest_data = json.loads(manifest.read_text())
    except ValueError:
        return
    expected = manifest_data.get("artifacts_sha256") if isinstance(manifest_data, dict) else None
    legacy_files = ARTIFACTS - {manifest.name}
    if not isinstance(expected, dict) or not legacy_files - OPTIONAL_ARTIFACTS <= set(expected) <= legacy_files:
        return
    generation = scratch / "legacy"
    generation.mkdir()
    shutil.copyfile(manifest, generation / manifest.name)
    for name, digest in expected.items():
        source = directory / name
        if source.is_symlink() or not source.is_file():
            return
        copied = generation / name
        shutil.copyfile(source, copied)
        if file_sha256(copied) != digest:
            return
    relative = Path(GENERATIONS) / uuid4().hex
    os.replace(generation, directory / relative)
    _replace_link(relative.as_posix(), directory / CURRENT, scratch)


def publish_feature_bundle(stage: Path, directory: Path) -> None:
    """Publish only after every artifact and its manifest are ready."""
    directory.mkdir(parents=True, exist_ok=True)
    with _writer_lock(directory), tempfile.TemporaryDirectory(prefix=".publishing-", dir=directory) as temp:
        scratch = Path(temp)
        generation_path = directory / GENERATIONS
        generation_path.mkdir(exist_ok=True)
        names = sorted(path.name for path in stage.iterdir())
        for name in names:
            path = directory / name
            if name not in ARTIFACTS or path.is_dir() or (path.is_symlink() and not _is_managed_alias(path)):
                raise ValueError(f"Unsafe feature artifact destination: {path}")
        if feature_bundle_directory(directory) == directory:
            _preserve_legacy(directory, scratch)
        relative = Path(GENERATIONS) / uuid4().hex
        os.replace(stage, directory / relative)
        # Existing compatibility paths keep resolving to the old generation
        # while these links are installed. Only this final rename commits.
        installed = []
        try:
            for name in names:
                path = directory / name
                if not _is_managed_alias(path):
                    _replace_link(f"{CURRENT}/{name}", path, scratch)
                    installed.append(path)
            _replace_link(relative.as_posix(), directory / CURRENT, scratch)
        finally:
            if feature_bundle_directory(directory) != directory / relative:
                shutil.rmtree(directory / relative)
                for path in installed:
                    if not path.exists():
                        path.unlink()
        # Disabled groups should disappear from flat-file listings. The
        # committed generation already excludes them if cleanup is interrupted.
        for name in OPTIONAL_ARTIFACTS.difference(names):
            alias = directory / name
            if _is_managed_alias(alias):
                with suppress(OSError):
                    alias.unlink()
