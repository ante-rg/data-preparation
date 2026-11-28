"""Exact Training scope and descriptor-based history admission."""
from collections import Counter
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import stat
from typing import Mapping

from gambling_research.features.activity_topology import ACTIVITY_GAP_MINUTES, VERSION
from gambling_research.features.common_data import ACCOUNT_NAMESPACE, ResearchIdentity
from gambling_research.features.common_split import LockedSplit, read_identity_key, read_locked_split
from gambling_research.features.publication import file_sha256
from gambling_research.loader import load_file

ROOT = Path(__file__).resolve().parents[3]
ACCEPTED = ROOT / "data/processed/session_common"
OUTPUT = ROOT / "data/processed/population"
SPLIT_SHA256 = "d97d005609a6cdf2617f9fab9da5dec4062a19d4d54a7f19f59c57d9a2aa72c6"
APPROVED_TRAINING_FREEZE = "fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a"
APPROVED_TRAINING_RELEASE = "9599ff6cc903817192ba27bd4b07c9b182b1f5d1d8cf20b247edf394136549cd"
APPROVED_APPLICATION = {
    "freeze_sha256": APPROVED_TRAINING_FREEZE,
    "training_release_sha256": APPROVED_TRAINING_RELEASE,
    "split_sha256": SPLIT_SHA256,
    "partitions": {"validation": 1500, "internal_test": 1500},
}
MARKER_SHA256 = "03e058d1d3fe567cb0e22cd875ad30d5e7e23b45810f9877f11aad8cfafc03ff"
PILOT_ROSTER_SHA256 = "8f7ad96a0ba742050cc575afa6e7444d087cb2206857f1c9c9afdbcaaae0b46d"
FX_SHA256 = "e4b5e238cdbd4c9f6d64b73ab8fd33b9a68047a1190d18d17f12781ba165e02b"
FX_PATH = ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml"
TOPOLOGY = (VERSION, ACTIVITY_GAP_MINUTES, 60)
PURPOSE_SIZES = {"pilot": 240, "p480": 480, "p960": 960}
_PROFILE_SEED = "ante-population-training-profile-v1"


def document_bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def fingerprint(value):
    return sha256(document_bytes(value)).hexdigest()


