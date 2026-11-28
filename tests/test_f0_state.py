"""Hand-calculated session aggregates on synthetic provider-v4 histories."""

import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from math import sqrt
from pathlib import Path

import pandas as pd
import pytest

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.common_data import ACCOUNT_NAMESPACE, ResearchIdentity, prepare_common_account
from gambling_research.features.extraction import prepare_history
from gambling_research.features.f0_state import FUNDINGS, STATE_COVERAGE_FIELDS, STATE_FEATURES, extract_account
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.monetary_export import export_eur_aggregate
from gambling_research.loader import load_file


ROOT = Path(__file__).resolve().parents[1]
VALIDATION = ValidationConfig.load(ROOT / "config/validation_v4.toml")
EDA = EDAConfig.load(ROOT / "config/eda_v4.toml")
FX = FixedFXSnapshot.load(ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml")
IDENTITY = ResearchIdentity(bytes(range(32)))
START = pd.Timestamp("2026-01-01T00:00:00Z")


def event(seconds, kind="ROUND", *, bet="1", payout="0", funding="REAL", game="a", amount="", ns=0):
    is_round = kind == "ROUND"
    return {
        "timestamp": (START + pd.Timedelta(seconds, unit="s") + pd.Timedelta(ns, unit="ns")).isoformat(),
        "event_type": kind,
        "bet_amount": bet if is_round else "",
        "win_amount": payout if is_round or kind == "FreeRound" else "",
        "game_id": game if is_round else "",
        "amount": amount,
        "balance_after": "",
        "funding_source": funding if is_round else "",
    }


def inputs(tmp_path, events, *, currency="EUR", gaming_gap=60):
    path = tmp_path / f"{currency}.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=VALIDATION.required_columns)
        writer.writeheader()
        for order, item in enumerate(events, start=1):
            writer.writerow(item | {"player_id": "synthetic-account", "event_id": f"event-{order}", "event_order": order})
    with pd.option_context("mode.string_storage", "python"):
        view = prepare_history(load_file(path), "synthetic-account", currency, VALIDATION, EDA)
        common = prepare_common_account(view, source_package="p1", namespace=ACCOUNT_NAMESPACE,
                                        currency_status="known", fx=FX, identity=IDENTITY,
                                        gaming_gap_minutes=gaming_gap).tables
    return view, common["sessions"], common["gaming_blocks"], common["context"], FX


def test_hand_calculated_funding_financial_and_pair_weighted_aggregates(tmp_path):
    history = [
        event(0, "DepositWithdraw", amount="10"),
        event(0, "DepositWithdraw", amount="2"),
        event(1),
        event(1, bet="3", payout="3", game="b"),
        event(3, bet="3", payout="4", game="b"),
        event(4, "BalanceCorrection", amount="2"),
        event(5, "DepositWithdraw", amount="2"),
        event(6, "DepositWithdraw", amount="3"),
        event(6, bet="3", payout="3"),
        event(10, bet="5", payout="7"),
        event(10, bet="0", payout="1", funding="BONUS"),
        event(11, bet="2", payout="1", funding="MIXED"),
        event(12, "UpdateBonusBalance", amount="3"),
        event(12, "UpdateBonusBalance", amount="-2"),
        event(13, "WithdrawalReserved", amount="-7"),
        event(13, "WithdrawalCancelled", amount="7"),
        event(13, "DepositWithdraw", amount="0"),
        event(13, "FreeRound", payout="4"),
        event(13, "selfexclusevOn"),
        event(14, "DepositWithdraw", amount="-4"),
        event(1800, "UpdateBonusBalance", amount="9"),
        event(7200, "DepositWithdraw", amount="4"),
        event(7201, "DepositWithdraw", amount="-1"),
    ]
    arguments = inputs(tmp_path, history)
    (row, finance), (coverage, finance_coverage) = extract_account(*arguments)
    common_sessions = arguments[1]
    assert [row["session_id"], finance["session_id"]] == [session["session_id"] for session in common_sessions]
    assert set(row) == {"player_id", "session_id", *STATE_FEATURES}
    assert set(coverage) == {"player_id", "session_id", *STATE_COVERAGE_FIELDS}
    assert len(STATE_FEATURES) == 66 and sum(feature["relative_change"] for feature in STATE_FEATURES.values()) == 51
    assert row["deposit_count"] == 4 and row["deposit_amount_eur"] == Decimal(17)
    assert row["withdrawal_count"] == 1 and row["withdrawal_amount_eur"] == Decimal(4)
    assert coverage["deposit_gap_pair_count"] == 2 and row["mean_deposit_gap_seconds"] == 0.5
    assert (row["bonus_credit_eur"], row["bonus_debit_eur"], row["free_round_payout_eur"]) == (3, 2, 4)
    assert (coverage["withdrawal_reserved_amount_eur"], coverage["withdrawal_cancelled_amount_eur"]) == (7, 7)
    assert coverage["withdrawal_reserved_count"] == coverage["withdrawal_cancelled_count"] == 1
    assert coverage["zero_transaction_count"] == 1
    assert row["session_duration_seconds"] == 14
    expected_real = {
        "rounds": 5, "total_wagered_eur": 15, "total_winnings_eur": 17, "net_gambling_result_eur": 2,
        "mean_stake_eur": 3, "min_stake_eur": 1, "max_stake_eur": 5, "median_stake_eur": 3,
        "observed_games": 2, "losing_rounds": 1, "winning_rounds": 2, "break_even_rounds": 2,
        "mean_round_gap_seconds": 2, "loss_round_ratio": 0.2, "unique_games_ratio": 0.4,
    }
    assert {name: row[f"REAL_{name}"] for name in expected_real} == expected_real
    assert float(row["REAL_std_stake_sample_eur"]) == pytest.approx(sqrt(2))
    assert row["REAL_stake_cv"] == pytest.approx(sqrt(2) / 3)
    assert row["REAL_rounds_per_minute"] == pytest.approx(5 * 60 / 14)
    assert row["REAL_payout_to_stake_ratio"] == pytest.approx(17 / 15)
    assert coverage["REAL_round_gap_pair_count"] == 3
    assert coverage["REAL_positive_stake_round_count"] == 5
    assert coverage["BONUS_round_gap_pair_count"] == coverage["MIXED_round_gap_pair_count"] == 0
    assert row["BONUS_rounds"] == row["BONUS_winning_rounds"] == 1
    assert row["BONUS_total_wagered_eur"] == row["BONUS_mean_stake_eur"] == row["BONUS_median_stake_eur"] == 0
    assert row["BONUS_payout_to_stake_ratio"] is row["BONUS_std_stake_sample_eur"] is row["BONUS_stake_cv"] is None
    assert row["MIXED_rounds"] == row["MIXED_losing_rounds"] == 1
    assert row["MIXED_payout_to_stake_ratio"] == 0.5
    assert finance_coverage["financial_only"]
    assert finance["session_duration_seconds"] == 1
    assert finance["bonus_credit_eur"] == finance["bonus_debit_eur"] == 0
    assert finance["mean_deposit_gap_seconds"] is None
    for funding in FUNDINGS:
        assert all(finance[f"{funding}_{name}"] == 0 for name in (
            "rounds", "observed_games", "losing_rounds", "winning_rounds", "break_even_rounds",
            "total_wagered_eur", "total_winnings_eur", "net_gambling_result_eur", "rounds_per_minute",
        ))
        assert all(finance[f"{funding}_{name}"] is None for name in (
            "mean_stake_eur", "min_stake_eur", "max_stake_eur", "median_stake_eur", "std_stake_sample_eur",
            "mean_round_gap_seconds", "stake_cv", "loss_round_ratio", "payout_to_stake_ratio", "unique_games_ratio",
        ))


def test_missing_bonus_keeps_only_observed_subtotals_in_coverage(tmp_path):
    args = inputs(tmp_path, [
        event(0), event(1, "UpdateBonusBalance", amount="8"), event(2, "UpdateBonusBalance"),
        event(3, "UpdateBonusBalance", amount="-3"), event(4),
    ])
    (row,), (coverage,) = extract_account(*args)
    assert row["bonus_credit_eur"] is row["bonus_debit_eur"] is None
    assert coverage["missing_bonus_amount_count"] == 1
    assert coverage["bonus_credit_observed_eur"] == 8
    assert coverage["bonus_debit_observed_eur"] == 3
    assert row["free_round_payout_eur"] == 0


def test_zero_duration_ties_and_singleton_opportunities(tmp_path):
    args = inputs(tmp_path, [event(0, bet="0", ns=1), event(0, bet="0", ns=1),
                             event(3601, funding="BONUS", bet="2", payout="1")])
    (tied, singleton), (coverage, _) = extract_account(*args)
    assert tied["session_duration_seconds"] == tied["REAL_mean_round_gap_seconds"] == 0
    assert tied["REAL_std_stake_sample_eur"] == 0
    assert tied["REAL_break_even_rounds"] == 2 and tied["REAL_stake_cv"] is None
    assert tied["REAL_payout_to_stake_ratio"] is None
    assert tied["REAL_rounds_per_minute"] is tied["BONUS_rounds_per_minute"] is None
    assert coverage["REAL_round_gap_pair_count"] == 1
    assert singleton["session_duration_seconds"] == 0
    assert singleton["BONUS_mean_stake_eur"] == singleton["BONUS_median_stake_eur"] == 2
    assert singleton["BONUS_mean_round_gap_seconds"] is singleton["BONUS_std_stake_sample_eur"] is None


def test_gaming_gap_boundaries_exclude_pairs_and_preserve_nanoseconds(tmp_path):
    args = inputs(tmp_path, [event(0, ns=1), event(0, ns=2), event(1, ns=2), event(2, ns=3)], gaming_gap=1 / 60)
    (row,), (coverage,) = extract_account(*args)
    assert row["REAL_rounds"] == 4
    assert coverage["REAL_round_gap_pair_count"] == 2
    assert row["REAL_mean_round_gap_seconds"] == 0.5000000005


def test_fx_invariance_and_missing_fx_are_independent_of_ambient_precision(tmp_path):
    history = [event(0, bet="1", payout="0"), event(1, bet="3", payout="5")]
    eur_args, pln_args, unknown_args = (inputs(tmp_path, history, currency=code) for code in ("EUR", "PLN", "JPY"))
    with localcontext() as context:
        context.prec = 4
        (eur,), _ = extract_account(*eur_args)
        (pln,), _ = extract_account(*pln_args)
        (unknown,), (coverage,) = extract_account(*unknown_args)
    assert not coverage["fx_available"]
    for name, spec in STATE_FEATURES.items():
        if spec["type"] == "decimal128_38_2":
            assert unknown[name] is None
            if eur[name] is not None:
                assert Fraction(pln[name]) == Fraction(eur[name]) * Fraction(FX.rates["PLN"])
        else:
            assert eur[name] == pln[name] == unknown[name]
    assert pln["REAL_mean_stake_eur"] != Decimal("0.47")
    assert eur["REAL_median_stake_eur"] == 2


def test_rounded_comparator_cannot_replace_unrounded_outcomes_or_net(tmp_path):
    args = inputs(tmp_path, [event(0, bet="1.004", payout="1.004"), event(1, bet="1.004", payout="1.005")])
    (row,), _ = extract_account(*args)
    assert row["REAL_break_even_rounds"] == row["REAL_winning_rounds"] == 1
    assert row["REAL_losing_rounds"] == 0
    assert row["REAL_total_wagered_eur"] == Decimal("2.008")
    assert row["REAL_total_winnings_eur"] == Decimal("2.009")
    assert row["REAL_net_gambling_result_eur"] == Decimal("0.001")
    rounded_stake = export_eur_aggregate(row["REAL_total_wagered_eur"], "total_stake")
    rounded_payout = export_eur_aggregate(row["REAL_total_winnings_eur"], "total_gross_payout")
    assert rounded_payout - rounded_stake == Decimal("-0.01")
    assert export_eur_aggregate(row["REAL_net_gambling_result_eur"], "net_result") == 0


def test_unrepresentable_ratio_is_counted_and_decimal128_overflow_is_explicit(tmp_path):
    money_overflow = inputs(tmp_path, [event(0, bet="1e36")])
    (row,), _ = extract_account(*money_overflow)
    assert row["REAL_total_wagered_eur"] == Decimal("1e36")
    with pytest.raises(OverflowError, match="decimal128"):
        export_eur_aggregate(row["REAL_total_wagered_eur"], "total_stake")
    invalid_ratio = inputs(tmp_path, [event(0, payout="1e1000")], currency="JPY")
    (row,), (coverage,) = extract_account(*invalid_ratio)
    assert row["REAL_winning_rounds"] == 1
    assert row["REAL_payout_to_stake_ratio"] is None
    assert coverage["invalid_numeric_features"] == ["REAL_payout_to_stake_ratio"]


def test_mismatched_pinned_source_positions_are_rejected(tmp_path):
    view, sessions, blocks, context, fx = inputs(tmp_path, [event(0), event(1)])
    with pytest.raises(ValueError, match="partition admitted rounds"):
        extract_account(view, sessions, [blocks[0] | {"last_round_position": 0}], context, fx)
    with pytest.raises(ValueError, match="session endpoints differ"):
        extract_account(view, [sessions[0] | {"first_source_order": 2}], blocks, context, fx)
