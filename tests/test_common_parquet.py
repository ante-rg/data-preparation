"""Round-trip and failure-injection checks using synthetic histories."""

from copy import deepcopy
from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path

import pandas as pd
import pytest

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.coverage import prepare_player_view
from gambling_research.features import common_parquet
from gambling_research.features.common_data import ResearchIdentity, prepare_common_account
from gambling_research.features.common_fields import ACCOUNT_NAMESPACE, IDENTITY_VERSION, SCHEMA_VERSION
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.monetary_export import export_eur_aggregate
from gambling_research.normalization import normalize


ROOT = Path(__file__).resolve().parents[1]
START = pd.Timestamp("2026-01-01T00:00:00Z")
MINUTE = 60 * 1_000_000_000
IDENTITY = ResearchIdentity(b"synthetic-physical-fixture-privkey")


@pytest.fixture(scope="module")
def fx():
    return FixedFXSnapshot.load(ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml")


def _account(fx, name="synthetic-a", *, package="p1", split=None):
    specification = [
        (1, "ROUND", "", "REAL"),
        (1, "ROUND", "", "BONUS"),
        (10 * MINUTE, "UpdateBonusBalance", "1.25", ""),
        (20 * MINUTE, "BalanceCorrection", "-1.01", ""),
        (30 * MINUTE, "selfexclusevOn", "", ""),
        (61 * MINUTE + 1, "DepositWithdraw", "-2.00", ""),
    ]
    events = []
    for ordinal, (elapsed, kind, amount, funding) in enumerate(specification, 1):
        events.append({
            "timestamp": (START + pd.Timedelta(elapsed, unit="ns")).isoformat(),
            "event_order": str(ordinal),
            "event_type": kind,
            "player_id": name,
            "event_id": f"{name}-event-{ordinal}",
            "game_id": "game" if kind == "ROUND" else "",
            "bet_amount": "2.00" if kind == "ROUND" else "",
            "win_amount": "0.00" if kind == "ROUND" else "",
            "amount": amount,
            "balance_after": "",
            "funding_source": funding,
        })
    view = prepare_player_view(
        "synthetic.csv", name, "EUR", normalize(pd.DataFrame(events)),
        ValidationConfig.load(ROOT / "config/validation_v4.toml"),
        EDAConfig.load(ROOT / "config/eda_v4.toml"),
    )
    tables = prepare_common_account(
        view, source_package=package, namespace=ACCOUNT_NAMESPACE, currency_status="known",
        fx=fx, identity=IDENTITY,
    ).tables
    if split is not None:
        return {**tables, "splits": [{"player_id": tables["players"][0]["player_id"],
                                     "split": split, "split_version": "test-split"}]}
    return tables


def _metadata(fx, *, pilot=False):
    metadata = {
        "dataset_identity": "synthetic",
        "identity_policy_version": IDENTITY_VERSION,
        "topology": {"version": "activity-v1", "activity_gap_minutes": 60, "gaming_gap_minutes": 60},
        "fx_snapshot": {"version": fx.version, "sha256": fx.fingerprint},
        "source_fingerprints": {"synthetic-fixture": sha256(b"source").hexdigest()},
        "code_fingerprints": {"synthetic-fixture": sha256(b"code").hexdigest()},
        "scope": {"kind": "training_only_pilot" if pilot else "synthetic"},
        "coverage": {"source": "synthetic"},
    }
    if pilot:
        metadata["split_manifest"] = {"split_version": "test-split", "sha256": sha256(b"split").hexdigest()}
    return metadata


def test_round_trip_preserves_typed_zero_null_ties_and_ownership(tmp_path, fx, monkeypatch):
    monkeypatch.setattr(common_parquet, "ROW_GROUP_SIZE", 1)
    first = _account(fx, split="train")
    second = _account(fx, "synthetic-b", package="p2", split="train")
    path = tmp_path / "common"
    # Deliberately reverse package order. No cross-account or lexical-sort assumption.
    generation = common_parquet.publish_common(path, iter((second, first)), metadata=_metadata(fx, pilot=True))
    verified = common_parquet.read_common(path)
    assert verified.directory == generation
    assert verified.manifest["schema_version"] == SCHEMA_VERSION
    assert verified.manifest["row_counts"] == {
        "players": 2, "sessions": 4, "gaming_blocks": 4, "session_links": 2,
        "context": 4, "outcomes": 2, "splits": 2,
    }
    assert verified.tables["players"]["source_package"].to_pylist() == ["p2", "p1"]
    sessions = verified.tables["sessions"]
    assert sessions["start_utc"].type == pa.timestamp("ns", "UTC")
    assert sessions["start_utc"].cast(pa.int64()).to_pylist() == [START.value + 1, START.value + 61 * MINUTE + 1] * 2
    assert sessions["last_activity_utc"].equals(sessions["start_utc"])
    assert sessions["duration_ns"].to_pylist() == [0] * 4
    assert sessions["financial_only"].to_pylist() == [False, True] * 2
    assert sessions["verified_available_utc"].to_pylist() == [None] * 4
    assert verified.tables["session_links"]["structurally_eligible"].to_pylist() == [False] * 2
    assert verified.tables["context"]["bonus_classification"].to_pylist() == ["balance_credit", None] * 2
    assert verified.tables["outcomes"]["source_order"].to_pylist() == [5] * 2
    assert verified.tables["splits"]["split"].to_pylist() == ["train"] * 2
    for name, table in verified.tables.items():
        assert table.schema.equals(common_parquet.parquet_schema(name), check_metadata=True)
        with pq.ParquetFile(generation / f"{name}.parquet") as parquet:
            assert parquet.metadata.num_row_groups == len(table)
    assert verified.dictionary["tables"]["common/outcomes"]["primary_key"] == ["activation_id"]
    assert "physical_type" in verified.dictionary["tables"]["common/outcomes"]["fields"][0]


def test_atomic_activation_failure_preserves_previous_generation(tmp_path, fx, monkeypatch):
    path = tmp_path / "common"
    old = common_parquet.publish_common(path, [_account(fx)], metadata=_metadata(fx))

    def fail_at_commit(*_args):
        raise OSError("injected before atomic pointer rename")

    monkeypatch.setattr(common_parquet, "_replace_link", fail_at_commit)
    with pytest.raises(OSError, match="injected"):
        common_parquet.publish_common(path, [_account(fx, "replacement")], metadata=_metadata(fx))
    assert common_parquet.read_common(path).directory == old
    assert list((path / ".generations").iterdir()) == [old]


def test_stage_error_leaves_no_initial_generation(tmp_path, fx):
    def histories():
        yield _account(fx)
        raise RuntimeError("interrupted input")

    path = tmp_path / "common"
    with pytest.raises(RuntimeError, match="interrupted"):
        common_parquet.publish_common(path, histories(), metadata=_metadata(fx))
    with pytest.raises(ValueError, match="No activated common generation"):
        common_parquet.read_common(path)
    assert not list(path.iterdir())


@pytest.mark.parametrize("filename", ["context.parquet", "schema_dictionary.json", "provenance.json"])
def test_artifact_corruption_is_rejected(tmp_path, fx, filename):
    path = tmp_path / "common"
    generation = common_parquet.publish_common(path, [_account(fx)], metadata=_metadata(fx))
    with (generation / filename).open("ab") as handle:
        handle.write(b"changed bytes")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        common_parquet.read_common(path)


def test_missing_artifact_is_rejected(tmp_path, fx):
    path = tmp_path / "common"
    generation = common_parquet.publish_common(path, [_account(fx)], metadata=_metadata(fx))
    (generation / "outcomes.parquet").unlink()
    with pytest.raises(ValueError, match="Missing.*outcomes.parquet"):
        common_parquet.read_common(path)


def test_pointer_switch_mid_read_keeps_one_generation(tmp_path, fx, monkeypatch):
    path = tmp_path / "common"
    old = common_parquet.publish_common(path, [_account(fx)], metadata=_metadata(fx))
    read_bytes = common_parquet._verified_bytes
    replacement = None

    def switch_during_read(artifact, digest):
        nonlocal replacement
        if artifact.name == "players.parquet" and replacement is None:
            replacement = common_parquet.publish_common(
                path, [_account(fx, "replacement", package="p2")], metadata=_metadata(fx),
            )
        return read_bytes(artifact, digest)

    monkeypatch.setattr(common_parquet, "_verified_bytes", switch_during_read)
    original = common_parquet.read_common(path)
    assert original.directory == old
    assert original.tables["players"]["source_package"].to_pylist() == ["p1"]
    assert common_parquet.read_common(path).directory == replacement
    assert (old / "outcomes.parquet").is_file()


def test_verified_arrow_decodes_the_hashed_bytes(tmp_path, fx, monkeypatch):
    path = tmp_path / "common"
    generation = common_parquet.publish_common(path, [_account(fx)], metadata=_metadata(fx))
    read_bytes = common_parquet._verified_bytes

    def change_on_disk_after_hash(artifact, digest):
        payload = read_bytes(artifact, digest)
        if artifact.name == "players.parquet":
            artifact.write_bytes(b"replacement")
        return payload

    monkeypatch.setattr(common_parquet, "_verified_bytes", change_on_disk_after_hash)
    assert common_parquet.read_common(path).tables["players"]["source_package"].to_pylist() == ["p1"]
    assert (generation / "players.parquet").read_bytes() == b"replacement"
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        common_parquet.read_common(path)


def test_duplicate_keys_and_foreign_ownership_fail_before_activation(tmp_path, fx):
    first = _account(fx)
    with pytest.raises(ValueError, match="Duplicate primary key in common/players"):
        common_parquet.publish_common(tmp_path / "duplicate", [first, first], metadata=_metadata(fx))
    invalid = deepcopy(first)
    invalid["gaming_blocks"][0]["session_id"] = "a" * 64
    with pytest.raises(ValueError):
        common_parquet.publish_common(tmp_path / "foreign", [invalid], metadata=_metadata(fx))


def test_manifest_cannot_describe_a_different_gaming_gap(tmp_path, fx):
    metadata = _metadata(fx)
    metadata["topology"]["gaming_gap_minutes"] = 30
    with pytest.raises(ValueError, match="gaming block differs from the declared topology"):
        common_parquet.publish_common(tmp_path / "different-gap", [_account(fx)], metadata=metadata)


def test_training_scope_rejects_nontraining_membership(tmp_path, fx):
    with pytest.raises(ValueError, match="non-Training"):
        common_parquet.publish_common(
            tmp_path / "pilot", [_account(fx, split="validation")], metadata=_metadata(fx, pilot=True),
        )


def test_standalone_split_uses_same_explicit_schema_and_digest(tmp_path):
    path = tmp_path / "splits.parquet"
    rows = [{"player_id": "a" * 64, "split": "train", "split_version": "test-split"},
            {"player_id": "b" * 64, "split": "internal_test", "split_version": "test-split"}]
    common_parquet.write_split_parquet(path, iter(rows))
    verified = common_parquet.read_split_parquet(path, expected_sha256=sha256(path.read_bytes()).hexdigest())
    assert verified.schema.equals(common_parquet.parquet_schema("splits"), check_metadata=True)
    assert verified.to_pylist() == rows
    with pytest.raises(FileExistsError):
        common_parquet.write_split_parquet(path, rows)
    with pytest.raises(ValueError, match="duplicate"):
        common_parquet.write_split_parquet(tmp_path / "invalid.parquet", rows + rows)


@pytest.mark.parametrize(("quantity", "unrounded", "expected"), [
    ("total_stake", "0.0001", "0.01"),
    ("total_gross_payout", "1.2399", "1.23"),
    ("total_deposits", "0.005", "0.01"),
    ("total_withdrawals", "0.005", "0.01"),
    ("net_result", "-0.015", "-0.02"),
    ("ggr", "0.015", "0.02"),
    ("ordinary", "-0.004", "-0.00"),
    ("ordinary", "1.005", "1.01"),
])
def test_monetary_policy_is_independent_of_decimal_caller_context(quantity, unrounded, expected):
    with localcontext() as context:
        context.prec = 2
        rounded = export_eur_aggregate(Decimal(unrounded), quantity)
    assert rounded.as_tuple() == Decimal(expected).as_tuple()


def test_unrounded_classification_and_net_can_differ_from_rounded_exports():
    stake, payout = Decimal("0.01001"), Decimal("0.1002")
    assert payout >= 10 * stake
    exported_stake = export_eur_aggregate(stake, "total_stake")
    exported_payout = export_eur_aggregate(payout, "total_gross_payout")
    assert exported_payout < 10 * exported_stake
    assert exported_payout - exported_stake == Decimal("0.08")
    assert export_eur_aggregate(payout - stake, "net_result") == Decimal("0.09")
    assert export_eur_aggregate(stake - payout, "ggr") == Decimal("-0.09")


def test_synthetic_monetary_parquet_preserves_precision_and_null(tmp_path, fx):
    native = Decimal("1000")
    converted = fx.convert(native, "IDR")
    assert converted.native_amount == native
    assert converted.eur_amount == Decimal("0.04992622722016190134386090840212147000")
    values = [export_eur_aggregate(converted.eur_amount, "total_deposits"),
              export_eur_aggregate(Decimal("-10.045"), "net_result"),
              export_eur_aggregate(Decimal(0), "total_stake"),
              export_eur_aggregate(None, "ordinary"),
              export_eur_aggregate(Decimal("9" * 36 + ".999"), "total_gross_payout")]
    path = tmp_path / "synthetic-eur.parquet"
    schema = pa.schema([pa.field("eur", common_parquet.EUR_DECIMAL_TYPE, nullable=True)])
    pq.write_table(pa.Table.from_arrays([pa.array(values, type=common_parquet.EUR_DECIMAL_TYPE)], schema=schema), path)
    result = pq.read_table(path)
    assert result.schema.equals(schema)
    assert result["eur"].to_pylist() == [Decimal("0.05"), Decimal("-10.05"),
                                        Decimal("0.00"), None, Decimal("9" * 36 + ".99")]
    assert all(value.as_tuple().exponent == -2 for value in result["eur"].to_pylist() if value is not None)


@pytest.mark.parametrize(("value", "quantity", "error"), [
    (Decimal("9" * 36 + ".995"), "ordinary", OverflowError),
    (Decimal("1e500000"), "ordinary", OverflowError),
    (Decimal("Infinity"), "net_result", ValueError),
    (Decimal("NaN"), "ggr", ValueError),
    (Decimal("-0.001"), "total_gross_payout", ValueError),
    (Decimal("-10"), "total_withdrawals", ValueError),
    (Decimal("-10"), "ratio", ValueError),
    (1.01, "ordinary", TypeError),
])
def test_monetary_export_rejects_invalid_amounts_and_overflow(value, quantity, error):
    with pytest.raises(error):
        export_eur_aggregate(value, quantity)
