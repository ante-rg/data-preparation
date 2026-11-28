from decimal import localcontext

from gambling_research.features.extraction import prepare_history, prepare_window
from gambling_research.features.f3_v2_tokens import Token, tokenize_v2
from gambling_research.features.sequential_patterns import tokenize
from test_sequential_patterns import EDA, ORIGIN, VALIDATION, event, source


NS = 1_000_000_000


def view_for(tmp_path, *events):
    return prepare_history(source(tmp_path, *events), "synthetic", "EUR", VALIDATION, EDA)


def test_exact_itemsets_preserve_the_v1_base_session_and_source_order(tmp_path):
    view = view_for(
        tmp_path,
        event(1, 0, stake="100"),
        event(2, 0, "DepositWithdraw", amount="2"),
        event(3, 10, stake="105", payout="1050"),
        event(4, 15, stake="99.75", payout="997.49"),
        event(5, 25, stake="104.74"),
        event(6, 25, stake="0", payout="1", funding="BONUS"),
        event(7, 28, stake="1", payout="1", funding="BONUS"),
        event(8, 33, stake=".94", payout="9.40", funding="BONUS"),
        event(9, 40, stake="14.11"),
    )
    with localcontext() as context:
        context.prec = 3
        (session,), coverage, finance = tokenize_v2(view)

    anchor = session[0].timestamp_ns
    assert session == (
        Token("ROUND_LOSS_REAL", anchor, 2, unknown=("STAKE", "PACE")),
        Token("DEPOSIT", anchor, 3),
        Token("ROUND_WIN_REAL", anchor + 10 * NS, 4, ("STAKE_STABLE", "WIN_SIGNIFICANT"), ("PACE",)),
        Token("ROUND_WIN_REAL", anchor + 15 * NS, 5, ("STAKE_STABLE", "PACE_FASTER")),
        Token("ROUND_LOSS_REAL", anchor + 25 * NS, 6, ("STAKE_INCREASE", "PACE_SLOWER")),
        Token("ROUND_WIN_BONUS", anchor + 25 * NS, 7, ("PACE_TIE",), ("STAKE", "WIN")),
        Token("ROUND_BREAKEVEN_BONUS", anchor + 28 * NS, 8, unknown=("STAKE", "PACE")),
        Token("ROUND_WIN_BONUS", anchor + 33 * NS, 9, ("STAKE_DECREASE", "WIN_SIGNIFICANT", "PACE_STEADY")),
        Token("ROUND_LOSS_REAL", anchor + 40 * NS, 10, ("PACE_STEADY",), ("STAKE",)),
    )
    old_sessions, old_coverage = tokenize(view, 30)
    assert old_sessions == (tuple(token.base for token in session),)
    assert {key: coverage[key] for key in old_coverage} == old_coverage
    assert coverage["stake_modifier_unavailable_rounds"] == 4
    assert coverage["win_modifier_unavailable_rounds"] == 1
    assert coverage["pace_modifier_unavailable_rounds"] == 3
    assert finance["bridge_records"] == ()


