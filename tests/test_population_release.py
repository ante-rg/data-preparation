from dataclasses import replace
from hashlib import sha256

import pyarrow as pa
import pytest

from gambling_research.population import release as population


ACCESS = population.ReleaseAccess("fixture", "train", "profile", "1" * 64)
SCOPES = {"player_id": pa.string(), "session_id": pa.string()}


def _keys(players, sessions):
    return pa.table({name: pa.array(values, type=SCOPES[name])
                     for name, values in zip(SCOPES, (players, sessions), strict=True)})


def _scope_shards():
    return [("0", _keys(["a", "a"], ["s0", "s1"])), ("1", _keys(["b"], ["s0"]))]


def _features(shards):
    return [(name, keys.append_column("amount", pa.array([0., None][:len(keys)], type=pa.float64()))
             .append_column("game", pa.array([1, 2][:len(keys)], type=pa.int64()))) for name, keys in shards]


def _markers(shards):
    return [(name, keys.append_column("indicator", pa.array([0, None][:len(keys)], type=pa.int8())))
            for name, keys in shards]


def _build(writer, shards):
    writer.add_keys("train", "state", shards)
    writer.add_view("features", "F1", "game", "state", "train", _features(shards),
                    dictionary={"physical": ["amount", "game"]})
    writer.add_projection("features", "F1", "original", "state", "train",
                          source=("features", "F1", "game", "state", "train"),
                          columns=["amount"], dictionary={"logical": ["amount"]},
                          alias_control=[(n, t.drop_columns("game")) for n, t in _features(shards)])
    writer.add_view("markers", "F1", "game", "state", "train", _markers(shards),
                    dictionary={"markers": ["indicator"]})


def test_release_roles_projection_and_authorization(tmp_path):
    root = tmp_path / "release"
    with population.ReleaseWriter(root, access_scope=ACCESS, provenance={"note": "fixture"}) as writer:
        _build(writer, _scope_shards())
        digest = writer.publish()
    grant = replace(ACCESS, roles=frozenset({"features"}))
    opened = population.open_release(root, expected_sha256=digest, access_scope=grant)
    table, following = opened.read_features("F1", "original", "state", "train")
    assert table.keys.to_pylist() == [{"player_id": "a", "session_id": "s0"},
                                     {"player_id": "a", "session_id": "s1"}]
    assert following.values["amount"].to_pylist() == [0.]
    assert table.values.to_pylist() == [{"amount": 0.}, {"amount": None}]
    assert table.dictionary == {"logical": ["amount"]}
    assert table.provenance["release_manifest_sha256"] == digest
    with pytest.raises(PermissionError, match="authorization"):
        opened.read_features("F1", "original", "state", "validation")
    with pytest.raises(PermissionError, match="authorization"):
        opened.read_markers("F1", "game", "state", "train")
    with pytest.raises(ValueError, match="authorization"):
        population.open_release(root, expected_sha256=digest, access_scope=replace(ACCESS, roster_sha256="2" * 64))
    assert len(opened.verify()["views"]) == 2


def test_release_refuses_wrong_shards_domain_and_keys(tmp_path):
    with population.ReleaseWriter(tmp_path / "dupes", access_scope=ACCESS, provenance={}) as writer:
        shards = [("0", _keys(["a"], ["s0"])), ("1", _keys(["a"], ["s1"]))]
        _build(writer, shards)
        with pytest.raises(ValueError, match="cross-shard account"):
            writer.publish()
    assert not (tmp_path / "dupes" / ".current").exists()

    root = tmp_path / "invalid"
    with population.ReleaseWriter(root, access_scope=ACCESS, provenance={}) as writer:
        shards = _scope_shards()
        writer.add_keys("train", "state", shards)
        with pytest.raises(ValueError, match="shard order"):
            writer.add_view("features", "F1", "game", "state", "train", _features(shards)[::-1], dictionary={})
        reordered = [("0", _features(shards)[0][1].take(pa.array([1, 0]))), _features(shards)[1]]
        with pytest.raises(ValueError, match="observation keys"):
            writer.add_view("features", "F1", "game", "state", "train", reordered, dictionary={})
        invalid = shards[0][1].append_column("indicator", pa.array([2, None], type=pa.int8()))
        with pytest.raises(ValueError, match="nullable marker"):
            writer.add_view("markers", "F1", "game", "state", "train",
                            [("0", invalid), _markers(shards)[1]], dictionary={})
        with pytest.raises(ValueError, match="Reserved"):
            writer.add_view("features", "F1", "game", "state", "train",
                            [(shard, t.append_column("outcome", pa.array([1] * len(t))))
                             for shard, t in shards], dictionary={})


