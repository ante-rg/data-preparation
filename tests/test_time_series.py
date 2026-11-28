import csv
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.coverage import ContinuityBreak
from gambling_research.features.config import FeatureConfig
from gambling_research.features.extraction import prepare_history, prepare_window
from gambling_research.features.sequences import prepare_sequences
from gambling_research.features.time_series import catalog_entry, extract, round_signals
from gambling_research.loader import load_file


ORIGIN = datetime(2024, 4, 1, tzinfo=timezone.utc)
VALIDATION = ValidationConfig(known_event_types=(*ValidationConfig().known_event_types, "balance_reconciliation"))
EDA = EDAConfig(additional_continuity_break_types=("balance_reconciliation",))
CONFIG = FeatureConfig(time_series_enabled=True)
PNN40 = "REAL_stake__MD_pNN_pnn40__median"


def event(order, seconds, event_type="ROUND", funding="REAL", stake="2", payout="0", amount=""):
    playing = event_type == "ROUND"
    return ("synthetic", f"e{order}", order, (ORIGIN + timedelta(seconds=seconds)).isoformat(),
            event_type, "game" if playing else "", stake if playing else "", payout if playing else "",
            amount, "0", funding if playing else "")


def history(tmp_path, rows):
    path = tmp_path / "events.csv"
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(VALIDATION.required_columns)
        writer.writerows(rows)
    return load_file(path)


def view_for(tmp_path, rows):
    return prepare_history(history(tmp_path, rows), "synthetic", "EUR", VALIDATION, EDA)


def test_round_blocks_preserve_original_events_and_do_not_bridge_breaks(tmp_path):
    view = view_for(tmp_path, [
        event(1, 0, "DepositWithdraw", amount="8"), event(2, 0),
        event(3, 0, "DepositWithdraw", amount="5"), event(4, 0, stake="0", payout="4"),
        event(5, 60, stake="4", payout="8"), event(6, 960, funding="BONUS"),
        event(7, 960, stake="3"), event(8, 960, "selfexclusevOn"), event(9, 960, stake="6"),
        event(10, 960, "GameAction:win"), event(11, 961),
        event(13, 962, "UnknownAction"), event(14, 962, funding="MIXED"),
        event(15, 963, "balance_reconciliation", amount="-1"), event(16, 963, funding="MIXED"),
        event(17, 1864, funding="MIXED"), event(18, 1865, "DepositWithdraw", amount="5"),
    ])
    sequences = prepare_sequences(view, 15)
    assert sequences.player.keys == {"file": "events.csv", "player_id": "synthetic", "currency": "EUR"}
    assert sequences.events.event_order.tolist() == [*range(1, 12), *range(13, 19)]
    assert sequences.events.iloc[list(sequences.round_event_positions)].event_order.tolist() == [2, 4, 5, 6, 7, 9, 11, 14, 16, 17]
    assert [sequences.rounds.iloc[block.round_slice].event_order.tolist() for block in sequences.blocks] == [
        [2, 4, 5], [6], [7, 9], [11], [14], [16], [17],
    ]
    assert [(block.session_id, block.continuity_id, block.funding_source) for block in sequences.blocks] == [
        (1, 0, "REAL"), (1, 0, "BONUS"), (1, 0, "REAL"), (2, 1, "REAL"),
        (3, 2, "MIXED"), (4, 3, "MIXED"), (5, 3, "MIXED"),
    ]
    assert sequences.events.iloc[sequences.blocks[0].event_slice].event_id.tolist() == ["e2", "e3", "e4", "e5"]
    assert sequences.events.iloc[sequences.blocks[2].event_slice].event_id.tolist() == ["e7", "e8", "e9"]
    assert [(key, values.event_order.tolist()) for key, values in sequences.event_segments()] == [
        (0, list(range(1, 10))), (1, [10, 11]), (2, [13, 14]), (3, [15, 16, 17, 18]),
    ]
    assert sequences.events.iloc[11]["_source_record"] == 13  # Order 13 follows order 11 in CSV record 13.
    assert sequences.events.iloc[11]["_continuity_reasons"] == (
        ContinuityBreak.ORDER_GAP | ContinuityBreak.UNKNOWN_EVENT_TYPE).value
    assert round_signals(sequences.rounds.iloc[sequences.blocks[0].round_slice]) == {
        "stake": [2, 0, 4], "net_result": [-2, 4, 4], "stake_change": [None, -1, None],
        "inter_round_seconds": [None, 0, 60], "payout_ratio": [0, None, 2],
    }
    predictors, coverage = extract(view, 15, CONFIG)
    assert predictors[PNN40] is None
    assert coverage["round_sessions"] == 5
    assert coverage["round_blocks"] == 7
    assert coverage["continuity_boundaries"] == 3
    assert coverage["order_gap_events"] == coverage["configured_barrier_events"] == 1
    assert coverage["residual_game_action_events"] == coverage["unknown_event_type_events"] == 1
    assert len(prepare_sequences(view, 30).blocks) == 6


