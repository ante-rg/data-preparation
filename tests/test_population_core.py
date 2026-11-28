from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pyarrow as pa
import pytest

from gambling_research.features.common_data import ResearchIdentity
from gambling_research.features.common_split import LockedSplit, RosterAccount
from gambling_research.population import checkpoint, plan, scope
from gambling_research.population.extract import _identities, verify_global_uniqueness, write_table


def _scope(tmp_path):
    identity = ResearchIdentity(b"s" * 32)
    dataset = "d" * 64
    digest = "a" * 64
    records, split, keys = {}, {}, []
    content = b"player_id,event_type\np,ROUND\n"
    for index, partition in enumerate(("train", "validation", "internal_test"), 1):
        provider_id = f"fixture-{index}"
        key = identity.player_id("fixture", provider_id)
        keys.append(key)
        records[key] = RosterAccount(
            key, "p1", provider_id, f"csv/net/{provider_id}.csv", "EUR", "known",
            sha256(content).hexdigest(), False, len(content),
        )
        split[key] = {"player_id": key, "split": partition, "split_version": "fixture"}
    root = tmp_path / "provider"
    (root / "csv/net").mkdir(parents=True)
    (root / records[keys[0]].relative_path).write_bytes(content)
    locked = LockedSplit(split, records, {"dataset_fingerprint": dataset}, digest)
    selection = scope.DatasetScope(dataset, "fixture-v4", (("p1", digest),), (("p1", str(root)),),
                                   (keys[0],), digest, "train", "profile", str(tmp_path / "output"),
                                   "fixture", digest, ("activity-v1", 60, 60))
    grant = scope.AccessGrant(selection.sha256, dataset, frozenset(selection.accounts), "train", "profile",
                              frozenset({"common"}))
    return selection, grant, locked, identity, keys, root


def test_unauthorized_membership_or_stage_rejected_before_resolving_source(tmp_path, monkeypatch):
    selection, grant, locked, identity, keys, _ = _scope(tmp_path)
    opener = scope.RawOpener(selection, grant, locked, identity)
    monkeypatch.setattr(scope, "_locked_history_bytes", lambda *_: pytest.fail("Path resolved before authorization"))
    for key, stage in ((keys[1], "common"), (keys[2], "common"), (keys[0], "fit")):
        with pytest.raises(PermissionError):
            opener.open(key, stage)
    with pytest.raises(PermissionError, match="authenticated split"):
        scope.RawOpener(replace(selection, accounts=tuple(keys)), grant, locked, identity)
    with pytest.raises(PermissionError, match="authenticated split"):
        scope.RawOpener(replace(selection, split_sha256="0" * 64), grant, locked, identity)


def test_exact_opened_bytes_and_path_substitution(tmp_path, monkeypatch):
    selection, grant, locked, identity, keys, root = _scope(tmp_path)
    opener = scope.RawOpener(selection, grant, locked, identity)
    item = locked.accounts[keys[0]]
    source, _ = opener.open(keys[0], "common")
    assert source.raw["event_type"].tolist() == ["ROUND"]
    assert source.sha256 == item.source_sha256
    path = root / item.relative_path
    path.write_bytes(path.read_bytes().replace(b"ROUND", b"OTHER"))
    monkeypatch.setattr(scope, "load_file", lambda _: pytest.fail("Substituted history was parsed"))
    with pytest.raises(ValueError, match="locked identity"):
        opener.open(keys[0], "common")
    outside = tmp_path / "same-bytes.csv"
    outside.write_bytes(b"player_id,event_type\np,ROUND\n")
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(OSError):
        opener.open(keys[0], "common")
    locked.accounts[keys[0]] = replace(item, relative_path="csv/../../same-bytes.csv")
    with pytest.raises(ValueError, match="provider history path"):
        scope.RawOpener(selection, grant, locked, identity).open(keys[0], "common")


def test_fitting_isolation_and_temporary_freeze(tmp_path):
    selection, _, locked, _, keys, _ = _scope(tmp_path)
    fit = scope.TrainingFitScope.from_scope(selection, locked)
    assert fit.temporary and fit.ordered_accounts == (keys[0],)
    with pytest.raises(PermissionError, match="exact complete"):
        scope.TrainingFitScope.from_scope(replace(selection, purpose="full-training"), locked)
    with pytest.raises(PermissionError, match="requires locked Training"):
        scope.TrainingFitScope.from_scope(replace(selection, accounts=(keys[1],), partition="validation"), locked)
    path = tmp_path / "learned"
    path.write_bytes(b"fixture proof")
    freeze = scope.FrozenBinding(selection.dataset, fit.sha256, (("model", sha256(path.read_bytes()).hexdigest()),), True)
    freeze.check({"model": path})
    with pytest.raises(PermissionError, match="temporary"):
        freeze.check({"model": path}, final=True)
    path.write_bytes(b"updated model")
    with pytest.raises(ValueError, match="mismatch"):
        freeze.check({"model": path})