def test_release_staging_and_interrupted_activation_recovery(tmp_path, monkeypatch):
    root = tmp_path / "release"
    identifier = "9" * 32
    replace_link = population._replace_link
    def fail(*args, **kwargs):
        raise InterruptedError("fixture")
    monkeypatch.setattr(population, "_replace_link", fail)
    with population.ReleaseWriter(root, access_scope=ACCESS, provenance={}, generation_id=identifier) as writer:
        _build(writer, _scope_shards())
        with pytest.raises(InterruptedError):
            writer.publish()
    assert not (root / population.CURRENT).exists()
    orphan = root / population.GENERATIONS / identifier
    digest = sha256((orphan / "manifest.json").read_bytes()).hexdigest()
    before = (orphan / "manifest.json").stat().st_ino
    monkeypatch.setattr(population, "_replace_link", replace_link)
    with population.ReleaseWriter(root, access_scope=ACCESS, provenance={}, generation_id=identifier) as writer:
        _build(writer, _scope_shards())
        assert writer.publish() == digest
    assert (orphan / "manifest.json").stat().st_ino == before
    opened = population.open_release(root, expected_sha256=digest, access_scope=ACCESS)
    path = next((orphan / "views" / "0").glob("*.parquet"))
    with path.open("ab") as handle:
        handle.write(b"corrupt")
    with pytest.raises(ValueError, match="digest differs"):
        list(opened.read_features("F1", "game", "state", "train"))


def test_release_freeze_authentication_for_surrogate_holdout(tmp_path):
    root = tmp_path / "surrogate"
    content = b'{"lifetime":"training","release_eligible":true,"dataset":"fixture"}'
    freeze_path = tmp_path / "frozen.json"
    freeze_path.write_bytes(content)
    digest = sha256(content).hexdigest()
    access = population.ReleaseAccess("fixture", "validation", "frozen-application", "2" * 64, digest)
    shards = _scope_shards()
    with population.ReleaseWriter(root, access_scope=access, provenance={}) as writer:
        writer.add_dependency("freeze", freeze_path, expected_sha256=digest)
        writer.add_keys("validation", "state", shards)
        writer.add_view("features", "F1", "game", "state", "validation", _features(shards),
                        dictionary={}, dependencies=("freeze",))
        manifest = writer.publish()
    reader = population.open_release(root, expected_sha256=manifest, access_scope=access)
    assert sum(batch.keys.num_rows for batch in reader.read_features("F1", "game", "state", "validation")) == 3
    (reader.directory / "dependencies" / "freeze").write_text("swapped")
    with pytest.raises(ValueError, match="digest differs"):
        list(reader.read_features("F1", "game", "state", "validation"))


def test_candidate_holdout_requires_separate_approval_of_exact_frozen_bytes(tmp_path, monkeypatch):
    from gambling_research.population.scope import document_bytes

    content = b'{"lifetime":"training","release_eligible":false,"dataset":"fixture"}'
    freeze = tmp_path / "freeze.json"
    freeze.write_bytes(content)
    digest = sha256(content).hexdigest()
    approval = {"freeze_sha256": digest, "partitions": {"validation": 1500}}
    grant = tmp_path / "approval.json"
    grant.write_bytes(document_bytes(approval))
    access = population.ReleaseAccess("fixture", "validation", "frozen-application", "2" * 64, digest)
    monkeypatch.setattr(population, "APPROVED_TRAINING_FREEZE", digest)
    monkeypatch.setattr(population, "APPROVED_APPLICATION", approval)
    shards = _scope_shards()
    for accepted in (False, True):
        directory = tmp_path / f"candidate-{accepted}"
        with population.ReleaseWriter(directory, access_scope=access, provenance={}) as writer:
            writer.add_dependency("freeze", freeze, expected_sha256=digest)
            if accepted:
                writer.add_dependency("training-freeze-approval", grant, expected_sha256=sha256(grant.read_bytes()).hexdigest())
            writer.add_keys("validation", "state", shards)
            writer.add_view("features", "F1", "game", "state", "validation", _features(shards), dictionary={})
            if accepted:
                reader = population.open_release(directory, expected_sha256=writer.publish(), access_scope=access)
                assert (reader.directory / "dependencies/freeze").read_bytes() == content
                with pytest.raises(PermissionError):
                    list(reader.read_features("F1", "game", "state", "internal_test"))
            else:
                with pytest.raises(PermissionError, match="owner-approved exact Training freeze"):
                    writer.publish()


