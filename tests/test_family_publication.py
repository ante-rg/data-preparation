"""Synthetic checks of typed family payloads and immutable publication."""

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json

import pandas as pd
import pytest

pa = pytest.importorskip("pyarrow")

from gambling_research.eda.coverage import prepare_player_view
from gambling_research.features import common_parquet, family_publication as family
from gambling_research.features.common_data import ResearchIdentity, prepare_common_account
from gambling_research.features.common_fields import ACCOUNT_NAMESPACE
from gambling_research.normalization import normalize
from test_activity_topology import EDA, VALIDATION
from test_common_parquet import _metadata, fx


def _money(rounding):
    return {"type": "decimal128_38_2", "definition": "Synthetic amount", "unit": "EUR", "nullable": True,
            "rounding": rounding, "null_rule": "Unavailable", "zero_rule": "Observed zero"}


SPECS = {
    "states": ("session_id", {"total_wagered_eur": _money("total_stake")}),
    "transitions": ("transition_id", {"change": _money("ordinary")}),
    "state_coverage": ("session_id", {"pairs": {"type": "int64", "nullable": False,
                                                "definition": "Pair count", "unit": "pairs"}}),
    "transition_coverage": ("transition_id", {"undefined": {"type": "list_string", "nullable": False,
                                                              "definition": "Unavailable fields", "unit": "features"}}),
}
META = {"family": "synthetic", "family_version": "example-v1", "configuration": {"example": True},
        "source_fingerprints": {"fixture": sha256(b"fixture").hexdigest()},
        "fitted_artifact_dependencies": {"fixture_model": sha256(b"parameters").hexdigest()}}


def _account(fx, package):
    player = f"synthetic-{package}"
    rows = []
    events = [(0, "ROUND"), (61, "ROUND"), (90, "BalanceCorrection"), (122, "ROUND")]
    for index, (minute, kind) in enumerate(events, 1):
        gaming = kind == "ROUND"
        rows.append({
            "timestamp": (pd.Timestamp("2026-01-02", tz="UTC") + pd.Timedelta(minutes=minute)).isoformat(),
            "event_order": str(index), "event_type": kind, "player_id": player,
            "event_id": f"{player}-{index}", "game_id": "game" if gaming else "",
            "bet_amount": "1.00" if gaming else "", "win_amount": "0.00" if gaming else "",
            "amount": "" if gaming else "0.01", "balance_after": "", "funding_source": "REAL" if gaming else "",
        })
    identity = ResearchIdentity(b"s" * 32)
    view = prepare_player_view("synthetic.csv", player, "EUR", normalize(pd.DataFrame(rows)), VALIDATION, EDA)
    tables = prepare_common_account(view, source_package=package, namespace=ACCOUNT_NAMESPACE, currency_status="known",
                                    fx=fx, identity=identity).tables
    return {**tables, "splits": [{"player_id": tables["players"][0]["player_id"],
                                 "split": "train", "split_version": "test-split"}]}


@pytest.fixture
def common(tmp_path, fx):
    directory = tmp_path / "common"
    common_parquet.publish_common(directory, [_account(fx, "p2"), _account(fx, "p1")],
                                  metadata=_metadata(fx, pilot=True))
    return common_parquet.read_common(directory)


def _tables(common, *, wager="0.006"):
    sessions = common.tables["sessions"].select(["player_id", "session_id"]).to_pylist()
    links = common.tables["session_links"]
    eligible = links.filter(links["structurally_eligible"]).select(["player_id", "transition_id"]).to_pylist()
    rows = {
        "states": [dict(row, total_wagered_eur=value) for row, value in
                   zip(sessions, (Decimal(wager), Decimal(0), None) * 2, strict=True)],
        "transitions": [dict(row, change=value) for row, value in
                        zip(eligible, (Decimal("-0.005"), None), strict=True)],
        "state_coverage": [dict(row, pairs=0) for row in sessions],
        "transition_coverage": [dict(row, undefined=features) for row, features in
                                zip(eligible, ([], ["change"]), strict=True)],
    }
    return {name: family.encode_table(*SPECS[name], table) for name, table in rows.items()}