def pinned_json(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError("Pinned JSON fingerprint mismatch")
    return json.loads(raw)


@dataclass(frozen=True, slots=True)
class DatasetScope:
    dataset: str
    dataset_version: str
    provider_contracts: tuple[tuple[str, str], ...]
    source_roots: tuple[tuple[str, str], ...]
    accounts: tuple[str, ...]
    split_sha256: str
    partition: str
    purpose: str
    output_root: str
    namespace: str
    fx_sha256: str
    topology: tuple[str, int, int]

    def __post_init__(self):
        if not self.accounts or len(set(self.accounts)) != len(self.accounts):
            raise ValueError("Dataset scope requires a nonempty unique ordered roster")
        if not self.dataset or not self.partition or not self.purpose:
            raise ValueError("Dataset scope requires a dataset, partition and purpose")
        roots = dict(self.source_roots)
        if (len(roots) != len(self.source_roots) or roots.keys() != dict(self.provider_contracts).keys()
                or any(not Path(root).is_absolute() for root in roots.values())):
            raise ValueError("Declare one absolute root per authenticated provider package")

    @property
    def sha256(self):
        return fingerprint(asdict(self))

    @property
    def roster_sha256(self):
        return fingerprint(self.accounts)


@dataclass(frozen=True, slots=True)
class AccessGrant:
    scope_sha256: str
    dataset: str
    accounts: frozenset[str]
    partition: str
    purpose: str
    stages: frozenset[str]
    freeze_sha256: str | None = None

    def check(self, scope, account, stage, *, freeze_sha256=None):
        if (self.scope_sha256 != scope.sha256 or self.dataset != scope.dataset
                or self.partition != scope.partition or self.purpose != scope.purpose
                or self.accounts != frozenset(scope.accounts) or account not in self.accounts
                or stage not in self.stages or self.freeze_sha256 != freeze_sha256
                or (self.partition != "train" and self.freeze_sha256 is None)):
            raise PermissionError("Account, stage or frozen dependency is outside the access grant")


@dataclass(frozen=True, slots=True)
class TrainingFitScope:
    dataset: str
    ordered_accounts: tuple[str, ...]
    split_sha256: str
    scope_sha256: str
    purpose: str
    temporary: bool

    @classmethod
    def from_scope(cls, scope, locked):
        prove_membership(scope, locked)
        if scope.partition != "train":
            raise PermissionError("Fitting requires locked Training membership")
        temporary = scope.purpose != "full-training"
        if not temporary:
            training = {key for key, row in locked.rows.items() if row["split"] == "train"}
            if len(training) != 7000 or training != set(scope.accounts):
                raise PermissionError("A full Training fit requires the exact complete lock membership")
        return cls(scope.dataset, scope.accounts, scope.split_sha256, scope.sha256, scope.purpose, temporary)

    @property
    def sha256(self):
        return fingerprint(asdict(self))


@dataclass(frozen=True, slots=True)
class FrozenBinding:
    dataset: str
    fit_scope_sha256: str
    dependencies: tuple[tuple[str, str], ...]
    temporary: bool

    @property
    def sha256(self):
        return fingerprint(asdict(self))

    def check(self, dependency_paths: Mapping[str, Path], *, final=False):
        if final and self.temporary:
            raise PermissionError("A temporary profile freeze cannot be activated for final release")
        if (not self.dependencies or len(dict(self.dependencies)) != len(self.dependencies)
                or dependency_paths.keys() != dict(self.dependencies).keys()
                or any(file_sha256(dependency_paths[name]) != digest for name, digest in self.dependencies)):
            raise ValueError("Frozen artifact dependency mismatch")


@dataclass(frozen=True, slots=True)
class CommonBinding:
    scope_sha256: str
    ordered_accounts: tuple[str, ...]
    source_sha256: str
    split_sha256: str
    shards: tuple[tuple[str, str], ...]
    observation_keys_sha256: tuple[tuple[str, str], ...]
    schema_sha256: str
    topology: tuple[str, int, int]
    fx_sha256: str
    code_sha256: str
    runtime_sha256: str

    @property
    def sha256(self):
        return fingerprint(asdict(self))


def prove_membership(scope, locked):
    if (scope.dataset != locked.manifest["dataset_fingerprint"] or scope.split_sha256 != locked.manifest_sha256
            or any(key not in locked.accounts or locked.accounts[key].player_id != key
                   or locked.rows.get(key, {}).get("player_id") != key
                   or locked.rows[key]["split"] != scope.partition for key in scope.accounts)):
        raise PermissionError("Dataset scope differs from the authenticated split")


@dataclass(slots=True)
class _VerifiedCSV:
    name: str
    content: bytes

    def read_bytes(self):
        return self.content


def _locked_history_bytes(root, relative, expected_bytes, expected_sha256):
    parts = PurePosixPath(relative).parts
    if len(parts) < 3 or parts[0] != "csv" or ".." in parts or PurePosixPath(relative).suffix != ".csv":
        raise ValueError("Invalid locked provider history path")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as resources:
        directory = os.open(root, directory_flags)
        resources.callback(os.close, directory)
        for part in parts[:-1]:
            directory = os.open(part, directory_flags, dir_fd=directory)
            resources.callback(os.close, directory)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size != expected_bytes:
                raise ValueError("Source history differs from locked identity")
            content = source.read(expected_bytes + 1)
    if len(content) != expected_bytes or sha256(content).hexdigest() != expected_sha256:
        raise ValueError("Source history differs from locked identity")
    return _VerifiedCSV(parts[-1], content)


class RawOpener:
    def __init__(self, scope: DatasetScope, grant: AccessGrant, locked: LockedSplit, identity: ResearchIdentity):
        prove_membership(scope, locked)
        self.scope, self.grant, self.identity = scope, grant, identity
        self._accounts = {key: locked.accounts[key] for key in scope.accounts}
        self._roots = dict(scope.source_roots)

    def open(self, account, stage, *, freeze_sha256=None):
        self.grant.check(self.scope, account, stage, freeze_sha256=freeze_sha256)
        item = self._accounts[account]
        if self.identity.player_id(self.scope.namespace, item.provider_id) != account:
            raise PermissionError("Locked account has a different research identity")
        if item.source_package not in self._roots:
            raise PermissionError("Unexpected provider package")
        verified = _locked_history_bytes(self._roots[item.source_package], item.relative_path,
                                         item.file_size, item.source_sha256)
        # The accepted CSV parser receives the same bytes authenticated above.
        source = load_file(verified)
        source.path = Path(verified.name)
        return source, item


def load_lock():
    identity = ResearchIdentity(read_identity_key(ACCEPTED / "identity.key"))
    return identity, read_locked_split(ACCEPTED / "split-v1", identity=identity,
                                       expected_manifest_sha256=SPLIT_SHA256)


def profile_rosters(locked, pilot):
    """Nest the exact pilot prefix, then balance package by Training file-size quintile."""
    if len(pilot) != 240 or len(set(pilot)) != 240 or any(
            locked.rows.get(key, {}).get("split") != "train" for key in pilot):
        raise ValueError("Invalid pilot prefix for profile selection")
    training = [key for key, row in locked.rows.items() if row["split"] == "train"]
    strata, largest = {}, []
    pilot_set = set(pilot)
    for package in ("p1", "p2"):
        keys = sorted((key for key in training if locked.accounts[key].source_package == package),
                      key=lambda key: (locked.accounts[key].file_size, key))
        for band in range(5):
            members = keys[band * len(keys) // 5:(band + 1) * len(keys) // 5]
            ranked = sorted((key for key in members if key not in pilot_set),
                            key=lambda key: (fingerprint((_PROFILE_SEED, key)), key))
            if band == 4 and members and members[-1] in ranked:
                largest.append(members[-1])
                ranked.remove(members[-1])
            strata[band, package] = iter(ranked)
    selected = [*pilot, *largest]
    while len(selected) < 960:
        previous_count = len(selected)
        for stratum in sorted(strata):
            key = next(strata[stratum], None)
            if key is not None:
                selected.append(key)
            if len(selected) == 960:
                break
        if len(selected) == previous_count:
            raise ValueError("Insufficient locked Training membership for profiles")
    return {"pilot": tuple(pilot), "p480": tuple(selected[:480]), "p960": tuple(selected)}, tuple(largest)


def make_scope(purpose, locked):
    pilot = pinned_json(ACCEPTED / "pilot-v1/pilot_roster.json", PILOT_ROSTER_SHA256)
    if pilot["split_manifest_sha256"] != locked.manifest_sha256 or purpose not in PURPOSE_SIZES:
        raise PermissionError("Only the approved bounded population purposes are available")
    rosters, largest = profile_rosters(locked, pilot["selected_player_ids"])
    raw = ROOT / "data/raw"
    scope = DatasetScope(
        locked.manifest["dataset_fingerprint"], "provider-v4",
        tuple((package, file_sha256(raw / package / "README.md")) for package in ("p1", "p2")),
        tuple((package, str(raw / package)) for package in ("p1", "p2")), rosters[purpose],
        locked.manifest_sha256, "train", purpose, str(OUTPUT / purpose), ACCOUNT_NAMESPACE, FX_SHA256, TOPOLOGY,
    )
    prove_membership(scope, locked)
    return scope, tuple(key for key in largest if key in scope.accounts)


def shards(roster, size):
    if type(size) is not int or size < 1 or len(set(roster)) != len(roster):
        raise ValueError("Shard construction requires a positive size and unique ordered accounts")
    return tuple(tuple(roster[start:start + size]) for start in range(0, len(roster), size))


def roster_metadata(scope, locked, largest):
    entries = [locked.accounts[key] for key in scope.accounts]
    sizes = sorted(item.file_size for item in entries)
    return {
        "accounts": len(entries), "source_bytes": sum(sizes),
        "history_sizes_bytes": {"min": sizes[0], "p50": sizes[(len(sizes) - 1) // 2],
                                "p90": sizes[(len(sizes) - 1) * 9 // 10], "max": sizes[-1]},
        "by_package": dict(Counter(item.source_package for item in entries)),
        "by_currency": dict(Counter(item.currency or "unknown" for item in entries)),
        "targeted_largest_histories": len(largest),
    }