def test_marker_alias_proves_nullable_value_equivalence_and_k(tmp_path):
    root = tmp_path / "alias"
    shards = _scope_shards()
    control = [(name, table.rename_columns(["player_id", "session_id", "alias"])) for name, table in _markers(shards)]
    with population.ReleaseWriter(root, access_scope=ACCESS, provenance={}) as writer:
        writer.add_keys("train", "state", shards)
        writer.add_view("markers", "F4", "physical", "state", "train", _markers(shards), dictionary={})
        options = {"source": ("markers", "F4", "physical", "state", "train"), "columns": {"alias": "indicator"},
                   "alias_kind": "occupancy_k2", "dictionary": {}}
        with pytest.raises(ValueError, match="requires structural approval"):
            writer.add_projection("markers", "F4", "alias", "state", "train",
                                  **options, actual_k=3, alias_control=control)
        altered = [(name, table.set_column(2, "alias", pa.array([0, 0][:len(table)], type=pa.int8())))
                   for name, table in control]
        with pytest.raises(ValueError, match="values or evaluability"):
            writer.add_projection("markers", "F4", "alias", "state", "train",
                                  **options, actual_k=2, alias_control=altered)
        writer.add_projection("markers", "F4", "alias", "state", "train",
                              **options, actual_k=2, alias_control=control)
        digest = writer.publish()
    opened = population.open_release(root, expected_sha256=digest, access_scope=ACCESS)
    assert next(opened.read_markers("F4", "alias", "state", "train")).values["alias"].to_pylist() == [0, None]


def test_release_marker_coverage_and_history_roles(tmp_path):
    from gambling_research.features.marker_publication import STATUS
    root = tmp_path / "coverage"
    shards = _scope_shards()
    diagnostics = [{"evaluability": "evaluated_absence", "null_reasons": [], "evidence": [("support", "2")]},
                   {"evaluability": "unresolved", "null_reasons": ["missing"], "evidence": []}]
    with population.ReleaseWriter(root, access_scope=ACCESS, provenance={}) as writer:
        writer.add_keys("train", "state", shards)
        writer.add_view("coverage", "F1", "marker", "state", "train",
                        [(name, table.append_column("marker_coverage", pa.array(diagnostics[:len(table)], type=STATUS)))
                         for name, table in shards], dictionary={})
        writer.add_view("history", "history", "F1-history", "state", "train",
                        [(name, table.append_column("reference", pa.array([0., None][:len(table)])))
                         for name, table in shards], dictionary={})
        digest = writer.publish()
    opened = population.open_release(root, expected_sha256=digest, access_scope=ACCESS)
    assert next(opened.read_coverage("F1", "marker", "state", "train")).values["marker_coverage"].to_pylist() == diagnostics
    assert next(opened.read_history("F1-history", "state", "train")).values["reference"].to_pylist() == [0., None]


def test_surrogate_holdout_cannot_use_a_temporary_profile_freeze(tmp_path):
    content = b'{"lifetime":"temporary_profile","release_eligible":false,"dataset":"fixture"}'
    source = tmp_path / "temporary.json"
    source.write_bytes(content)
    digest = sha256(content).hexdigest()
    access = population.ReleaseAccess("fixture", "validation", "frozen-application", "2" * 64, digest)
    root = tmp_path / "held"
    with population.ReleaseWriter(root, access_scope=access, provenance={}) as writer:
        writer.add_dependency("freeze", source, expected_sha256=digest)
        writer.add_keys("validation", "state", _scope_shards())
        writer.add_view("features", "F1", "game", "state", "validation", _features(_scope_shards()), dictionary={})
        with pytest.raises(PermissionError, match="eligible authenticated Training freeze"):
            writer.publish()
    assert not (root / population.CURRENT).exists()