def _publish(directory, common, *, wager="0.006"):
    return family.publish_family(directory, common, SPECS, _tables(common, wager=wager), metadata=META,
                                 documents={"analysis.json": {"wager": wager}})


def test_family_round_trip_and_pins(tmp_path, common):
    directory = tmp_path / "family"
    published = _publish(directory, common)
    verified = family.read_family(directory, common, SPECS)
    assert verified.directory == published
    assert verified.tables["states"]["total_wagered_eur"].type == pa.decimal128(38, 2)
    assert verified.tables["states"]["total_wagered_eur"].to_pylist() == [Decimal("0.01"), Decimal(0), None] * 2
    assert verified.tables["transitions"]["change"].to_pylist() == [Decimal("-0.01"), None]
    assert verified.tables["transition_coverage"]["undefined"].to_pylist() == [[], ["change"]]
    assert verified.manifest["locked_split_sha256"] == common.manifest["split_manifest"]["sha256"]
    assert verified.manifest["common_generation"]["id"] == common.manifest["generation_id"]
    assert verified.manifest["fitted_artifact_dependencies"] == META["fitted_artifact_dependencies"]
    assert verified.manifest["row_counts"] == {"states": 6, "transitions": 2, "state_coverage": 6,
                                               "transition_coverage": 2}
    assert verified.documents == {"analysis.json": {"wager": "0.006"}}
    assert verified.dictionary["tables"]["state_coverage"]["fields"][2]["role"] == "diagnostic"
    assert verified.dictionary["tables"]["states"]["fields"][2]["role"] == "predictor"


@pytest.mark.parametrize("invalid", ["missing_state", "duplicate_state", "unavailable_link", "reordered_coverage"])
def test_incorrect_common_keys_fail_before_activation(tmp_path, common, invalid):
    tables = _tables(common)
    if invalid == "missing_state":
        tables["states"] = tables["states"].slice(0, 5)
    elif invalid == "duplicate_state":
        tables["states"] = tables["states"].take([0, 0, 2, 3, 4, 5])
    elif invalid == "unavailable_link":
        table = tables["transitions"]
        links = common.tables["session_links"]["transition_id"].to_pylist()
        tables["transitions"] = table.set_column(1, table.schema.field(1), pa.array([links[1], links[2]]))
    else:
        tables["state_coverage"] = tables["state_coverage"].take([1, 0, 2, 3, 4, 5])
    directory = tmp_path / "family"
    with pytest.raises(ValueError, match="Incorrect common observation keys"):
        family.publish_family(directory, common, SPECS, tables, metadata=META, documents={})
    assert not directory.exists()


def test_pilot_rejects_nontraining_membership(tmp_path, common):
    assignments = common.tables["splits"]
    common.tables["splits"] = assignments.set_column(1, assignments.schema.field(1), pa.array(["train", "validation"]))
    with pytest.raises(ValueError, match="Cached common splits projection differs"):
        _publish(tmp_path / "family", common)


def _with_substituted_session_key(common):
    sessions = common.tables["sessions"]
    key = "a" * 64
    session_ids = sessions["session_id"].to_pylist()
    assert key not in session_ids
    session_ids[0] = key
    field = sessions.schema.field("session_id")
    substituted = sessions.set_column(sessions.schema.get_field_index(field.name), field, pa.array(session_ids))
    return replace(common, tables={**common.tables, "sessions": substituted})


def test_writer_rejects_family_keys_which_match_substituted_common_cache(tmp_path, common):
    directory = tmp_path / "family"
    previous = _publish(directory, common)
    substituted = _with_substituted_session_key(common)
    with pytest.raises(ValueError, match="Cached common sessions projection differs"):
        _publish(directory, substituted)
    assert family.read_family(directory, common, SPECS).directory == previous


