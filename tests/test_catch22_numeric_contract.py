import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, MAX_EMAX

import pandas as pd

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.catalog import entry
from gambling_research.features.config import FeatureConfig
from gambling_research.features.extraction import prepare_history
from gambling_research.features.time_series import extract, round_signals
from gambling_research.loader import load_file


START = datetime(2024, 4, 1, tzinfo=timezone.utc)
VALIDATION = ValidationConfig()
FEATURES = FeatureConfig(time_series_enabled=True)


def prepare_rounds(tmp_path, amounts):
    path = tmp_path / "events.csv"
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(VALIDATION.required_columns)
        for i, (stake, payout) in enumerate(amounts):
            timestamp = START + timedelta(seconds=i)
            writer.writerow(("sample", f"event-{i}", i + 1, timestamp.isoformat(),
                             "ROUND", "game", stake, payout, "", "", "REAL"))
    return prepare_history(load_file(path), "sample", "EUR", VALIDATION, EDAConfig())


def test_extreme_ratios_are_missing_while_true_zeros_remain_observed(tmp_path):
    view = prepare_rounds(tmp_path, [
        ("1e-600000", "1e600000"), ("1e600000", "1e-600000"),
        ("1e-600000", "0"), ("0", "0"), ("0.30", "0.90"),
    ])

    # The first two gross ratios are 10**±1200000. Only a zero payout on
    # a positive stake defines a zero ratio, and 90 cents / 30 cents is three.
    assert round_signals(view.rounds) == {
        "stake": [None, None, None, 0.0, 0.3],
        "net_result": [None, None, None, 0.0, 0.6],
        "stake_change": [None, None, -1.0, -1.0, None],
        "inter_round_seconds": [None, 1.0, 1.0, 1.0, 1.0],
        "payout_ratio": [None, None, 0.0, None, 3.0],
    }
    _, coverage = extract(view, 15, FEATURES)
    assert coverage["REAL_payout_ratio_observed_samples"] == 2
    assert coverage["REAL_payout_ratio_missing_samples"] == 3
    assert coverage["REAL_payout_ratio_max_finite_run_length"] == 1


def test_decimal_limit_does_not_block_other_signals():
    high = Decimal(f"1e{MAX_EMAX}")
    low = Decimal(f"1e-{MAX_EMAX}")
    rounds = pd.DataFrame({
        "bet_amount": [high, low, high, Decimal(f"2e{MAX_EMAX}")],
        "win_amount": [low, high, high, high],
        "timestamp": [START] * 4,
    })

    signals = round_signals(rounds)
    assert signals["payout_ratio"] == [None, None, 1.0, 0.5]
    assert signals["stake_change"] == [None, -1.0, None, 1.0]
    assert signals["net_result"] == [None, None, 0.0, None]


def test_inter_round_gap_keeps_nanoseconds_with_microsecond_total_seconds(monkeypatch):
    # Older pandas versions discard nanoseconds in total_seconds().
    monkeypatch.setattr(pd.Timedelta, "total_seconds", timedelta.total_seconds)
    first = pd.Timestamp(START) + pd.Timedelta(nanoseconds=1)
    rounds = pd.DataFrame({
        "bet_amount": [Decimal(1)] * 4,
        "win_amount": [Decimal(0)] * 4,
        "timestamp": pd.Series([START, first, first, first + pd.Timedelta(seconds=900, nanoseconds=100)],
                               dtype=object),
    })

    assert round_signals(rounds)["inter_round_seconds"] == [None, 1e-9, 0.0, 900.0000001]


def test_backend_fallbacks_and_length_floors_are_described(tmp_path):
    view = prepare_rounds(tmp_path, [(i, 0) for i in range(1, 25)])
    results, coverage = extract(view, 15, FEATURES)
    ami = "IN_AutoMutualInfoStats_40_gaussian_fmmi"
    periodicity = "PD_PeriodicityWang_th0_01"
    ranges = "SC_FluctAnal_2_rsrangefit_50_1_logi_prop_r1"
    dfa = "SC_FluctAnal_2_dfa_50_1_2_logi_prop_r1"

    # This 24-step ramp hits the AMI search limit and finds no periodic peak.
    for characteristic, result, explanation in (
        (ami, 12.0, "half the run length rounded up"),
        (periodicity, 0.0, "zero when no peak"),
        (ranges, None, "at least 40 samples"),
        (dfa, None, "at least 79 samples"),
    ):
        key = f"REAL_stake__{characteristic}__median"
        assert results[key] == result
        definition = entry(f"time_series__{key}", "time_series", FEATURES.funding_sources)["definition"]
        assert explanation in definition
        if result is not None:
            assert "finite fallback contributes to the median" in definition

    assert coverage["REAL_stake_evaluated_runs"] == 1
    # The ramp also has degenerate embedding distances.
    assert results["REAL_stake__CO_Embed2_Dist_tau_d_expfit_meandiff__median"] is None
    assert coverage["REAL_stake_finite_estimates"] == 19