def test_profile_rosters_nested_and_outcome_blind():
    rows, accounts, pilot = {}, {}, []
    for package in ("p1", "p2"):
        for i in range(1100):
            key = f"{package}.{i}"
            rows[key] = {"split": "train" if i < 1000 else "validation"}
            accounts[key] = SimpleNamespace(source_package=package, file_size=i, recorded_activation=not i % 3)
            if 10 <= i < 130:
                pilot.append(key)
    locked = SimpleNamespace(rows=rows, accounts=accounts)
    profiles, targeted = scope.profile_rosters(locked, pilot)
    assert profiles["p480"] == profiles["p960"][:480]
    assert profiles["pilot"] == profiles["p480"][:240] == tuple(pilot)
    assert targeted == ("p1.999", "p2.999")
    assert not any(rows[key]["split"] != "train" for key in profiles["p960"])
    for item in accounts.values():
        item.recorded_activation = not item.recorded_activation
    assert scope.profile_rosters(locked, pilot) == (profiles, targeted)
    assert [key for shard in scope.shards(profiles["p480"], 17) for key in shard] == list(profiles["p480"])


def test_complete_training_preserves_profile_prefix_and_exact_lock(tmp_path, monkeypatch):
    selection, _, locked, _, keys, _ = _scope(tmp_path)
    for i in range(6999):
        key = f"synthetic-training-{i:04d}"
        locked.accounts[key] = replace(locked.accounts[keys[0]], player_id=key)
        locked.rows[key] = {"player_id": key, "split": "train"}
    monkeypatch.setattr(plan, "make_scope", lambda purpose, _: (selection, selection.accounts))
    full, largest = plan.execution_scope(plan.TRAINING, locked)
    assert full.accounts[:1] == largest == selection.accounts
    assert len(full.accounts) == len(set(full.accounts)) == 7000
    assert set(full.accounts).isdisjoint(keys[1:])
    assert not scope.TrainingFitScope.from_scope(full, locked).temporary
    del locked.rows[full.accounts[-1]]
    with pytest.raises(PermissionError, match="exact complete"):
        plan.execution_scope(plan.TRAINING, locked)


def test_checkpoint_interruption_recovery_and_corruption(tmp_path):
    target = tmp_path / "stage" / "shard"
    def interrupted(scratch):
        (scratch / "partial").write_text("interrupted")
        raise InterruptedError

    with pytest.raises(InterruptedError):
        checkpoint.StageCheckpoint.run(target, {"test": 1}, interrupted)
    assert not target.exists()

    def complete(scratch):
        (scratch / "complete").write_text("ready")
        return {"rows": 2}

    result, reused = checkpoint.StageCheckpoint.run(target, {"test": 1}, complete)
    assert not reused
    same, reused = checkpoint.StageCheckpoint.run(target, {"test": 1}, interrupted)
    assert reused and result.sha256 == same.sha256
    assert checkpoint.StageCheckpoint.open(target, expected_sha256=result.sha256).record["evidence"] == {"rows": 2}
    with pytest.raises(ValueError, match="stale checkpoint"):
        checkpoint.StageCheckpoint.open(target, {"test": 2})
    (target / "complete").write_text("changed")
    with pytest.raises(ValueError, match="payload authentication"):
        checkpoint.StageCheckpoint.open(target, expected_sha256=result.sha256)


def test_disk_backed_global_uniqueness_rejects_cross_shard_duplicate(tmp_path):
    accounts = []
    for index in range(2):
        root = tmp_path / str(index)
        root.mkdir()
        event = sha256(b"same event across accounts").digest()
        (root / "event-identity.bin").write_bytes(event)
        assert list(_identities(root / "event-identity.bin")) == [(event,)]
        for name, key in scope_keys().items():
            write_table(root / f"{name}.parquet", pa.table({key: [f"id-{index}"]}))
        accounts.append(SimpleNamespace(directory=root))
    with pytest.raises(ValueError, match="Duplicate source event"):
        verify_global_uniqueness(tmp_path / "identity.sqlite", accounts)


def scope_keys():
    from gambling_research.features.common_fields import PRIMARY_KEYS
    return PRIMARY_KEYS


def test_memory_envelope_stops_and_records_attempts(tmp_path, monkeypatch):
    monkeypatch.setattr(checkpoint, "_memory_available", lambda: 8 * checkpoint.GIB)
    monkeypatch.setattr(checkpoint.shutil, "disk_usage", lambda _: SimpleNamespace(free=30 * checkpoint.GIB))
    monkeypatch.setattr(checkpoint, "_proc_tree", lambda _: (0.0, 3 * checkpoint.GIB, 3 * checkpoint.GIB))
    report = tmp_path / "resources.json"
    with pytest.raises(RuntimeError, match="rss"):
        with checkpoint.ResourceGuard(report, checkpoint.ResourceConfig(), "fixture", hard=False):
            pass
    assert '"limit":"rss"' in report.read_text()
    with pytest.raises(ValueError, match="envelope"):
        checkpoint.ResourceConfig(account_workers=3)
