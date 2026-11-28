"""Immutable stage checkpoints and enforced execution budgets."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
import shutil
from stat import S_ISREG
from tempfile import mkdtemp
from threading import Event, Thread
from time import monotonic, process_time
import tomllib
from typing import ClassVar
from uuid import uuid4

from gambling_research.features.publication import _writer_lock, file_sha256

from .scope import document_bytes, fingerprint

GIB = 1024 ** 3


@dataclass(frozen=True, slots=True)
class ResourceConfig:
    max_spill: ClassVar[int] = 8 * GIB
    max_f3_wall: ClassVar[int] = 600
    max_worker_rss: ClassVar[int] = 2 * GIB
    max_f4_cpu: ClassVar[int] = 7200
    fitting_cap: ClassVar[int] = 200_000
    account_workers: int = 1
    native_threads: int = 1
    worker_rss_bytes: int = 2 * GIB
    aggregate_rss_bytes: int = 3 * GIB
    host_reservation_bytes: int = 4 * GIB
    min_staging_free_bytes: int = 20 * GIB
    spill_bytes: int = 8 * GIB
    wall_seconds: int = 8 * 3600
    f3_wall_seconds: int = 600
    f4_cpu_seconds: int = 7200
    f4_emissions: int = 200_000
    shard_accounts: int = 16

    def __post_init__(self):
        if any(type(value) is not int or value <= 0 for value in asdict(self).values()):
            raise ValueError("Resource settings must be positive integers")
        if (self.account_workers != 1 or self.native_threads != 1 or self.worker_rss_bytes > self.max_worker_rss
                or self.min_staging_free_bytes < 20 * GIB or self.spill_bytes > self.max_spill
                or self.f3_wall_seconds > self.max_f3_wall or self.f4_cpu_seconds > self.max_f4_cpu
                or self.f4_emissions != self.fitting_cap
                or not self.worker_rss_bytes <= self.aggregate_rss_bytes <= self.host_reservation_bytes):
            raise ValueError("Resources exceed the bounded profile envelope or serial executor capabilities")

    @classmethod
    def read(cls, path):
        if path is None:
            return cls()
        with path.open("rb") as stream:
            config = tomllib.load(stream)
        if set(config) != {"resources"}:
            raise ValueError("Population configuration requires a resources table")
        return cls(**config["resources"])


class TrainingResourceConfig(ResourceConfig):
    max_spill = 16 * GIB
    max_f3_wall = 1800


class ApprovedF4ResourceConfig(TrainingResourceConfig):
    max_worker_rss = 4 * GIB
    max_f4_cpu = 8 * 3600
    fitting_cap = 3_000_000


def restricted_directory(path):
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077:
        raise PermissionError("Population output must be an owner-only real directory")
    return path


def _write_file(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_json(path, value):
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    _write_file(temp, document_bytes(value))
    os.replace(temp, path)
    _sync_directory(path.parent)


def directory_bytes(path):
    total = 0
    for file in path.rglob("*"):
        try:
            info = file.lstat()
        except FileNotFoundError:
            # Temporary fit files can disappear during the resource guard's scan.
            continue
        if S_ISREG(info.st_mode):
            total += info.st_size
    return total


@dataclass(frozen=True, slots=True)
class StageCheckpoint:
    directory: Path
    record: dict
    sha256: str

    @classmethod
    def open(cls, path, binding=None, *, expected_sha256=None):
        manifest = path / "checkpoint.json"
        if path.is_symlink() or manifest.is_symlink():
            raise ValueError("Checkpoint symlinks are unsupported")
        raw = manifest.read_bytes()
        digest = sha256(raw).hexdigest()
        record = json.loads(raw)
        if (record["version"] != 1 or record["status"] != "complete"
                or (binding is None and expected_sha256 is None)
                or (binding is not None and record["binding"] != fingerprint(binding))
                or (expected_sha256 is not None and digest != expected_sha256)
                or set(record["files"]) != {p.name for p in path.iterdir()} - {manifest.name}):
            raise ValueError("Incomplete or stale checkpoint")
        for name, payload_digest in record["files"].items():
            payload = path / name
            if Path(name).name != name or payload.is_symlink() or not payload.is_file() or file_sha256(payload) != payload_digest:
                raise ValueError("Checkpoint payload authentication failed")
        return cls(path, record, digest)

    @classmethod
    def run(cls, path, binding, write):
        parent = path.parent
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with _writer_lock(parent):
            if path.exists():
                return cls.open(path, binding), True
            scratch = Path(mkdtemp(prefix=f".{path.name}.", dir=parent))
            try:
                started = monotonic(), process_time()
                evidence = write(scratch)
                digests = {}
                for payload in scratch.iterdir():
                    if payload.is_symlink() or not payload.is_file():
                        raise ValueError("Checkpoint payloads must be direct regular files")
                    with payload.open("rb") as handle:
                        os.fsync(handle.fileno())
                    digests[payload.name] = file_sha256(payload)
                record = {
                    "version": 1, "status": "complete", "binding": fingerprint(binding),
                    "files": digests, "evidence": evidence,
                    "resources": {"wall_seconds": monotonic() - started[0], "cpu_seconds": process_time() - started[1],
                                  "peak_process_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
                                  "persistent_bytes": directory_bytes(scratch)},
                }
                _write_file(scratch / "checkpoint.json", document_bytes(record))
                cls.open(scratch, binding)
                _sync_directory(scratch)
                scratch.rename(path)
                _sync_directory(parent)
                return cls.open(path, binding), False
            finally:
                if scratch.exists():
                    shutil.rmtree(scratch)


def _proc_tree(pid):
    """Measure live Linux process-tree RSS and CPU without spawning a monitor process."""
    pending, seen, ticks, rss, peak_process = [pid], set(), 0, 0, 0
    page_size = os.sysconf("SC_PAGESIZE")
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        proc = Path("/proc") / str(current)
        try:
            values = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        except FileNotFoundError:
            continue
        ticks += sum(int(values[i]) for i in (11, 12, 13, 14))
        process_rss = int(values[21]) * page_size
        rss += process_rss
        peak_process = max(peak_process, process_rss)
        for task in (proc / "task").glob("*/children"):
            try:
                pending.extend(map(int, task.read_text().split()))
            except FileNotFoundError:
                continue
    return ticks / os.sysconf("SC_CLK_TCK"), rss, peak_process


def _memory_available():
    fields = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
    return int(fields["MemAvailable"].split()[0]) * 1024


class ResourceGuard:
    """Record cumulative attempts and hard-stop an affected serial job on budget breach."""

    def __init__(self, path, config, label, *, spill=None, hard=True, scope=None):
        self.path, self.config, self.label = path, config, label
        self.spill, self.hard, self.scope = spill, hard, scope
        self.stopped = Event()
        self.reason = None
        self.peak_rss = self.peak_process = self.peak_spill = 0
        self.cpu = 0.0

    def __enter__(self):
        if _memory_available() < self.config.host_reservation_bytes:
            raise RuntimeError("Available host memory is below the population reservation")
        if shutil.disk_usage(self.path.parent).free < self.config.min_staging_free_bytes:
            raise RuntimeError("Population staging volume lacks the required free capacity")
        self.previous = json.loads(self.path.read_bytes()) if self.path.exists() else []
        self.started, self.cpu_start = monotonic(), _proc_tree(os.getpid())[0]
        self.attempt = len(self.previous) + 1
        self._record("running")
        self.watcher = Thread(target=self._watch, daemon=True)
        self.watcher.start()
        return self

    def _sample(self):
        cpu, rss, peak_process = _proc_tree(os.getpid())
        self.cpu = max(self.cpu, cpu - self.cpu_start)
        self.peak_rss = max(self.peak_rss, rss)
        self.peak_process = max(self.peak_process, peak_process)
        if self.spill is not None:
            self.peak_spill = max(self.peak_spill, directory_bytes(self.spill))
        wall = monotonic() - self.started
        if self.peak_process > self.config.worker_rss_bytes or self.peak_rss > self.config.aggregate_rss_bytes:
            return "rss"
        if self.peak_spill > self.config.spill_bytes:
            return "spill"
        if shutil.disk_usage(self.path.parent).free < self.config.min_staging_free_bytes:
            return "staging_capacity"
        if wall >= (self.config.f3_wall_seconds if self.label == "f3" else self.config.wall_seconds):
            return "wall_time"
        previous_cpu = sum(entry["cpu_seconds"] for entry in self.previous)
        if self.label == "f4" and self.cpu + previous_cpu >= self.config.f4_cpu_seconds:
            return "cumulative_cpu"
        return None

    def _record(self, status):
        record = {"attempt": self.attempt, "stage": self.label, "scope": self.scope,
                  "status": status, "limit": self.reason,
                  "wall_seconds": monotonic() - self.started, "cpu_seconds": self.cpu,
                  "peak_rss_bytes": self.peak_rss, "peak_process_rss_bytes": self.peak_process,
                  "peak_spill_bytes": self.peak_spill}
        atomic_json(self.path, [*self.previous, record])

    def _watch(self):
        last_record = monotonic()
        while not self.stopped.wait(0.15):
            self.reason = self._sample()
            if self.reason:
                self._record("limit_reached")
                if self.hard:
                    os._exit(75)
                return
            if monotonic() - last_record >= 5:
                self._record("running")
                last_record = monotonic()

    def check(self):
        if self.reason is not None:
            raise RuntimeError(f"Population resource limit reached: {self.reason}")

    def __exit__(self, error_type, *_):
        self.stopped.set()
        self.watcher.join()
        self.reason = self.reason or self._sample()
        self._record("limit_reached" if self.reason else "interrupted" if error_type else "complete")
        self.check()
