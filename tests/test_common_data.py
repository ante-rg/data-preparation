"""Independent expected counts and references for synthetic admitted histories."""

from copy import deepcopy
import csv
import hmac
from pathlib import Path

import pandas as pd
import pytest

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.coverage import ContinuityBreak
from gambling_research.features.common_data import (
    ACCOUNT_NAMESPACE, ResearchIdentity, prepare_common_account, validate_common_account,
)
from gambling_research.features.common_fields import FIELDS
from gambling_research.features.extraction import prepare_history
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.loader import load_file


ROOT = Path(__file__).resolve().parents[1]
VALIDATION = ValidationConfig.load(ROOT / "config/validation_v4.toml")
EDA = EDAConfig.load(ROOT / "config/eda_v4.toml")
FX = FixedFXSnapshot.load(ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml")
SECRET = bytes(range(32))
IDENTITY = ResearchIdentity(SECRET)
BASE = pd.Timestamp("2026-01-01T00:00:00Z")
MINUTE = 60_000_000_000


def event(event_id, elapsed_ns, kind="ROUND", *, funding="REAL", amount="", order=None):
    return event_id, elapsed_ns, kind, funding, amount, order


def prepare(tmp_path, events, *, provider_id="account-a", source_package="p1", currency="EUR", gap=60):
    path = tmp_path / f"{source_package}-{provider_id}SE.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=VALIDATION.required_columns)
        writer.writeheader()
        for ordinal, (event_id, elapsed_ns, kind, funding, amount, order) in enumerate(events, start=1):
            round_event = kind == "ROUND"
            writer.writerow(dict(
                player_id=provider_id, event_id=event_id, event_order=ordinal if order is None else order,
                timestamp=(BASE + pd.Timedelta(elapsed_ns, unit="ns")).isoformat(), event_type=kind,
                game_id="synthetic-game" if round_event else "", bet_amount="1.003" if round_event else "",
                win_amount="1.002" if round_event else "2" if kind == "FreeRound" else "",
                amount=amount, balance_after="", funding_source=funding if round_event else "",
            ))
    admitted = prepare_history(load_file(path), provider_id, currency, VALIDATION, EDA)
    return prepare_common_account(
        admitted, source_package=source_package, currency_status="unknown" if currency == "UNKNOWN" else "known",
        fx=FX, identity=IDENTITY, namespace=ACCOUNT_NAMESPACE, gaming_gap_minutes=gap,
    )


def test_common_account_reconciles_activity_context_and_outcomes(tmp_path):
    account = prepare(tmp_path, [
        event("edge", 0, "UpdateBonusBalance", amount="2"),
        event("first", 1),
        event("technical", 1, "BalanceCorrection", amount="3"),
        event("second", 1),
        event("different-funding", 2, funding="BONUS"),
        event("credit", 70 * MINUTE, "UpdateBonusBalance", amount="5"),
        event("residual", 71 * MINUTE, "GameAction:fbwin"),
        event("activation-first", 72 * MINUTE, "selfexclusevOn"),
        event("withdrawal", 90 * MINUTE, "DepositWithdraw", amount="-10"),
        event("negative-bonus", 91 * MINUTE, "UpdateBonusBalance", amount="-1"),
        event("deposit", 92 * MINUTE, "DepositWithdraw", amount="8"),
        event("activation-second", 92 * MINUTE, "selfexclusevOn", order=13),
        event("third", 92 * MINUTE, order=14),
        event("edge-free-round", 96 * MINUTE, "FreeRound", order=15),
    ], currency="PLN")
    tables = account.tables
    player, = tables["players"]
    first, second, third = tables["sessions"]
    blocks = tables["gaming_blocks"]
    left, right = tables["session_links"]

    assert player["source_event_count"] == 14
    assert player["eligible_round_count"] == 4
    assert player["currency"] == "PLN" and player["conversion_available"]
    assert player["verified_coverage"] is None
    assert (player["first_recorded_utc"], player["last_recorded_utc"]) == (
        BASE, BASE + pd.Timedelta(minutes=96),
    )
    assert [(row["first_event_position"], row["last_event_position"], row["qualifying_event_count"],
             row["eligible_round_count"], row["financial_only"], row["duration_ns"])
            for row in (first, second, third)] == [
        (1, 4, 3, 3, False, 1), (8, 10, 2, 0, True, 2 * MINUTE), (12, 12, 1, 1, False, 0),
    ]
    assert (first["start_utc"].value, first["last_activity_utc"].value) == (BASE.value + 1, BASE.value + 2)
    assert (second["deposit_count"], second["withdrawal_count"], second["gaming_block_count"]) == (1, 1, 0)
    assert [(row["first_round_position"], row["last_round_position"], row["funding_source"],
             row["left_boundary"], row["right_boundary"]) for row in blocks] == [
        (1, 1, "REAL", "activity_session_edge", "continuity_break"),
        (3, 3, "REAL", "continuity_break", "funding_switch"),
        (4, 4, "BONUS", "funding_switch", "activity_session_edge"),
        (12, 12, "REAL", "activity_session_edge", "activity_session_edge"),
    ]
    assert [(link["from_session_id"], link["to_session_id"], link["gap_ns"],
             link["structurally_eligible"], link["ineligibility_reason"])
            for link in (left, right)] == [
        (first["session_id"], second["session_id"], 90 * MINUTE - 2, False, "conservative_continuity_break"),
        (second["session_id"], third["session_id"], 0, False, "source_order_gap"),
    ]
    assert left["continuity_break_flags"] == ContinuityBreak.RESIDUAL_GAME_ACTION
    assert right["continuity_break_flags"] == ContinuityBreak.ORDER_GAP
    assert (first["right_witness_position"], second["left_witness_position"], second["right_witness_position"]) == (8, 4, None)
    assert (second["right_boundary"], third["left_boundary"]) == ("source_order_gap", "source_order_gap")
    assert [(row["source_position"], row["assignment"], row["event_type"], row["bonus_classification"])
            for row in tables["context"]] == [
        (0, "before_first", "UpdateBonusBalance", "balance_credit"),
        (2, "in_session", "BalanceCorrection", None),
        (5, "intersession", "UpdateBonusBalance", "balance_credit"),
        (6, "intersession", "GameAction:fbwin", "free_bet_action"),
        (9, "in_session", "UpdateBonusBalance", "balance_debit"),
        (13, "after_last", "FreeRound", "free_round_payout_record"),
    ]
    assert [(row["activation_ordinal"], row["source_position"], row["source_order"], row["verified_available_utc"])
            for row in tables["outcomes"]] == [(1, 7, 8, None), (2, 11, 13, None)]
    assert all(row["verified_expiry_utc"] is None and row["verified_release_utc"] is None
               for row in tables["outcomes"])
    assert "account-a" not in repr(tables)
    assert "activation-first" not in repr(tables)


def test_keys_use_source_identity_and_remain_stable_when_ordinals_shift(tmp_path):
    long_gap = 3 * 24 * 60 * MINUTE
    initial = [event("first", long_gap), event("second", 2 * long_gap)]
    left = prepare(tmp_path, initial).tables
    right = prepare(tmp_path, [event("new-before", 0)] + initial, source_package="p2").tables
    expected = hmac.digest(
        SECRET, b'["hmac-sha256-v1","account","ante-provider-v4-account","account-a"]', "sha256",
    ).hex()
    assert left["players"][0]["player_id"] == right["players"][0]["player_id"] == expected
    assert [row["session_id"] for row in left["sessions"]] == [
        row["session_id"] for row in right["sessions"][1:]
    ]
    assert [row["session_ordinal"] for row in right["sessions"]] == [1, 2, 3]
    assert left["session_links"][0]["transition_id"] == right["session_links"][1]["transition_id"]
    assert left["session_links"][0]["gap_ns"] == long_gap
    assert left["session_links"][0]["structurally_eligible"]
    assert left["session_links"][0]["ineligibility_reason"] is None
    assert left["gaming_blocks"][0]["block_id"] == right["gaming_blocks"][1]["block_id"]
    assert left["outcomes"] == right["outcomes"] == []


def test_identity_keys_are_domain_separated_and_account_order_independent(tmp_path):
    def run(order):
        return {
            provider: prepare(tmp_path, [event("same-source-identity", 0)], provider_id=provider).tables
            for provider in order
        }

    one = run(("account-a", "account-b"))
    assert one == run(("account-b", "account-a"))
    assert one["account-a"]["players"][0]["player_id"] != one["account-b"]["players"][0]["player_id"]
    assert one["account-a"]["sessions"][0]["session_id"] != one["account-b"]["sessions"][0]["session_id"]
    assert IDENTITY.player_id("a", "b:c") != IDENTITY.player_id("a:b", "c")
    assert IDENTITY.player_id("different-namespace", "account-a") != IDENTITY.player_id(ACCOUNT_NAMESPACE, "account-a")
    assert IDENTITY.context_id("same", "event") != IDENTITY.activation_id("same", "event")
    assert IDENTITY.key_fingerprint == ResearchIdentity(SECRET).key_fingerprint
    assert IDENTITY.key_fingerprint != ResearchIdentity(bytes(reversed(SECRET))).key_fingerprint
    assert "secret" not in repr(IDENTITY)
    with pytest.raises(ValueError, match="32"):
        ResearchIdentity(b"too-short")


def test_source_with_no_sessions_preserves_context_and_repeated_activations(tmp_path):
    account = prepare(tmp_path, [
        event("bonus-unknown", 0, "UpdateBonusBalance"),
        event("activation-1", 0, "selfexclusevOn"),
        event("borrowed-status", 0, "FreeRoundChanged"),
        event("bonus-zero", 0, "UpdateBonusBalance", amount="0"),
        event("zero-transaction", 0, "DepositWithdraw", amount="0"),
        event("activation-2", 0, "selfexclusevOn"),
    ], currency="UNKNOWN")
    assert account.tables["sessions"] == account.tables["gaming_blocks"] == account.tables["session_links"] == []
    assert [row["assignment"] for row in account.tables["context"]] == ["no_sessions"] * 4
    assert [row["bonus_classification"] for row in account.tables["context"]] == [
        "balance_update_unknown", "free_round_status_record", "balance_update_zero", None,
    ]
    assert [row["source_position"] for row in account.tables["outcomes"]] == [1, 5]
    assert account.tables["players"][0]["currency"] is None
    assert not account.tables["players"][0]["conversion_available"]


@pytest.mark.parametrize(("table", "index", "field", "value", "pattern"), [
    ("gaming_blocks", 0, "session_id", "a" * 64, "unknown session"),
    ("gaming_blocks", 0, "player_id", "a" * 64, "ownership"),
    ("gaming_blocks", 0, "last_round_position", 3, "outside its owning session"),
    ("gaming_blocks", 0, "first_round_source_order", 17, "Contradictory source order"),
    ("sessions", 1, "session_id", None, "Duplicate sessions key"),
    ("session_links", 0, "to_session_id", "a" * 64, "adjacent ordered endpoints"),
    ("session_links", 0, "structurally_eligible", False, "continuity is contradictory"),
    ("session_links", 0, "gap_ns", 3600, "gap or adjacent boundaries"),
    ("context", 0, "assignment", "in_session", "outside its owning activity session"),
    ("context", 0, "event_type", "selfexclusevOn", "context event semantics"),
    ("outcomes", 0, "source_position", 1, "Repeated or out-of-order source position"),
    ("sessions", 0, "verified_available_utc", BASE, "Invalid sessions.verified_available_utc value"),
    ("sessions", 0, "start_utc", 1.0, "Invalid sessions.start_utc type"),
    ("sessions", 0, "duration_ns", 2 ** 63, "Invalid sessions.duration_ns type"),
])
def test_integrity_rejects_contradictory_rows(tmp_path, table, index, field, value, pattern):
    tables = prepare(tmp_path, [
        event("session-one", 0),
        event("context", 1, "UpdateBonusBalance", amount="1"),
        event("outcome", 2, "selfexclusevOn"),
        event("session-two", 61 * MINUTE),
    ]).tables
    invalid = deepcopy(tables)
    invalid[table][index][field] = invalid[table][0][field] if value is None else value
    with pytest.raises(ValueError, match=pattern):
        validate_common_account(invalid)


def test_complete_account_can_be_checked_with_integer_timestamps_and_locked_split(tmp_path):
    tables = prepare(tmp_path, [event("single", 1)]).tables
    for table, rows in tables.items():
        for row in rows:
            for name, schema in FIELDS[table].items():
                if schema["type"] == "timestamp_ns_utc" and row[name] is not None:
                    row[name] = pd.Timestamp(row[name]).value
    tables["splits"] = [{
        "player_id": tables["players"][0]["player_id"], "split": "train", "split_version": "synthetic-v1",
    }]
    validate_common_account(tables)
    tables["splits"][0]["split"] = "external_test"
    with pytest.raises(ValueError, match="Invalid splits.split value"):
        validate_common_account(tables)
