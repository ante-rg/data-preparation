"""Deterministic grouped allocation and immutable split evidence for provider v4."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from secrets import token_bytes
import stat
import tempfile
from typing import Mapping

from .common_data import ACCOUNT_NAMESPACE, IDENTITY_VERSION, ResearchIdentity
from .publication import _writer_lock, file_sha256


SPLIT_VERSION = "provider-v4-account-split-v1"
SPLIT_SEED = "ante-provider-v4-account-split-v1-2026-11-26"
SPLIT_TARGETS = {"train": 7000, "validation": 1500, "internal_test": 1500}
ALLOCATION = {
    "strata": ["source_package", "recorded_activation"],
    "reserve_order": ["internal_test", "validation", "train"],
    "quota_method": "floor proportional quotas, largest integer remainder first",
    "quota_ties": "ascending package, then false before true activation",
    "test_denominator": "all accounts per stratum before reservation",
    "validation_denominator": "all remaining accounts per stratum after reservation",
    "selection": "SHA-256 of canonical JSON [seed, split, player_id], then player_id",
    "test_shortfall": "raise if any stratum has fewer eligible accounts than its quota",
}
_ARTIFACTS = {"roster.json", "exposure.json", "splits.parquet", "manifest.json"}
_PACKAGE = re.compile(r"[A-Za-z0-9_-]+")
_DIGEST = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class RosterAccount:
    player_id: str
    source_package: str
    provider_id: str
    relative_path: str
    currency: str
    currency_status: str
    source_sha256: str
    recorded_activation: bool
    file_size: int

    @property
    def stratum(self) -> tuple[str, bool]:
        return self.source_package, self.recorded_activation


@dataclass(frozen=True, slots=True)
class AdmittedRoster:
    accounts: tuple[RosterAccount, ...]
    dataset_fingerprint: str
    evidence_sha256: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class ExposureInventory:
    """Each reason maps to source evidence and all accounts covered by it."""

    accounts_by_reason: Mapping[str, frozenset[str]]
    evidence_by_reason: Mapping[str, Mapping[str, str]]
    unresolved: tuple[str, ...] = ()

    @property
    def exposed_accounts(self) -> frozenset[str]:
        return frozenset().union(*self.accounts_by_reason.values())


@dataclass(frozen=True, slots=True)
class LockedSplit:
    rows: dict[str, dict[str, str]]
    accounts: dict[str, RosterAccount]
    manifest: dict
    manifest_sha256: str


def read_identity_key(path: Path) -> bytes:
    """Read only from a regular, owner-only key file without following a symlink."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        status = os.fstat(stream.fileno())
        if (not stat.S_ISREG(status.st_mode) or status.st_uid != os.geteuid()
                or stat.S_IMODE(status.st_mode) not in {0o400, 0o600}):
            raise ValueError("Identity key must be an owner-only regular file with mode 0400 or 0600")
        secret = stream.read(33)
    if len(secret) != 32:
        raise ValueError("Identity key file must contain exactly 32 binary bytes")
    return secret


def create_identity_key(path: Path) -> None:
    """Create a new local key explicitly and refuse replacement."""
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(token_bytes(32))


def canonical_json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8") + b"\n"


def _json_digest(value) -> str:
    return sha256(canonical_json(value)).hexdigest()


def _require_evidence(evidence: Mapping[str, str]) -> None:
    if not evidence or any(not name or not _DIGEST.fullmatch(digest) for name, digest in evidence.items()):
        raise ValueError("Evidence requires named SHA-256 fingerprints")


def _account_index(accounts) -> dict[str, RosterAccount]:
    result = {}
    provider_ids = set()
    paths = set()
    for account in accounts:
        path = Path(account.relative_path)
        location = account.source_package, account.relative_path
        if (not account.player_id.strip() or not _PACKAGE.fullmatch(account.source_package)
                or not account.provider_id.strip() or not account.currency.strip()
                or not account.currency_status.strip() or len(path.parts) != 3 or path.parts[0] != "csv"
                or ".." in path.parts or path.suffix != ".csv" or path.as_posix() != account.relative_path
                or not _DIGEST.fullmatch(account.source_sha256)
                or type(account.file_size) is not int or account.file_size <= 0
                or type(account.recorded_activation) is not bool):
            raise ValueError("Invalid admitted account metadata")
        if account.player_id in result or account.provider_id in provider_ids or location in paths:
            raise ValueError("Duplicate or contradictory account mapping")
        result[account.player_id] = account
        provider_ids.add(account.provider_id)
        paths.add(location)
    return result