def test_catch22_uses_unweighted_run_median_and_omits_unavailable_estimates(tmp_path):
    rows = []
    for i, stakes in enumerate(([1, 2] * 12, [1, 1, 2, 2] * 8, [3] * 24, [1, 2] * 11 + [1])):
        for j, stake in enumerate(stakes):
            rows.append(event(len(rows) + 1, 1200 * i + j, stake=str(stake)))
    predictors, coverage = extract(view_for(tmp_path, rows), 15, CONFIG)

    # Every change of stake from 1 to 2 or back exceeds 0.04 after z-scoring.
    # The first run has 23 transitions out of 23, the second has 15 out of 31.
    assert predictors[PNN40] == pytest.approx(23 / 31)
    assert predictors["REAL_stake__SC_FluctAnal_2_dfa_50_1_2_logi_prop_r1__median"] is None
    assert predictors["REAL_stake__SC_FluctAnal_2_rsrangefit_50_1_logi_prop_r1__median"] is None
    assert len(predictors) == 330
    assert coverage["REAL_stake_observed_samples"] == 103
    assert coverage["REAL_stake_max_finite_run_length"] == 32
    assert coverage["REAL_stake_short_runs"] == 1
    assert coverage["REAL_stake_constant_runs"] == 1
    assert coverage["REAL_stake_evaluated_runs"] == 2
    assert coverage["BONUS_stake_available_characteristics"] == 0
    entry = catalog_entry(f"time_series__{PNN40}", CONFIG.funding_sources)
    assert (entry["role"], entry["clock"], entry["unit"], entry["signal_unit"]) == (
        "predictor", "eligible_round_index", "fraction", "native_account_currency",
    )


def test_undefined_ratio_splits_a_run_and_zero_gap_is_observed(tmp_path):
    rows = [event(i + 1, 0, stake="0" if i == 13 else "2", payout=str(i % 3)) for i in range(27)]
    predictors, coverage = extract(view_for(tmp_path, rows), 15, CONFIG)
    assert predictors["REAL_payout_ratio__MD_pNN_pnn40__median"] is None
    assert coverage["REAL_payout_ratio_observed_samples"] == 26
    assert coverage["REAL_payout_ratio_missing_samples"] == 1
    assert coverage["REAL_payout_ratio_max_finite_run_length"] == 13
    assert coverage["REAL_payout_ratio_short_runs"] == 2
    assert coverage["REAL_payout_ratio_evaluated_runs"] == 0
    assert coverage["REAL_stake_change_missing_samples"] == 2
    assert coverage["REAL_inter_round_seconds_observed_samples"] == 26
    assert coverage["REAL_inter_round_seconds_constant_runs"] == 1
    assert extract(view_for(tmp_path, rows), 15, replace(CONFIG, catch22_min_length=13))[1][
        "REAL_payout_ratio_evaluated_runs"] == 2


def test_extreme_finite_signal_scale_keeps_shape(tmp_path):
    # At this scale, squaring unscaled Float64 values underflows in native z-scoring.
    view = view_for(tmp_path, [event(i + 1, i, stake=f"{1 + i % 2}e-300") for i in range(24)])
    predictors, coverage = extract(view, 15, CONFIG)
    assert predictors[PNN40] == 1
    assert coverage["REAL_stake_evaluated_runs"] == 1

    view = view_for(tmp_path, [event(1, 0, stake="1e-400"), event(2, 1, stake="0")])
    assert round_signals(view.rounds)["stake"] == [None, 0]


def test_explicit_cutoff_ties_and_future_append_leave_f2_unchanged(tmp_path):
    cutoff = ORIGIN + timedelta(days=1)
    rows = [event(1, -1), *(event(i + 2, i // 2, stake=str(1 + i % 2)) for i in range(24))]
    before = prepare_window(history(tmp_path, rows), "synthetic", "EUR", cutoff, 1, VALIDATION, EDA)
    future = [event(26, 86400, stake="malformed"), event(27, 86400, "GameAction:bet")]
    after = prepare_window(history(tmp_path, rows + future), "synthetic", "EUR", cutoff, 1, VALIDATION, EDA)
    assert after.observation_start == ORIGIN
    assert after.observation_end == cutoff
    assert after.events["_source_record"].tolist() == list(range(3, 27))
    assert after.events.event_id.iloc[:2].tolist() == ["e2", "e3"]
    assert extract(before, 15, CONFIG) == extract(after, 15, CONFIG)
    assert extract(after, 15, CONFIG)[0][PNN40] == 1

    empty = prepare_window(history(tmp_path, rows), "synthetic", "EUR", ORIGIN, 1, VALIDATION, EDA)
    # This window retains an isolated round one second before its right endpoint.
    assert extract(empty, 15, CONFIG)[1]["eligible_rounds"] == 1
    empty = prepare_window(history(tmp_path, rows), "synthetic", "EUR", ORIGIN - timedelta(days=1), 1, VALIDATION, EDA)
    empty_predictors, empty_coverage = extract(empty, 15, CONFIG)
    assert all(value is None for value in empty_predictors.values())
    assert all(value == 0 for value in empty_coverage.values())


def test_f2_refuses_status_based_custom_continuity(tmp_path):
    eda = replace(EDA, additional_continuity_break_types=("selfexclusevOn",))
    source = history(tmp_path, [event(1, 0), event(2, 1, "selfexclusevOn"), event(3, 2)])
    view = prepare_history(source, "synthetic", "EUR", VALIDATION, eda)
    with pytest.raises(ValueError, match="self-exclusion"):
        extract(view, 15, CONFIG)
