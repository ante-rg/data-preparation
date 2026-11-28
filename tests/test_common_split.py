"""Independent synthetic checks for the grouped split and its private lock."""

from collections import Counter
from dataclasses import replace
import stat

import pytest

from gambling_research.features.common_data import ACCOUNT_NAMESPACE, ResearchIdentity
from gambling_research.features.common_split import (
    AdmittedRoster, ExposureInventory, RosterAccount, SPLIT_TARGETS,
    allocate_splits, create_identity_key, publish_locked_split, read_identity_key,
    read_locked_split, split_summary,
)


EVIDENCE = {"synthetic_record": "a" * 64}
SMALL_TARGETS = {"train": 6, "validation": 3, "internal_test": 3}


def account(player_id, package, status, currency="EUR", *, provider_id=None):
    provider_id = provider_id or player_id
    return RosterAccount(player_id, package, provider_id, f"csv/1/{provider_id}.csv",
                         currency, "known", "a" * 64, status, 20)


def small_accounts():
    return [account(f"{prefix}{i}", prefix[:2], prefix.endswith("y"), "UAH" if prefix == "p2y" else "EUR")
            for prefix, size in (("p1n", 4), ("p1y", 2), ("p2n", 3), ("p2y", 3)) for i in range(size)]


def test_integer_quotas_activation_strata_and_reproducible_exclusion():
    accounts = small_accounts()
    exposed = {"p1n0", "p1n1", "p1n2", "p2n0", "p2n1", "p2y0", "p2y2"}
    def assign(accounts):
        return allocate_splits(accounts, exposed, targets=SMALL_TARGETS, seed="fixed-unit-seed")
    rows = assign(accounts)
    assert rows == assign(reversed(accounts))
    assert len({r["player_id"] for r in rows}) == 12
    split_ids = {name: {r["player_id"] for r in rows if r["split"] == name} for name in SMALL_TARGETS}
    # Initially 4, 2, 3, 3 accounts: the 3 test quotas are 1, 0, 1, 1.
    assert split_ids["internal_test"] == {"p1n3", "p2n2", "p2y1"}
    # Remaining sizes 3, 2, 2, 2 yield validation quotas 1, 1, 1, 0.
    # Sorting the validation hash within each of those three groups selects the IDs below.
    assert split_ids["validation"] == {"p1n2", "p1y1", "p2n1"}
    assert split_ids["internal_test"].isdisjoint(exposed)
    assert split_ids["train"].isdisjoint(split_ids["validation"] | split_ids["internal_test"])
    summary = split_summary(accounts, rows)
    assert summary["counts"] == SMALL_TARGETS
    assert summary["currencies"]["validation"] == {"EUR": 3}
    assert summary["currencies"]["internal_test"] == {"EUR": 2, "UAH": 1}


def test_shortfall_and_contradictory_mappings_fail():
    accounts = small_accounts()
    with pytest.raises(ValueError, match="stratum quota"):
        allocate_splits(accounts, {"p1n0", "p1n1", "p1n2", "p1n3"}, targets=SMALL_TARGETS)
    with pytest.raises(ValueError, match="outside"):
        allocate_splits(accounts, {"unknown"}, targets=SMALL_TARGETS)
    with pytest.raises(ValueError, match="contradictory"):
        allocate_splits([*accounts, replace(accounts[0], player_id="another", source_package="p2")], set())
    with pytest.raises(ValueError, match="contradictory"):
        allocate_splits([*accounts, replace(accounts[0], relative_path="csv/1/different.csv")], set())
    with pytest.raises(ValueError, match="does not cover"):
        split_summary(accounts, ())


def test_unresolved_exposure_refuses_any_lock(tmp_path):
    identity = ResearchIdentity(b"t" * 32)
    player_id = identity.player_id(ACCOUNT_NAMESPACE, "provider")
    roster = AdmittedRoster((account(player_id, "p1", False, provider_id="provider"),), "b" * 64, EVIDENCE)
    inventory = ExposureInventory({"previous": frozenset({player_id})}, {"previous": EVIDENCE}, ("missing roster",))
    directory = tmp_path / "locked"
    with pytest.raises(ValueError, match="incomplete"):
        publish_locked_split(directory, roster, inventory, identity=identity)
    assert not directory.exists()


def test_full_size_lock_immutable_and_verified(tmp_path):
    pytest.importorskip("pyarrow")
    identity = ResearchIdentity(b"s" * 32)
    accounts = tuple(account(identity.player_id(ACCOUNT_NAMESPACE, str(i)), "p1" if i < 4000 else "p2",
                             i % 10 == 0, provider_id=str(i)) for i in range(10000))
    roster = AdmittedRoster(accounts, "b" * 64, EVIDENCE)
    exposed = frozenset(a.player_id for a in accounts[10:70])
    inventory = ExposureInventory({"previous": exposed}, {"previous": EVIDENCE})
    directory = tmp_path / "locked"
    locked = publish_locked_split(directory, roster, inventory, identity=identity)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert Counter(row["split"] for row in locked.rows.values()) == SPLIT_TARGETS
    assert all(locked.rows[key]["split"] != "internal_test" for key in exposed)
    assert read_locked_split(directory, identity=identity, expected_manifest_sha256=locked.manifest_sha256) == locked
    with pytest.raises(ValueError, match="already exists"):
        publish_locked_split(directory, roster, inventory, identity=identity)
    with pytest.raises(ValueError, match="identity key"):
        read_locked_split(directory, identity=ResearchIdentity(b"T" * 32))
    with pytest.raises(ValueError, match="hash mismatch"):
        read_locked_split(directory, identity=identity, expected_manifest_sha256="c" * 64)
    path = directory / "exposure.json"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="hash mismatch"):
        read_locked_split(directory, identity=identity)


def test_identity_key_is_explicit_private_and_not_replaceable(tmp_path):
    path = tmp_path / "key"
    create_identity_key(path)
    secret = read_identity_key(path)
    assert len(secret) == 32
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        create_identity_key(path)
    assert read_identity_key(path) == secret
    link = tmp_path / "alias"
    link.symlink_to(path)
    with pytest.raises(OSError):
        read_identity_key(link)
    path.chmod(0o640)
    with pytest.raises(ValueError, match="owner-only"):
        read_identity_key(path)