def _validate_inventory(inventory: ExposureInventory, accounts) -> None:
    if not inventory.accounts_by_reason or set(inventory.accounts_by_reason) != set(inventory.evidence_by_reason):
        raise ValueError("Each known exposure roster requires contemporaneous evidence")
    for evidence in inventory.evidence_by_reason.values():
        _require_evidence(evidence)
    if inventory.exposed_accounts - set(accounts):
        raise ValueError("Exposure inventory references accounts outside the admitted roster")
    if not all(isinstance(reason, str) and reason.strip() for reason in inventory.unresolved):
        raise ValueError("Every unresolved exposure requires a specific description")


def _quotas(stratum_sizes: Mapping, target: int) -> dict:
    if not target:
        return dict.fromkeys(stratum_sizes, 0)
    total = sum(stratum_sizes.values())
    fractions = {key: divmod(size * target, total) for key, size in stratum_sizes.items()}
    result = {key: floor for key, (floor, _) in fractions.items()}
    ties = sorted(result, key=lambda key: (-fractions[key][1], key))
    for key in ties[:target - sum(result.values())]:
        result[key] += 1
    return result


def _reserve(candidates, *, split, quota, seed):
    if len(candidates) < quota:
        raise ValueError(f"Insufficient eligible accounts for the {split} stratum quota")
    ranked = sorted(candidates, key=lambda player_id: (_json_digest([seed, split, player_id]), player_id))
    return set(ranked[:quota])


def allocate_splits(accounts, exposed_accounts, *, targets=SPLIT_TARGETS, seed=SPLIT_SEED):
    """Set exact whole-account assignments using integer quotas and stable ranks."""
    accounts = _account_index(accounts)
    exposed_accounts = set(exposed_accounts)
    if exposed_accounts - set(accounts):
        raise ValueError("Exposure inventory references accounts outside the admitted roster")
    if (not accounts or set(targets) != set(SPLIT_TARGETS)
            or any(type(n) is not int or n < 0 for n in targets.values())
            or sum(targets.values()) != len(accounts)
            or not isinstance(seed, str) or not seed.strip()):
        raise ValueError("Invalid split targets, roster size or seed")

    groups = defaultdict(set)
    for account in accounts.values():
        groups[account.stratum].add(account.player_id)
    test_quotas = _quotas({key: len(ids) for key, ids in groups.items()}, targets["internal_test"])
    assignments = {}
    for key in sorted(groups):
        selected = _reserve(groups[key] - exposed_accounts, split="internal_test", quota=test_quotas[key], seed=seed)
        groups[key] -= selected
        assignments.update(dict.fromkeys(selected, "internal_test"))

    validation_quotas = _quotas({key: len(ids) for key, ids in groups.items()}, targets["validation"])
    for key in sorted(groups):
        selected = _reserve(groups[key], split="validation", quota=validation_quotas[key], seed=seed)
        assignments.update(dict.fromkeys(selected, "validation"))
        assignments.update(dict.fromkeys(groups[key] - selected, "train"))
    return tuple({"player_id": player_id, "split": assignments[player_id], "split_version": SPLIT_VERSION}
                 for player_id in sorted(assignments))


def split_summary(accounts, rows) -> dict:
    """Summaries of assignments without exposing individual identities or outcome counts per currency."""
    accounts = _account_index(accounts)
    counts = Counter()
    currencies = defaultdict(Counter)
    strata = defaultdict(Counter)
    seen = set()
    for row in rows:
        player_id, split = row["player_id"], row["split"]
        if player_id in seen or player_id not in accounts or split not in SPLIT_TARGETS:
            raise ValueError("Invalid split summary join")
        seen.add(player_id)
        counts[split] += 1
        account = accounts[player_id]
        strata[split][f"{account.source_package}/activation_{str(account.recorded_activation).lower()}"] += 1
        currencies[split][account.currency] += 1
    if set(accounts) != seen:
        raise ValueError("Split summary does not cover the account roster")
    return {"counts": dict(counts), "currencies": dict(currencies), "strata": dict(strata)}


def _roster_payload(roster: AdmittedRoster) -> dict:
    return {"dataset_fingerprint": roster.dataset_fingerprint, "evidence_sha256": dict(roster.evidence_sha256),
            "accounts": [asdict(a) for a in sorted(roster.accounts, key=lambda a: a.player_id)]}


def exposure_payload(inventory: ExposureInventory) -> dict:
    return {"accounts_by_reason": {reason: sorted(ids) for reason, ids in inventory.accounts_by_reason.items()},
            "evidence_by_reason": {reason: dict(evidence) for reason, evidence in inventory.evidence_by_reason.items()},
            "unresolved": list(inventory.unresolved)}


