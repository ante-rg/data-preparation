"""Hand-derived token and coverage expectations on accepted synthetic activity sessions."""

from collections import Counter
from decimal import Decimal, localcontext
from pathlib import Path

import pandas as pd
import pytest

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.coverage import prepare_player_view
from gambling_research.features.common_data import (
    ACCOUNT_NAMESPACE, ResearchIdentity, prepare_common_account,
)
from gambling_research.features.f3_session_tokens import DIAGNOSTIC_FIELDS, tokenize_account
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.normalization import normalize


ROOT = Path.cwd()
VALIDATION = ValidationConfig.load(ROOT / "config/validation_v4.toml")
EDA = EDAConfig.load(ROOT / "config/eda_v4.toml")
FX = FixedFXSnapshot.load(ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml")
ORIGIN = pd.Timestamp("2026-01-01T00:00:00Z")
SECOND = 1_000_000_000
MINUTE = 60 * SECOND


def event(ns, kind="ROUND", *, game="a", stake="2", payout=None, amount=None, funding="REAL", order=None):
    return {
        "timestamp": (ORIGIN + pd.Timedelta(ns, unit="ns")).isoformat(),
        "event_type": kind, "game_id": game if kind == "ROUND" else "",
        "event_order": order, "bet_amount": stake if kind == "ROUND" else "",
        "win_amount": payout if payout is not None else ("0" if kind == "ROUND" else ""),
        "amount": amount if amount is not None else "", "balance_after": "",
        "funding_source": funding if kind == "ROUND" else "",
    }


def tokenized(*events, rate=Decimal(1)):
    rows = [
        dict(row, player_id="synthetic", event_id=f"event-{i}",
             event_order=str(i if row["event_order"] is None else row["event_order"]))
        for i, row in enumerate(events, 1)
    ]
    view = prepare_player_view(
        "synthetic.csv", "synthetic", "EUR", normalize(pd.DataFrame(rows)), VALIDATION, EDA,
        record_numbers=range(2, len(rows) + 2),
    )
    common = prepare_common_account(
        view, source_package="p1", namespace=ACCOUNT_NAMESPACE, currency_status="known",
        fx=FX, identity=ResearchIdentity(bytes(range(32))),
    ).tables
    outside = Counter()
    result = tokenize_account(view, common["sessions"], common["gaming_blocks"], rate,
                              outside_diagnostics=outside)
    assert list(result) == [session["session_id"] for session in common["sessions"]]
    assert all(tuple(row.diagnostics) == DIAGNOSTIC_FIELDS for row in result.values())
    return tuple(result.values()), outside


def bases(fragments):
    return tuple(tuple(token.base for token in fragment) for fragment in fragments)


def test_finance_edges_financial_only_and_non_token_amounts():
    (gaming, financial), outside = tokenized(
        event(0, "UpdateBonusBalance", amount="1"),
        event(1, "DepositWithdraw", amount="1"),
        event(2, "UpdateBonusBalance", amount="3"),
        event(3, payout="1.999", stake="2.001"),
        event(4, "UpdateBonusBalance", amount=""),
        event(5, "DepositWithdraw", amount="0"),
        event(6, "FreeRound", payout="-1"),
        event(7, "FreeRound", payout="2"),
        event(8, "DepositWithdraw", amount="-1"),
        event(9, "UpdateBonusBalance", amount="-1"),
        event(61 * MINUTE, "DepositWithdraw", amount="2"),
        event(61 * MINUTE + 1, "UpdateBonusBalance", amount="-1"),
        event(61 * MINUTE + 2, "DepositWithdraw", amount="-2"),
    )

    assert bases(gaming.primary) == ((
        "DEPOSIT", "BONUS_CREDIT", "ROUND_LOSS_REAL", "FREE_SPIN_PAYOUT", "WITHDRAWAL",
    ),)
    assert gaming.sensitivity == gaming.primary
    assert gaming.diagnostics["leading_financial_events"] == gaming.diagnostics["trailing_financial_events"] == 2
    assert gaming.diagnostics["financial_events_zero_amount"] == 1
    assert gaming.diagnostics["financial_events_missing_amount"] == 1
    assert gaming.diagnostics["financial_events_ambiguous_amount"] == 1
    assert bases(financial.primary) == (("DEPOSIT", "BONUS_DEBIT", "WITHDRAWAL"),)
    assert financial.diagnostics["financial_only_sessions"] == 1
    assert financial.diagnostics["financial_only_retained_events"] == 3
    assert outside == {
        "excluded_eligible_financial_events": 2, "excluded_candidate/BONUS_CREDIT": 1,
        "excluded_candidate/BONUS_DEBIT": 1,
    }


def test_source_ties_funding_and_game_switches_do_not_cut_motifs():
    (session,), _ = tokenized(
        event(0),
        event(2, "DepositWithdraw", amount="1"),
        event(2, stake="4", payout="40", game="b"),
        event(2, funding="BONUS", game="c"),
        event(3, funding="BONUS", game="c"),
        event(4, funding="MIXED", game="d", payout="2"),
    )

    (tokens,) = session.primary
    assert [row.source_position for row in tokens] == [2, 3, 4, 5, 6, 7]
    assert [row.timestamp_ns - ORIGIN.value for row in tokens] == [0, 2, 2, 2, 3, 4]
    assert tuple(row.base for row in tokens) == (
        "ROUND_LOSS_REAL", "DEPOSIT", "ROUND_WIN_REAL", "ROUND_LOSS_BONUS",
        "ROUND_LOSS_BONUS", "ROUND_BREAKEVEN_MIXED",
    )
    assert set(tokens[2].items) == {"GAME_SWITCH", "STAKE_INCREASE", "WIN_SIGNIFICANT"}
    assert tokens[2].unknown == ("PACE",)
    assert tokens[3].items == ("PACE_TIE",)
    assert set(tokens[3].unknown) == {"STAKE", "GAME"}
    assert tokens[4].items == ("STAKE_STABLE",)
    assert tokens[4].unknown == ("PACE",)
    assert tokens[5].items == ()
    assert session.diagnostics["steady_pace_rounds"] == 1
    assert session.diagnostics["gaming_blocks"] == 3
    assert session.diagnostics["adjacent_pairs"] == 2
    assert session.diagnostics["game_changes/REAL"] == 1
    assert session.diagnostics["same_game_pairs/BONUS"] == 1


def test_gaming_inactivity_resets_only_pace_and_block_comparisons():
    (session,), _ = tokenized(
        event(0), event(35 * MINUTE, "DepositWithdraw", amount="1"),
        event(70 * MINUTE, funding="BONUS", game="b"),
        event(70 * MINUTE + 10, funding="BONUS", game="b"),
        event(70 * MINUTE + 15, funding="REAL", game="b"),
        event(70 * MINUTE + 25, funding="REAL", game="b"),
    )

    tokens, = session.primary
    assert len(tokens) == 6
    assert set(tokens[2].unknown) == {"STAKE", "GAME", "PACE", "PACE_TIE"}
    assert tokens[3].unknown == ("PACE",)
    assert "PACE_FASTER" in tokens[4].items and "GAME" in tokens[4].unknown
    assert "PACE_SLOWER" in tokens[5].items
    assert session.diagnostics["gaming_inactivity_boundaries"] == 1
    assert session.diagnostics["continuity_segments_with_tokens"] == 1


def test_continuity_barriers_and_order_gaps_are_hard_at_tied_timestamps():
    (earlier, later), _ = tokenized(
        event(0), event(0, "BalanceCorrection", amount="99"),
        event(0, "DepositWithdraw", amount="1"), event(0, game="b"),
        event(0, order=6), event(0, order=7),
    )

    assert bases(earlier.primary) == (("ROUND_LOSS_REAL",), ("DEPOSIT", "ROUND_LOSS_REAL"))
    assert bases(later.primary) == (("ROUND_LOSS_REAL", "ROUND_LOSS_REAL"),)
    assert earlier.diagnostics["continuity_segments"] == 2
    assert earlier.diagnostics["game_changes"] == 0
    assert set(earlier.primary[1][-1].unknown) == {"STAKE", "GAME", "PACE", "PACE_TIE"}
    assert "PACE_TIE" in later.primary[0][-1].items


@pytest.mark.parametrize(("previous", "current", "rate", "primary", "sensitivity"), [
    ("4", "6", ".50", "qualifying_increase", "qualifying_increase"),
    ("4", "2", ".50", "qualifying_decrease", "qualifying_decrease"),
    ("4", "5.9999999", ".50", "below_threshold_increase", "qualifying_increase"),
    ("4", "6", ".499999999", "below_threshold_increase", "qualifying_increase"),
    ("1.60", "2", ".50", "below_threshold_increase", "qualifying_increase"),
    ("1.60", "2", ".499999999", "below_threshold_increase", "below_threshold_increase"),
    ("2", "2", None, "unavailable_monetary_comparison", "unavailable_monetary_comparison"),
    ("2", "2", ".50", "unchanged_native_stake", "unchanged_native_stake"),
    ("0", "2", ".50", "unavailable_monetary_comparison", "unavailable_monetary_comparison"),
])
def test_cross_game_combines_exact_native_and_unrounded_eur_thresholds(
    previous, current, rate, primary, sensitivity,
):
    with localcontext(prec=3):
        (session,), _ = tokenized(
            event(0, stake=previous),
            event(1, stake=current, game="b"),
            rate=Decimal(rate) if rate is not None else None,
        )
    for policy, status in (("primary", primary), ("sensitivity", sensitivity)):
        token = getattr(session, policy)[0][-1]
        assert "GAME_SWITCH" in token.items
        assert "STAKE_STABLE" not in token.items
        assert ("STAKE" in token.unknown) == (status == "unavailable_monetary_comparison")
        assert "GAME" not in token.unknown
        assert session.diagnostics[f"cross_game/{policy}/{status}/REAL"] == 1
        for direction in ("increase", "decrease"):
            assert (f"STAKE_{direction.upper()}" in token.items) == (status == f"qualifying_{direction}")


def test_same_game_inclusive_stable_band_and_exact_significant_win():
    (session,), _ = tokenized(
        event(0, stake="100"),
        event(1, stake="105", payout="1050"),
        event(2, stake="99.75", payout="997.4999"),
        event(3, stake="104.73751", payout="0"),
        event(4, stake="0", payout="1"),
        event(5, stake="0", payout="0"),
        rate=None,
    )
    tokens, = session.primary
    assert {"STAKE_STABLE", "WIN_SIGNIFICANT"} <= set(tokens[1].items)
    assert "STAKE_STABLE" in tokens[2].items and "WIN_SIGNIFICANT" not in tokens[2].items
    assert "STAKE_INCREASE" in tokens[3].items
    assert "STAKE_DECREASE" in tokens[4].items and "WIN" in tokens[4].unknown
    assert set(tokens[5].unknown) == {"STAKE", "WIN"}
    assert session.diagnostics["same_game_zero_preceding_stake"] == 1