def test_reader_rejects_old_generation_bound_to_substituted_common_cache(tmp_path, common):
    directory = tmp_path / "family"
    generation = _publish(directory, common)
    substituted = _with_substituted_session_key(common)
    tables = _tables(substituted)
    manifest = json.loads((generation / "provenance.json").read_text(encoding="utf-8"))
    # Reproduce the otherwise consistent artifacts the earlier writer would activate.
    for name in ("states", "state_coverage"):
        artifact = generation / f"{name}.parquet"
        family.pq.write_table(tables[name], artifact, version="2.6")
        manifest["artifacts_sha256"][artifact.name] = sha256(artifact.read_bytes()).hexdigest()
    payload = json.dumps(manifest).encode()
    (generation / "provenance.json").write_bytes(payload)
    (generation / "provenance.sha256").write_text(sha256(payload).hexdigest() + "\n", encoding="ascii")

    with pytest.raises(ValueError, match="Cached common sessions projection differs"):
        family.read_family(directory, substituted, SPECS)
    with pytest.raises(ValueError, match="Incorrect common observation keys"):
        family.read_family(directory, common, SPECS)


def test_reader_rejects_a_different_common_generation(tmp_path, common, fx):
    _publish(tmp_path / "family", common)
    common_parquet.publish_common(tmp_path / "other", [_account(fx, "p2"), _account(fx, "p1")],
                                  metadata=_metadata(fx, pilot=True))
    with pytest.raises(ValueError, match="pinned common generation"):
        family.read_family(tmp_path / "family", common_parquet.read_common(tmp_path / "other"), SPECS)


@pytest.mark.parametrize("artifact", ["states.parquet", "feature_dictionary.json", "analysis.json", "provenance.json"])
def test_corruption_rejects_every_artifact_kind(tmp_path, common, artifact):
    directory = tmp_path / "family"
    published = _publish(directory, common)
    with (published / artifact).open("ab") as file:
        file.write(b"corrupt bytes")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        family.read_family(directory, common, SPECS)


@pytest.mark.parametrize("method", ["_replace_link", "write_table"])
def test_interruption_keeps_previous_generation(tmp_path, common, monkeypatch, method):
    directory = tmp_path / "family"
    original = _publish(directory, common)

    def fail(*args, **kwargs):
        raise OSError("injected publication interruption")

    monkeypatch.setattr(family.pq if method == "write_table" else family, method, fail)
    with pytest.raises(OSError, match="injected"):
        _publish(directory, common, wager="0.12")
    assert family.read_family(directory, common, SPECS).directory == original
    assert list((directory / ".generations").iterdir()) == [original]


def test_pointer_switch_during_read_pins_all_artifacts(tmp_path, common, monkeypatch):
    directory = tmp_path / "family"
    original = _publish(directory, common)
    verified_bytes = family._verified_bytes
    replacement_needed = True

    def switch_when_reading(path, digest):
        nonlocal replacement_needed
        if path.name == "states.parquet" and replacement_needed:
            replacement_needed = False
            _publish(directory, common, wager="0.12")
        return verified_bytes(path, digest)

    monkeypatch.setattr(family, "_verified_bytes", switch_when_reading)
    verified = family.read_family(directory, common, SPECS)
    assert verified.directory == original
    assert verified.documents["analysis.json"]["wager"] == "0.006"
    assert verified.tables["states"]["total_wagered_eur"][0].as_py() == Decimal("0.01")
    latest = family.read_family(directory, common, SPECS)
    assert latest.documents["analysis.json"]["wager"] == "0.12"
    assert latest.tables["states"]["total_wagered_eur"][0].as_py() == Decimal("0.12")


def test_decoder_consumes_the_verified_bytes(tmp_path, common, monkeypatch):
    directory = tmp_path / "family"
    original = _publish(directory, common)
    verified_bytes = family._verified_bytes

    def change_after_verification(path, digest):
        content = verified_bytes(path, digest)
        if path.name == "states.parquet":
            path.write_bytes(b"invalid parquet")
        return content

    monkeypatch.setattr(family, "_verified_bytes", change_after_verification)
    assert family.read_family(directory, common, SPECS).tables["states"].num_rows == 6
    assert (original / "states.parquet").read_bytes() == b"invalid parquet"
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        family.read_family(directory, common, SPECS)


def test_export_overflow_and_undefined_values_are_distinct(common):
    tables = _tables(common)
    assert tables["states"]["total_wagered_eur"].null_count == 2
    with pytest.raises(OverflowError, match="total_wagered_eur"):
        _tables(common, wager="1e36")
