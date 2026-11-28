from collections import Counter
import csv
import io
import json

import pytest

from audit.session_architecture_preflight import (
    Aggregates, NS, build_topology, check_reconciliation, count_outcomes, count_topology,
    fixed_quantiles, json_text, native_cents, read_history,
)


COLUMNS = (
    "player_id", "event_id", "event_order", "timestamp", "event_type", "game_id",
    "bet_amount", "win_amount", "amount", "balance_after", "funding_source",
)
KNOWN = {"ROUND", "DepositWithdraw", "selfexclusevOn", "UpdateBonusBalance", "balance_reconciliation"}


def history_bytes(rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(COLUMNS)
    for number, (instant, kind, amount) in enumerate(rows, 1):
        fields = ("game", "0.20", "0.00", amount, "", "REAL") if kind == "ROUND" else ("", "", "", amount, "", "")
        writer.writerow(("synthetic", f"event-{number}", number, f"2026-11-01T{instant}Z", kind, *fields))
    return output.getvalue().encode()


def test_activity_comparator_and_outcomes_keep_distinct_units():
    rows = [
        ("00:00:00", "ROUND", ""),
        ("00:30:00", "DepositWithdraw", "2.00"),
        ("01:30:00", "selfexclusevOn", ""),
        ("01:30:00", "ROUND", ""),
        ("01:30:00", "UpdateBonusBalance", "2.00"),
        ("02:00:00", "balance_reconciliation", ""),
        ("03:00:00", "DepositWithdraw", "-3.00"),
        ("04:00:00.000000001", "DepositWithdraw", "1.00"),
    ]
    history = read_history(history_bytes(rows), "synthetic", list(COLUMNS), {"REAL"})
    topology = build_topology(history.times, history.types, history.orders, history.funding,
                              history.financial, KNOWN, {"balance_reconciliation"})
    a = Aggregates()
    count_topology(a, history, topology, KNOWN)
    count_outcomes(a, history, topology, filename_se=False)
    check_reconciliation(a)

    assert a.counts["activity/sessions"] == 3
    assert a.counts["activity/financial_only"] == 2
    assert a.histograms["activity/round_based_sessions_per_activity_session"] == {0: 2, 2: 1}
    assert a.counts["round_based/sessions"] == 2
    assert a.counts["comparison/bridged_gaming_gaps_over_60m"] == 1
    assert a.histograms["comparison/long_gaming_inactivity_in_activity_ns"] == {5400 * NS: 1}
    assert a.histograms["activity/source_rows_in_span_per_session"] == {4: 1, 1: 2}
    assert a.histograms["activity/non_outcome_rows_in_span_per_session"] == {3: 1, 1: 2}
    assert a.counts["transitions/valid_recorded_pairs"] == 1
    assert a.counts["transitions/unavailable_cross_continuity"] == 1
    assert a.histograms["transitions/end_to_start_gap_ns"] == {3600 * NS + 1: 1}
    assert a.counts["outcomes/sessions_straddling_first_activation_by_source"] == 1
    assert a.counts["outcomes/sessions_intersecting_first_activation_utc"] == 1
    assert a.counts["outcomes/activation_without_filename_se"] == 1
    assert a.histograms["outcomes/rounds_after_first_activation_by_source"] == {1: 1}


def test_aggregate_checkpoints_keep_integer_histograms_and_exact_quantiles():
    first = Aggregates(Counter({"x": 2}))
    second = Aggregates(Counter({"x": 3}))
    for value in (0, 0, 60 * NS):
        first.add("time_ns", value)
    second.add("time_ns", 80 * NS)
    first.merge(Aggregates.from_raw(json.loads(json_text(second.raw()))))

    assert first.counts["x"] == 5
    quantiles = fixed_quantiles(first.histograms["time_ns"], seconds=True)
    assert quantiles == dict(n=4, unit="seconds", min=0, max=80, mean=35, sum=140,
                             p25=0, median=30, p75=65, p90=74, p95=77, p99=79.4)


@pytest.mark.parametrize(("text", "expected"), [("0.00", 0), ("123.4", 12340), ("31", 3100)])
def test_scanner_requires_exact_v4_cents(text, expected):
    assert native_cents(text) == expected
    for invalid in ("0.001", "NaN", "1e2", "-1.00", "２.０"):
        with pytest.raises(ValueError, match="monetary amount"):
            native_cents(invalid)