def _prove_inputs(roster, inventory, identity):
    accounts = _account_index(roster.accounts)
    _require_evidence(roster.evidence_sha256)
    if not _DIGEST.fullmatch(roster.dataset_fingerprint):
        raise ValueError("Invalid dataset fingerprint")
    for account in accounts.values():
        if identity.player_id(ACCOUNT_NAMESPACE, account.provider_id) != account.player_id:
            raise ValueError("Research account mapping does not match the identity key")
    _validate_inventory(inventory, accounts)
    if inventory.unresolved:
        raise ValueError("Exposure inventory is incomplete; the split cannot be locked")
    return accounts


def publish_locked_split(directory: Path, roster: AdmittedRoster, inventory: ExposureInventory, *,
                         identity: ResearchIdentity) -> LockedSplit:
    """Stage and verify the complete lock, then publish to a single new private directory."""
    _prove_inputs(roster, inventory, identity)
    rows = allocate_splits(roster.accounts, inventory.exposed_accounts)
    from .common_parquet import write_split_parquet

    directory = Path(directory)
    directory.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _writer_lock(directory.parent), tempfile.TemporaryDirectory(prefix=".split-", dir=directory.parent) as temp:
        if directory.exists() or directory.is_symlink():
            raise ValueError("A locked split directory already exists")
        stage = Path(temp) / "lock"
        stage.mkdir(mode=0o700)
        (stage / "roster.json").write_bytes(canonical_json(_roster_payload(roster)))
        (stage / "exposure.json").write_bytes(canonical_json(exposure_payload(inventory)))
        write_split_parquet(stage / "splits.parquet", rows)
        manifest = {
            "split_version": SPLIT_VERSION, "seed": SPLIT_SEED, "targets": SPLIT_TARGETS,
            "allocation": ALLOCATION, "dataset_fingerprint": roster.dataset_fingerprint,
            "identity_policy": IDENTITY_VERSION, "identity_key_fingerprint": identity.key_fingerprint,
            "artifacts_sha256": {name: file_sha256(stage / name) for name in sorted(_ARTIFACTS - {"manifest.json"})},
            "summary": split_summary(roster.accounts, rows),
        }
        (stage / "manifest.json").write_bytes(canonical_json(manifest))
        verified = read_locked_split(stage, identity=identity)
        os.rename(stage, directory)
    return verified


def _restricted_json(directory, name, expected=None):
    path = directory / name
    if path.is_symlink():
        raise ValueError("Split artifacts must be regular files")
    content = path.read_bytes()
    digest = sha256(content).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError("Split metadata artifact hash mismatch")
    return json.loads(content), digest


def read_locked_split(directory: Path, *, identity: ResearchIdentity, expected_manifest_sha256: str | None = None):
    """Verify a pinned split against both its restricted evidence and deterministic allocation."""
    from .common_parquet import read_split_parquet

    directory = Path(directory)
    status = directory.lstat()
    if (not stat.S_ISDIR(status.st_mode) or status.st_uid != os.geteuid()
            or stat.S_IMODE(status.st_mode) & 0o077):
        raise ValueError("A locked split requires an owner-only directory")
    if set(path.name for path in directory.iterdir()) != _ARTIFACTS:
        raise ValueError("Split artifact set is incomplete or unexpected")
    manifest, manifest_hash = _restricted_json(directory, "manifest.json", expected_manifest_sha256)
    expected = manifest["artifacts_sha256"]
    if (set(expected) != _ARTIFACTS - {"manifest.json"} or manifest["identity_policy"] != IDENTITY_VERSION
            or manifest["identity_key_fingerprint"] != identity.key_fingerprint
            or manifest["split_version"] != SPLIT_VERSION or manifest["seed"] != SPLIT_SEED
            or manifest["targets"] != SPLIT_TARGETS or manifest["allocation"] != ALLOCATION):
        raise ValueError("Unsupported split configuration or identity key")
    roster_record, _ = _restricted_json(directory, "roster.json", expected["roster.json"])
    roster = AdmittedRoster(tuple(RosterAccount(**item) for item in roster_record["accounts"]),
                            roster_record["dataset_fingerprint"], roster_record["evidence_sha256"])
    inventory_record, _ = _restricted_json(directory, "exposure.json", expected["exposure.json"])
    inventory = ExposureInventory({name: frozenset(ids) for name, ids in inventory_record["accounts_by_reason"].items()},
                                  inventory_record["evidence_by_reason"], tuple(inventory_record["unresolved"]))
    accounts = _prove_inputs(roster, inventory, identity)
    rows = read_split_parquet(directory / "splits.parquet", expected_sha256=expected["splits.parquet"]).to_pylist()
    if (manifest["dataset_fingerprint"] != roster.dataset_fingerprint
            or tuple(rows) != allocate_splits(accounts.values(), inventory.exposed_accounts)
            or manifest["summary"] != split_summary(accounts.values(), rows)):
        raise ValueError("Split rows, allocation or evidence do not reconcile")
    return LockedSplit({row["player_id"]: row for row in rows}, accounts, manifest, manifest_hash)
