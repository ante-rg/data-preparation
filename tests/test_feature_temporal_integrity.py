import csv
from datetime import datetime, timezone

import pytest

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.cutoffs import load_cutoffs
from gambling_research.features.extraction import WindowValidationError, prepare_history, prepare_window
from gambling_research.features.sequences import prepare_sequences
from gambling_research.features.time_series import round_signals
from gambling_research.loader import load_file


VALIDATION = ValidationConfig()
EDA = EDAConfig()
DAY_CUTOFF = datetime(2025, 1, 3, tzinfo=timezone.utc)


def event(order, at):
    return ("synthetic", f"event-{order}", order, at, "ROUND", "game", "2.00", "0.00", "", "0.00", "REAL")


def history(path, *rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(VALIDATION.required_columns)
        writer.writerows(rows)
    return load_file(path)


def window(source, cutoff=DAY_CUTOFF):
    return prepare_window(source, "synthetic", "EUR", cutoff, 1, VALIDATION, EDA)


def test_cutoff_rejects_interior_exclusion_instead_of_creating_adjacency(tmp_path):
    source = history(
        tmp_path / "interleaved.csv",
        event(1, "2025-01-02T00:00:00Z"),
        event(3, "2025-01-03T00:00:00Z"),
        event(2, "2025-01-02T00:00:10Z"),
    )
    with pytest.raises(WindowValidationError, match="noncontiguous source rows"):
        window(source)


def test_cutoff_still_ignores_a_consecutive_future_suffix(tmp_path):
    original = [
        event(1, "2025-01-01T23:59:59Z"),
        event(2, "2025-01-02T00:00:00Z"),
        event(3, "2025-01-02T00:00:10Z"),
    ]
    before = window(history(tmp_path / "events.csv", *original))
    # The suffix repeats a selected event ID and order. It remains outside the
    # half-open window, and the two selected source records remain adjacent.
    after = window(history(tmp_path / "events.csv", *original, event(2, "2025-01-03T00:00:00Z")))
    for view in (before, after):
        assert view.events["_source_record"].tolist() == [3, 4]
        assert view.events.event_id.tolist() == ["event-2", "event-3"]
        assert len(prepare_sequences(view, 15).blocks) == 1


def test_cutoff_includes_only_the_exact_nanosecond_half_open_interval(tmp_path):
    cutoff_csv = tmp_path / "cutoff.csv"
    cutoff_csv.write_text(
        "source_package,player_id,cutoff_utc\np1,synthetic,2025-01-03T01:00:00.000000100+01:00\n",
        encoding="utf-8",
    )
    cutoff = load_cutoffs(cutoff_csv)[0].cutoff_utc
    source = history(
        tmp_path / "events.csv",
        event(1, "2025-01-02T00:00:00.000000099Z"),
        event(2, "2025-01-02T00:00:00.000000100Z"),
        event(3, "2025-01-03T00:00:00.000000099Z"),
        event(4, "2025-01-03T00:00:00.000000100Z"),
        event(5, "2025-01-03T00:00:00.000000101Z"),
    )

    view = window(source, cutoff)
    assert cutoff.isoformat() == "2025-01-03T00:00:00.000000100+00:00"
    assert view.events["_source_record"].tolist() == [3, 4]
    assert view.events.event_id.tolist() == ["event-2", "event-3"]


def test_nanosecond_precision_preserves_utc_ties_and_strict_session_threshold(tmp_path):
    source = history(
        tmp_path / "events.csv",
        event(1, "2025-01-02T00:00:00.000000099Z"),
        event(2, "2025-01-02T00:00:00.000000100Z"),
        event(3, "2025-01-02T00:15:00.000000100Z"),
        event(4, "2025-01-02T01:15:00.0000001000+01:00"),
        event(5, "2025-01-02T00:30:00.000000101Z"),
    )

    sequences = prepare_sequences(window(source), 15)
    assert [sequences.rounds.iloc[block.round_slice].event_id.tolist() for block in sequences.blocks] == [
        ["event-1", "event-2", "event-3", "event-4"], ["event-5"],
    ]
    first = sequences.rounds.iloc[sequences.blocks[0].round_slice]
    assert first.timestamp.iloc[2] == first.timestamp.iloc[3]
    assert round_signals(first)["inter_round_seconds"] == [None, 1e-9, 900, 0]


def test_source_with_unrepresentable_timestamp_precision_is_rejected(tmp_path):
    source = history(tmp_path / "events.csv", event(1, "2025-01-02T00:00:00.0000000001Z"))
    with pytest.raises(WindowValidationError, match="unsupported-precision timestamps"):
        window(source)
    with pytest.raises(WindowValidationError, match="invalid_timestamp"):
        prepare_history(source, "synthetic", "EUR", VALIDATION, EDA)


def test_nanosecond_threshold_comparison_does_not_round_through_float(tmp_path):
    source = history(
        tmp_path / "long_history.csv",
        event(1, "2025-01-01T00:00:00Z"),
        event(2, "2025-07-20T00:00:00.000000001Z"),
    )
    view = prepare_history(source, "synthetic", "EUR", VALIDATION, EDA)

    # The interval is 200 days plus one nanosecond. Float64 seconds alone
    # cannot distinguish it from the exact 200-day session threshold.
    assert len(prepare_sequences(view, 200 * 24 * 60).blocks) == 2