def test_financial_bridges_are_separate_and_respect_24_hours_and_barriers(tmp_path):
    view = view_for(
        tmp_path,
        event(1, 0, "DepositWithdraw", amount="1"),
        event(2, 1, "UpdateBonusBalance", amount="1"),
        event(3, 86_401),
        event(4, 86_401, "DepositWithdraw", amount="1"),
        event(5, 172_800, "DepositWithdraw", amount="-1"),
        event(6, 172_801, "FreeRound", payout="2"),
        event(7, 172_801),
        event(8, 172_802, "UpdateBonusBalance", amount="-1"),
        event(9, 259_202),
        event(10, 259_203, "balance_reconciliation", amount="1"),
        event(11, 259_203, "DepositWithdraw", amount="1"),
        event(12, 259_204, "balance_reconciliation", amount="1"),
        event(13, 259_205),
        event(14, 259_205, "DepositWithdraw", amount="-1"),
        event(15, 345_606, "DepositWithdraw", amount="1"),
    )
    sessions, coverage, result = tokenize_v2(view)
    assert tuple(tuple(token.base for token in row) for row in sessions) == (("ROUND_LOSS_REAL",),) * 4
    assert [row[0].source_position for row in sessions] == [4, 8, 10, 14]
    assert coverage["retained_financial_events"] == 0
    assert coverage["between_session_financial_events"] == 4
    assert coverage["leading_financial_events"] == 2
    assert coverage["trailing_financial_events"] == 2
    assert coverage["financial_only_segment_events"] == 1
    assert result["paired_session_gaps"] == result["paired_session_gaps_with_finance"] == 1
    assert result["paired_elapsed_ns"] == 86_400 * NS
    assert result["paired_financial_events"] == 3
    assert result["paired_deposit_events"] == result["paired_withdrawal_events"] == 1
    assert result["paired_free_spin_payout_events"] == 1
    assert result["paired_bonus_credit_events"] == result["paired_bonus_debit_events"] == 0
    assert result["paired_finance_delay_after_previous_ns"] == (86_399 + 86_400) * NS
    assert result["paired_finance_delay_before_next_ns"] == (86_400 + 1) * NS
    assert result["long_session_gaps"] == result["long_gap_financial_events"] == 1
    assert result["barrier_session_gaps"] == result["financial_events_without_anchor"] == 1
    assert result["financial_only_segments_with_finance"] == 1
    assert result["leading_anchored_financial_events"] == result["leading_unanchored_financial_events"] == 1
    assert result["trailing_anchored_financial_events"] == result["trailing_unanchored_financial_events"] == 1
    leading, paired, trailing = result["bridge_records"]
    assert leading["kind"] == "leading_censored"
    assert leading["previous_round_position"] is None
    assert leading["financial_events"][0]["delay_before_next_ns"] == 86_400 * NS
    assert trailing["kind"] == "trailing_censored"
    assert trailing["next_round_position"] is None
    assert trailing["financial_events"][0]["delay_after_previous_ns"] == 0
    assert paired == {
        "kind": "paired", "previous_round_position": 4, "next_round_position": 8, "elapsed_ns": 86_400 * NS,
        "financial_events": (
            {"source_position": 5, "token": "DEPOSIT",
             "delay_after_previous_ns": 0, "delay_before_next_ns": 86_400 * NS},
            {"source_position": 6, "token": "WITHDRAWAL",
             "delay_after_previous_ns": 86_399 * NS, "delay_before_next_ns": NS},
            {"source_position": 7, "token": "FREE_SPIN_PAYOUT",
             "delay_after_previous_ns": 86_400 * NS, "delay_before_next_ns": 0},
        ),
    }


def test_nanosecond_gaps_and_filtered_rows_retain_physical_positions(tmp_path):
    def at_ns(row, nanos):
        return (*row[:3], f"2025-01-02T00:00:00.{nanos:09d}+00:00", *row[4:])

    view = view_for(
        tmp_path,
        at_ns(event(1, 0), 0),
        at_ns(event(2, 0, "selfexclusevOn"), 1),
        at_ns(event(3, 0), 2),
        at_ns(event(4, 0), 3),
        at_ns(event(5, 0), 3),
    )
    (session,), _, _ = tokenize_v2(view)
    assert [token.source_position for token in session] == [2, 4, 5, 6]
    assert [token.timestamp_ns - session[0].timestamp_ns for token in session] == [0, 2, 3, 3]
    assert "PACE_FASTER" in session[2].items
    assert "PACE_TIE" in session[3].items


def test_empty_and_financial_only_views_share_diagnostic_schema(tmp_path):
    history = source(tmp_path, event(1, 0, "DepositWithdraw", amount="1"))
    empty = prepare_window(history, "synthetic", "EUR", ORIGIN, 1, VALIDATION, EDA)
    financial_only = prepare_history(history, "synthetic", "EUR", VALIDATION, EDA)
    empty_tokens, empty_diag, empty_finance = tokenize_v2(empty)
    other_tokens, other_diag, other_finance = tokenize_v2(financial_only)
    assert empty_tokens == other_tokens == ()
    assert empty_diag.keys() == other_diag.keys()
    assert empty_finance.keys() == other_finance.keys()
    assert not any(empty_diag.values())
    assert not any(empty_finance.values())
    assert other_diag["financial_only_segment_events"] == 1
    assert other_finance["financial_events_without_anchor"] == 1
