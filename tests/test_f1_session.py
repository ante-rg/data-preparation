"""Hand-calculated F1 cases on authenticated common observation shapes."""

from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("pyarrow")

from audit.f1_session_pilot import TABLE_SPECS, calculate_account
from gambling_research.behavioral.config import BehavioralConfig
from gambling_research.eda.coverage import prepare_player_view
from gambling_research.features.common_data import ACCOUNT_NAMESPACE, ResearchIdentity, prepare_common_account
from gambling_research.features.family_publication import encode_table
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.normalization import normalize
from test_activity_topology import EDA, VALIDATION


ROOT = Path(__file__).resolve().parents[1]
SECOND = 10**9
GAP = 3600 * SECOND
START = pd.Timestamp("2026-01-01T00:00:00Z")
FX = FixedFXSnapshot.load(ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml")
CONFIG = BehavioralConfig.load(ROOT / "config/behavioral.toml")


def round_(seconds, stake="2", payout="0", funding="REAL"):
    return seconds, "ROUND", "", stake, payout, funding


def event(seconds, kind, amount=""):
    return seconds, kind, amount, "", "", ""


def fixture(rows, currency="EUR"):
    inputs = []
    for i, (seconds, kind, amount, stake, payout, funding) in enumerate(rows, 1):
        time = START + pd.Timedelta(seconds * SECOND, unit="ns")
        inputs.append({"player_id": "synthetic", "event_id": f"synthetic-{i}", "event_order": str(i),
                       "timestamp": time.isoformat(), "event_type": kind, "amount": amount,
                       "bet_amount": stake, "win_amount": payout, "funding_source": funding,
                       "game_id": "g" if funding else "", "balance_after": ""})
    view = prepare_player_view("synthetic.csv", "synthetic", currency, normalize(pd.DataFrame(inputs)), VALIDATION, EDA)
    tables = prepare_common_account(view, source_package="p1", namespace=ACCOUNT_NAMESPACE,
                                    currency_status="known", fx=FX, identity=ResearchIdentity(b"f" * 32)).tables
    return view, tables


def calculate(rows, currency="EUR"):
    view, tables = fixture(rows, currency)
    samples = []
    computed = calculate_account(view, tables, fx=FX, config=CONFIG, gaming_gap_ns=GAP,
                                 observe_within=lambda *x: samples.append(("within", *x)),
                                 observe_cross=lambda *x: samples.append(("cross", *x)))
    for name, records in computed.items():
        encode_table(*TABLE_SPECS[name], records)
    return computed, samples


def test_within_financial_events_resolve_prefixes_once_in_source_order():
    data, samples = calculate([
        round_(0, "2.00001", "2"), event(1, "UpdateBonusBalance", "0.005"), round_(1),
        event(1, "DepositWithdraw", "2"), event(1, "DepositWithdraw", "5"),
        event(1, "UpdateBonusBalance", "10"), event(1, "UpdateBonusBalance", "-2"),
        (1, "FreeRound", "", "", "1", ""), round_(1, "4", "4"),
    ])
    state, coverage = data["states"][0], data["state_coverage"][0]
    assert state["REAL_losing_rounds"] == 2
    assert state["REAL_observed_run_losses_eur"] == Decimal("2.00001")
    assert state["REAL_loss_deposit_links"] == 1
    assert state["REAL_bonus_credit_after_loss_count"] == 1
    assert state["REAL_deposit_after_loss_same_block_followup_count"] == 1
    assert state["REAL_mean_first_stake_change_after_deposit"] == 1
    assert coverage["deposit_without_eligible_loss_prefix_count"] == 1
    assert coverage["bonus_credit_without_eligible_loss_prefix_count"] == 1
    assert coverage["confirmed_bonus_award_available"] is False
    assert {sample[-3:] for sample in samples} == {("deposit", 0, 0), ("bonus_credit", SECOND, 0)}


@pytest.mark.parametrize("gaming", (False, True))
def test_cross_credit_precedes_deposit_reset_and_financial_only_retains_relation(gaming):
    rows = [round_(0), event(30, "UpdateBonusBalance", "4"), event(10_000, "DepositWithdraw", "5"),
            event(10_000, "UpdateBonusBalance", "6")]
    if gaming:
        rows += [round_(10_010, "4", "4"), event(10_020, "DepositWithdraw", "7")]
    data, samples = calculate(rows)
    state, transition = data["states"], data["transitions"][0]
    assert all(row["REAL_bonus_credit_after_loss_count"] == 0 for row in state)
    assert transition["REAL_cross_bonus_credit_after_loss_count"] == 1
    assert transition["REAL_cross_bonus_credit_after_loss_total_amount_eur"] == Decimal(4)
    assert transition["REAL_cross_deposit_after_loss_count"] == 1
    assert transition["REAL_cross_deposit_after_loss_mean_loss_to_event_seconds"] == 10_000
    assert transition["REAL_cross_deposit_after_loss_followup_count"] == int(gaming)
    assert transition["REAL_cross_deposit_after_loss_mean_first_stake_change"] == (1.0 if gaming else None)
    assert [sample[0] for sample in samples] == ["cross", "cross"]


def test_barriers_skip_incompatible_links_and_observed_nonloss_refutes_terminal():
    data, _ = calculate([round_(0), event(30, "BalanceCorrection", "1"), event(5000, "DepositWithdraw", "5")])
    assert len(data["states"]) == 2
    assert data["transitions"] == []

    data, _ = calculate([round_(0), round_(1, "2", "2"), event(5000, "DepositWithdraw", "5")])
    assert data["transitions"][0]["REAL_cross_deposit_after_loss_count"] == 0
    assert data["transitions"][0]["BONUS_cross_deposit_after_loss_count"] is None
    assert data["transition_coverage"][0]["terminal_status"] == "last_round_nonloss"


def test_ten_round_windows_and_exact_significant_win_threshold():
    rows = [round_(n, "2", "2") for n in range(10)]
    rows += [round_(10, "2", "20"), *[round_(10 + 2*n, "4", "4") for n in range(1, 10)],
             event(30, "DepositWithdraw", "1"), round_(30, "4", "4"), round_(31, "0", "100")]
    data, _ = calculate(rows)
    state = data["states"][0]
    assert state["REAL_win_triggers"] == state["REAL_win_complete"] == 1
    assert state["REAL_win_mean_stake_change_complete"] == 1
    assert state["REAL_win_mean_prepost_stake_change"] == 1
    assert state["REAL_win_mean_prepost_intensity_change"] == -0.5
    assert state["REAL_win_deposit_in_complete_response"] == 1
    assert state["REAL_win_mean_seconds_to_deposit_complete"] == 20
    assert state["REAL_max_gross_payout_to_stake_multiple"] == 10
    assert data["state_coverage"][0]["REAL_zero_stake_rounds"] == 1


def test_funding_and_gaming_boundaries_distinguish_runs_and_response_opportunities():
    data, _ = calculate([round_(0), event(3000, "DepositWithdraw", "-1"), round_(4800),
                         round_(4801, funding="BONUS"), event(4802, "BalanceCorrection", "1"),
                         round_(4803, funding="BONUS"), round_(4803, funding="MIXED")])
    row = data["states"][0]
    assert row["REAL_loss_runs"] == row["REAL_loss_zero_followup"] == 2
    assert row["BONUS_loss_runs"] == row["BONUS_loss_zero_followup"] == 2
    assert row["MIXED_loss_runs"] == row["MIXED_loss_zero_followup"] == 1


def test_unavailable_fx_preserves_loss_evidence_and_activity_counts():
    data, _ = calculate([round_(1), event(2, "DepositWithdraw", "5")], "ZZZ")
    state = data["states"][0]
    assert state["REAL_observed_run_losses_eur"] is None
    assert state["REAL_loss_deposit_links"] == 1
    assert state["REAL_loss_complete"] == 0
    assert state["REAL_loss_mean_stake_change_complete"] is None


def test_zero_pre_stake_and_timestamp_ties_leave_paired_metrics_unavailable():
    rows = [round_(0, "0", "0") for _ in range(10)]
    rows += [round_(0, "2", "20"), round_(0, "2", "19.99999")]
    rows += [round_(0, "4", "4") for _ in range(9)]
    data, _ = calculate(rows)
    state = data["states"][0]
    assert state["REAL_win_triggers"] == state["REAL_win_complete"] == 1
    assert state["REAL_win_prepost_pairs"] == state["REAL_win_intensity_pairs"] == 0
    assert state["REAL_win_mean_prepost_stake_change"] is None
    assert state["REAL_win_mean_prepost_intensity_change"] is None


def test_appending_a_destination_preserves_intrinsic_origin_predictors():
    observed = [round_(0), round_(1)]
    before, _ = calculate(observed)
    after, _ = calculate(observed + [event(300, "UpdateBonusBalance", "6"),
                                     event(7000, "DepositWithdraw", "7"), round_(7001, "9", "90")])
    assert before["states"][0] == after["states"][0]
    assert after["transitions"][0]["REAL_cross_bonus_credit_after_loss_count"] == 1


def test_link_cannot_skip_an_intervening_activity_session():
    view, tables = fixture([round_(0), round_(5000), round_(10_000)])
    tables["session_links"][0]["to_session_id"] = tables["sessions"][2]["session_id"]
    with pytest.raises(ValueError, match="consecutive same-account sessions"):
        calculate_account(view, tables, fx=FX, config=CONFIG, gaming_gap_ns=GAP)
