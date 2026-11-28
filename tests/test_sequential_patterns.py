import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.extraction import prepare_history, prepare_window
from gambling_research.features.sequential_patterns import Pattern, Vocabulary, discover, score, tokenize
from gambling_research.loader import load_file


ROOT = Path(__file__).resolve().parents[1]
VALIDATION = ValidationConfig.load(ROOT / "config" / "validation_v4.toml")
EDA = EDAConfig.load(ROOT / "config" / "eda_v4.toml")
ORIGIN = datetime(2025, 1, 2, tzinfo=timezone.utc)


def event(order, seconds, kind="ROUND", *, stake="2", payout="0", amount="", funding="REAL"):
    is_round = kind == "ROUND"
    timestamp = (ORIGIN + timedelta(seconds=seconds)).isoformat()
    return (
        "synthetic", f"event-{order}", order, timestamp, kind, "game" if is_round else "",
        stake if is_round else "", payout if is_round or kind == "FreeRound" else "",
        amount, "0", funding if is_round else "",
    )


def source(tmp_path, *rows):
    path = tmp_path / "history.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(VALIDATION.required_columns)
        writer.writerows(rows)
    return load_file(path)


def test_tokenization_keeps_source_ties_funding_changes_and_session_envelopes(tmp_path):
    history = source(
        tmp_path,
        event(1, 0, "DepositWithdraw", amount="3"),
        event(2, 0),
        event(3, 0, "DepositWithdraw", amount="2"),
        event(4, 0, payout="3", funding="BONUS"),
        event(5, 0, "selfexclusevOn"),
        event(6, 30, "FreeRound", payout="1"),
        event(7, 31, "UpdateBonusBalance", amount="-1"),
        event(8, 32, "DepositWithdraw", amount="0"),
        event(9, 33, "UpdateBonusBalance"),
        event(10, 60, payout="2", funding="MIXED"),
        event(11, 100, "DepositWithdraw", amount="-2"),
        event(12, 1050, payout="4"),
        event(13, 1050, "UpdateBonusBalance", amount="1"),
        event(14, 1050, "FreeRound"),
        event(15, 1051),
        event(16, 1051, "DepositWithdraw", amount="-4"),
        event(17, 1051, "balance_reconciliation", amount="2"),
        event(18, 1051, "DepositWithdraw", amount="3"),
        event(19, 1051, "GameAction:win"),
        event(20, 1051, "DepositWithdraw", amount="1"),
        event(21, 1052),
        event(23, 1052, stake="0", payout="0"),
    )
    view = prepare_history(history, "synthetic", "EUR", VALIDATION, EDA)
    segments, coverage = tokenize(view, 15)

    assert segments == (
        ("ROUND_LOSS_REAL", "DEPOSIT", "ROUND_WIN_BONUS", "FREE_SPIN_PAYOUT", "BONUS_DEBIT", "ROUND_BREAKEVEN_MIXED"),
        ("ROUND_WIN_REAL", "BONUS_CREDIT", "ROUND_LOSS_REAL"),
        ("ROUND_LOSS_REAL",),
        ("ROUND_BREAKEVEN_REAL",),
    )
    assert coverage == {
        "eligible_rounds": 7,
        "round_sessions": 4,
        "continuity_segments": 4,
        "retained_tokens": 11,
        "retained_financial_events": 4,
        "leading_financial_events": 2,
        "between_session_financial_events": 1,
        "trailing_financial_events": 1,
        "financial_only_segment_events": 1,
        "financial_events_missing_amount": 1,
        "financial_events_zero_amount": 2,
        "max_segment_tokens": 6,
    }
    longer_segments, longer_coverage = tokenize(view, 30)
    assert longer_segments == (
        (*segments[0], "WITHDRAWAL", *segments[1]),
        segments[2],
        segments[3],
    )
    assert longer_coverage["between_session_financial_events"] == 0
    assert longer_coverage["retained_financial_events"] == 5


def test_financial_only_and_empty_views_are_unscoreable(tmp_path):
    history = source(tmp_path, event(1, 0, "DepositWithdraw", amount="-1"))
    view = prepare_history(history, "synthetic", "EUR", VALIDATION, EDA)
    segments, coverage = tokenize(view, 15)
    assert not segments
    assert coverage["financial_only_segment_events"] == 1
    assert coverage["max_segment_tokens"] == 0
    assert score(segments, Vocabulary(10, (Pattern(("DEPOSIT", "WITHDRAWAL"), 10),))) == (None,)

    empty = prepare_window(history, "synthetic", "EUR", ORIGIN, 1, VALIDATION, EDA)
    segments, coverage = tokenize(empty, 15)
    assert not segments
    assert not any(coverage.values())


def test_tokenization_respects_half_open_windows_and_future_appends(tmp_path):
    cutoff = ORIGIN + timedelta(days=1)
    rows = (
        event(1, -1, "DepositWithdraw", amount="1"),
        event(2, 0),
        event(3, 0, "DepositWithdraw", amount="-1"),
        event(4, 1, payout="4"),
    )
    history = source(tmp_path, *rows)
    before = prepare_window(history, "synthetic", "EUR", cutoff, 1, VALIDATION, EDA)
    history = source(
        tmp_path, *rows, event(5, 86_400), event(6, 86_400, "selfexclusevOn"), event(7, 86_401),
    )
    after = prepare_window(history, "synthetic", "EUR", cutoff, 1, VALIDATION, EDA)
    assert tokenize(before, 15) == tokenize(after, 15)
    assert tokenize(after, 15)[0] == (("ROUND_LOSS_REAL", "WITHDRAWAL", "ROUND_WIN_REAL"),)


def test_discovery_counts_distinct_accounts_and_ranks_ties_deterministically():
    accounts = (
        (("A", "B", "A", "B"), ("B", "C")),
        (("A", "B"), ("B", "C")),
        (("A", "B"), ("C", "D")),
        (("B", "C"),),
        (("A",), ("B",)),
        (),
    )
    vocab = discover(accounts, min_fraction=0.75, min_accounts=2)
    assert vocab == Vocabulary(4, (Pattern(("A", "B"), 3), Pattern(("B", "C"), 3)))
    assert discover(reversed(accounts), min_fraction=0.75, min_accounts=2, limit=1) == Vocabulary(
        4, (Pattern(("A", "B"), 3),),
    )


def test_discovery_enforces_both_default_support_thresholds():
    meets_both = [(("A", "B"),)] * 10 + [(("C", "D"),)] * 190
    assert discover(meets_both).patterns == (Pattern(("C", "D"), 190), Pattern(("A", "B"), 10))
    assert discover([*meets_both, (("C", "D"),)]).patterns == (Pattern(("C", "D"), 191),)
    assert discover([(("A", "B"),)] * 9) == Vocabulary(9, ())


def test_scoring_requires_contiguous_tokens_and_never_crosses_sessions():
    vocab = Vocabulary(12, (
        Pattern(("A", "B"), 12),
        Pattern(("B", "C"), 12),
        Pattern(("A", "C", "B"), 12),
        Pattern(("A", "C", "B", "D"), 12),
    ))
    assert score((("A", "C", "B"), ("C", "D")), vocab) == (0, 0, 1, None)
    assert score((("A", "B"), ("B", "C", "D", "D")), vocab) == (1, 1, 0, 0)
    assert score((("A",), ("B",), ("C",), ("D",)), vocab) == (None, None, None, None)
