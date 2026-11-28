"""Independent F2 checks on synthetic histories with direct pycatch22 calls."""

import csv
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, Overflow
from fractions import Fraction
from importlib.metadata import version
import json
import math
from pathlib import Path
from statistics import stdev
from tempfile import TemporaryDirectory
import tomllib

from pycatch22 import catch22_all

from gambling_research.behavioral.config import BehavioralConfig
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.config import FeatureConfig
from gambling_research.features.cutoffs import load_cutoffs
from gambling_research.features.export import export_features
from gambling_research.features.extraction import prepare_history, prepare_window
from gambling_research.features.io import load_feature_set, load_time_series_coverage
from gambling_research.features.time_series import extract, round_signals
from gambling_research.loader import load_file


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
FUNDING = ("REAL", "BONUS", "MIXED")
SIGNAL_UNITS = {
    "stake": "native_account_currency",
    "net_result": "native_account_currency",
    "stake_change": "fractional_change",
    "inter_round_seconds": "seconds",
    "payout_ratio": "ratio",
}
DIAGNOSTICS = (
    "observed_samples", "missing_samples", "short_runs", "constant_runs", "evaluated_runs",
    "max_finite_run_length", "finite_estimates", "available_characteristics",
)
REASONS = (
    "order_gap_events", "residual_game_action_events", "unknown_event_type_events",
    "configured_barrier_events", "ineligible_round_events",
)
FIELDS = (
    "player_id", "event_id", "event_order", "timestamp", "event_type", "game_id",
    "bet_amount", "win_amount", "amount", "balance_after", "funding_source",
)
ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)
CUTOFF = ORIGIN + timedelta(days=1)
VALIDATION = ValidationConfig.load(CONFIG / "validation_v4.toml")
EDA = EDAConfig.load(CONFIG / "eda_v4.toml")
BEHAVIOR = BehavioralConfig.load(CONFIG / "behavioral.toml")
FEATURES = replace(FeatureConfig.load(CONFIG / "features.toml"), history_mode="explicit_cutoff",
                   time_series_enabled=True, window_days=(1,))
PNN = "MD_pNN_pnn40"
RANGE = "SC_FluctAnal_2_rsrangefit_50_1_logi_prop_r1"
DFA = "SC_FluctAnal_2_dfa_50_1_2_logi_prop_r1"
EMBEDDING = "CO_Embed2_Dist_tau_d_expfit_meandiff"
AMI = "IN_AutoMutualInfoStats_40_gaussian_fmmi"
PERIODICITY = "PD_PeriodicityWang_th0_01"


def write_csv(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, columns)
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def event(rows, player, seconds, kind="ROUND", funding="REAL", stake="3.00", payout="0.00",
          amount="", *, skip_order=False):
    clock = (ORIGIN + timedelta(seconds=seconds)).astimezone(
        timezone(timedelta(hours=2 if len(rows) % 2 else 0)))
    order = (int(rows[-1]["event_order"]) if rows else 0) + 1 + skip_order
    rows.append(dict(player_id=player, event_id=f"{player}-{len(rows)}", event_order=str(order),
                     timestamp=clock.isoformat(), event_type=kind, game_id="synthetic-game" if kind == "ROUND" else "",
                     bet_amount=str(stake) if kind == "ROUND" else "", win_amount=str(payout) if kind == "ROUND" else "",
                     amount=amount, balance_after="", funding_source=funding if kind == "ROUND" else ""))


def fixtures():
    alpha = []
    event(alpha, "alpha", -1, stake="500.00")
    event(alpha, "alpha", 0, "DepositWithdraw", amount="20.00")
    for index in range(25):
        seconds = index // 2 * 3 + (index // 2) % 3
        stake = 1 + index % 2
        event(alpha, "alpha", seconds, stake=stake, payout=(0, stake, stake * 2, 4)[index % 4])
        if index == 10:
            event(alpha, "alpha", seconds, "selfexclusevOn")
    for index in range(41):
        stake = 0 if index == 20 else 1 + (index * index + 4 * index) % 11
        event(alpha, "alpha", 40 + index, funding="BONUS", stake=stake, payout=index % 7)
    for index in range(99):
        # The first gap is exactly 15 minutes and the second is slightly greater.
        seconds = 980 + index if index < 90 else 1970 + index - 90
        stake = 1 + index // 8 % 2
        event(alpha, "alpha", seconds, stake=stake, payout=(index * index + 4 * index) % 13)
    event(alpha, "alpha", 1978, "GameAction:win")
    for _ in range(26):
        event(alpha, "alpha", 1980, stake="2.15", payout="2.15")
    event(alpha, "alpha", 1981, "balance_reconciliation", amount="0.25")
    for index in range(25):
        event(alpha, "alpha", 1982, funding="BONUS", stake=0, payout=index % 3)
    event(alpha, "alpha", 1983, "AuditUnknown", skip_order=True)
    for index in range(10):
        event(alpha, "alpha", 1984 + index, funding="MIXED", stake=1 + index % 3)
    event(alpha, "alpha", 2000, "UpdateBonusBalance", amount="-0.20")

    beta = []
    event(beta, "beta", 0, "DepositWithdraw", amount="8.00")
    for index in range(81):
        stake = 1 + ((index * index * 11 + index * 3 + 5) % 97) / 100
        event(beta, "beta", 2 + index + index // 3, funding="BONUS", stake=f"{stake:.2f}", payout=index % 5)
    return {"alpha": alpha, "beta": beta}


def source_blocks(rows, gap):
    with (CONFIG / "validation_v4.toml").open("rb") as handle:
        known = set(tomllib.load(handle)["known_event_types"])
    with (CONFIG / "eda_v4.toml").open("rb") as handle:
        adjustments = set(tomllib.load(handle)["additional_continuity_break_types"])
    counts = {key: 0 for key in REASONS}
    counts.update(eligible_rounds=0, round_sessions=0, round_blocks=0, continuity_boundaries=0)
    blocks = []
    last_order = None
    last_round = None
    interrupted = True
    for row in rows:
        stamp = datetime.fromisoformat(row["timestamp"])
        if stamp < ORIGIN or stamp >= CUTOFF:
            continue
        order = int(row["event_order"])
        kind = row["event_type"]
        residual = kind.startswith("GameAction:")
        flags = (last_order is not None and order != last_order + 1, residual,
                 kind not in known and not residual, kind in adjustments, False)
        for name, flag in zip(REASONS, flags, strict=True):
            counts[name] += flag
        counts["continuity_boundaries"] += any(flags)
        interrupted = interrupted or any(flags)
        last_order = order
        if kind != "ROUND":
            continue
        funding = row["funding_source"]
        split = interrupted or stamp - last_round > timedelta(minutes=gap)
        counts["eligible_rounds"] += 1
        counts["round_sessions"] += split
        if split or blocks[-1][0] != funding:
            blocks.append((funding, []))
        blocks[-1][1].append((stamp, Fraction(row["bet_amount"]), Fraction(row["win_amount"])))
        last_round = stamp
        interrupted = False
    counts["round_blocks"] = len(blocks)
    return blocks, counts


def raw_signals(block):
    values = {key: [] for key in SIGNAL_UNITS}
    for index, (stamp, stake, payout) in enumerate(block):
        prior = block[index - 1] if index else None
        values["stake"].append(float(stake))
        values["net_result"].append(float(payout - stake))
        values["payout_ratio"].append(float(payout / stake) if stake else None)
        values["inter_round_seconds"].append((stamp - prior[0]).total_seconds() if prior else None)
        values["stake_change"].append(float(stake / prior[1] - 1) if prior and prior[1] else None)
    return values


def finite_runs(samples):
    run = []
    for value in [*samples, None]:
        if value is not None:
            run.append(value)
        elif run:
            yield run
            run = []


def direct_backend(run):
    output = catch22_all(run, catch24=False, mask_nans=False)
    return dict(zip(output["names"], output["values"], strict=True))


def ordered_median(values):
    sizes = sorted(values)
    length = len(sizes)
    return (sizes[(length - 1) // 2] + sizes[length // 2]) / 2 if length else None


def oracle(rows, gap, minimum, characteristics):
    blocks, counts = source_blocks(rows, gap)
    predictions, run_pnn = {}, {}
    for funding in FUNDING:
        funded = [block for category, block in blocks if category == funding]
        counts.update({f"{funding}_blocks": len(funded), f"{funding}_rounds": sum(map(len, funded)),
                       f"{funding}_max_block_rounds": max(map(len, funded), default=0)})
        channels = [raw_signals(block) for block in funded]
        for signal in SIGNAL_UNITS:
            key = f"{funding}_{signal}"
            metrics = dict.fromkeys(DIAGNOSTICS, 0)
            values = {name: [] for name in characteristics}
            run_pnn[key] = []
            for channels_by_block in channels:
                samples = channels_by_block[signal]
                metrics["missing_samples"] += samples.count(None)
                metrics["observed_samples"] += len(samples) - samples.count(None)
                for run in finite_runs(samples):
                    metrics["max_finite_run_length"] = max(metrics["max_finite_run_length"], len(run))
                    if len(run) < minimum:
                        metrics["short_runs"] += 1
                    elif len(set(run)) == 1:
                        metrics["constant_runs"] += 1
                    else:
                        metrics["evaluated_runs"] += 1
                        answers = direct_backend(run)
                        threshold = 0.04 * stdev(run)
                        pnn = sum(abs(right - left) > threshold for left, right in zip(run, run[1:])) / (len(run) - 1)
                        assert math.isclose(answers[PNN], pnn, rel_tol=1e-12, abs_tol=1e-12)
                        run_pnn[key].append((len(run), pnn))
                        for name, value in answers.items():
                            if math.isfinite(value):
                                values[name].append(value)
                                metrics["finite_estimates"] += 1
            metrics["available_characteristics"] = sum(bool(v) for v in values.values())
            counts.update({f"{key}_{field}": value for field, value in metrics.items()})
            predictions.update({f"time_series__{key}__{name}__median": ordered_median(v) for name, v in values.items()})
    return predictions, counts, run_pnn


def backend_thresholds():
    shape = [((i * i * 11 + 3 * i + 5) % 97) / 13 for i in range(100)]
    finite = {size: {name for name, value in direct_backend(shape[:size]).items() if math.isfinite(value)}
              for size in (8, 24, 39, 40, 48, 78, 79, 100)}
    assert [len(names) for names in finite.values()] == [20, 20, 20, 21, 21, 21, 22, 22]
    assert RANGE not in finite[39] and RANGE in finite[40]
    assert DFA not in finite[78] and DFA in finite[79]
    assert math.isnan(direct_backend([i % 2 for i in range(100)])[EMBEDDING])
    ramp = direct_backend(list(range(24)))
    assert ramp[AMI] == 12 and ramp[PERIODICITY] == 0
    print(f"Backend finite estimates by run length: {[(length, len(names)) for length, names in finite.items()]}")
    print("Even 100 alternating samples leave embedding distance unavailable; ramp at n=24 yields AMI fallback 12 and periodicity sentinel 0.")
    return tuple(direct_backend(shape))


def signals_and_precision(path, characteristics):
    rows = []
    event(rows, "delta", 0, stake="0.05", payout="0.03")
    event(rows, "delta", 0, stake="0.00", payout="0.07")
    event(rows, "delta", 2.75, stake="0.04", payout="0.00")
    event(rows, "delta", 8, stake="0.12", payout="0.12")
    event(rows, "delta", 9, stake="0.07", payout="0.21")
    write_csv(path, FIELDS, rows)
    view = prepare_history(load_file(path), "delta", "EUR", VALIDATION, EDA)
    expected = {
        "stake": [0.05, 0.0, 0.04, 0.12, 0.07],
        "net_result": [-0.02, 0.07, -0.04, 0.0, 0.14],
        "stake_change": [None, -1.0, None, 2.0, -5 / 12],
        "inter_round_seconds": [None, 0.0, 2.75, 5.25, 1.0],
        "payout_ratio": [0.6, None, 0.0, 1.0, 3.0],
    }
    assert round_signals(view.rounds) == expected
    for power in (-996, 996):
        pattern = [1 + (i * i + i * 3 + 1) % 13 for i in range(82)]
        rows = []
        for index, sample in enumerate(pattern):
            event(rows, "delta", index, stake=str(Decimal.from_float(math.ldexp(sample, power))))
        write_csv(path, FIELDS, rows)
        view = prepare_history(load_file(path), "delta", "EUR", VALIDATION, EDA)
        actual, _ = extract(view, 15, FEATURES)
        direct = direct_backend(pattern)
        for name in characteristics:
            value = actual[f"REAL_stake__{name}__median"]
            assert (value is None if not math.isfinite(direct[name]) else
                    math.isclose(value, direct[name], rel_tol=1e-12, abs_tol=1e-12)), (power, name)
    rows = []
    event(rows, "delta", 0, stake="1e-400", payout="1e400")
    event(rows, "delta", 1, stake="0", payout="0")
    write_csv(path, FIELDS, rows)
    view = prepare_history(load_file(path), "delta", "EUR", VALIDATION, EDA)
    assert round_signals(view.rounds) == {
        "stake": [None, 0.0], "net_result": [None, 0.0], "stake_change": [None, -1.0],
        "inter_round_seconds": [None, 1.0], "payout_ratio": [None, None],
    }
    print("All five exact signal vectors agree. All 44 stake characteristic positions agree with direct backends at binary scales 2**±996; ordinary float overflow and nonzero-to-zero conversions are missing.")

    rows = []
    event(rows, "delta", 0, stake="1e-600000", payout="1e600000")
    write_csv(path, FIELDS, rows)
    view = prepare_history(load_file(path), "delta", "EUR", VALIDATION, EDA)
    try:
        extract(view, 15, FEATURES)
    except Overflow:
        print("Reproduced numeric edge defect: an admitted exponent-form amount can overflow Decimal ratio arithmetic before the Float64 guard.")
    else:
        raise AssertionError("Check whether the Decimal overflow defect has been fixed")
    rows = []
    event(rows, "delta", 0, stake="1e600000", payout="1e-600000")
    write_csv(path, FIELDS, rows)
    view = prepare_history(load_file(path), "delta", "EUR", VALIDATION, EDA)
    _, diagnostic = extract(view, 15, FEATURES)
    assert diagnostic["REAL_payout_ratio_observed_samples"] == 1
    assert round_signals(view.rounds)["payout_ratio"] == [0.0]
    print("Reproduced numeric edge defect: positive ratio 1e-1200000 is rounded to Decimal zero and counted as observed.")


def verify_export(base, characteristics):
    source = base / "raw"
    datasets = fixtures()
    meta = []
    for player, rows in datasets.items():
        path = f"csv/local/{player}.csv"
        write_csv(source / "synthetic" / path, FIELDS, rows)
        meta.append(dict(file=path, net_id="local", player_id=player, currency="EUR", currency_basis="synthetic"))
    write_csv(source / "synthetic" / "account_currency.csv", tuple(meta[0]), meta)
    cutoffs = [dict(source_package="synthetic", player_id=player, cutoff_utc=CUTOFF.isoformat()) for player in datasets]
    cutoffs.append(dict(source_package="synthetic", player_id="beta", cutoff_utc=(ORIGIN - timedelta(days=1)).isoformat()))
    cutoff_path = base / "cutoffs.csv"
    write_csv(cutoff_path, tuple(cutoffs[0]), cutoffs)
    requests = load_cutoffs(cutoff_path)

    def run(target, config=FEATURES):
        out = base / target
        export_features(source, ["synthetic"], requests, cutoff_path, out, config, VALIDATION, EDA, BEHAVIOR)
        return out

    before = run("before")
    disabled = run("disabled", replace(FEATURES, time_series_enabled=False))
    unchanged = ("baseline.csv", "loss_deposit.csv", "win_response.csv", "observation_index.csv")
    for file in unchanged:
        assert (before / file).read_bytes() == (disabled / file).read_bytes()
    frames = [read_csv(before / name) for name in ("observation_index.csv", "time_series.csv",
                                                  "time_series_coverage.csv", "combined.csv")]
    prior_groups = [read_csv(before / file) for file in unchanged[:-1]]
    definitions = json.loads((before / "feature_dictionary.json").read_text())
    provenance = json.loads((before / "provenance.json").read_text())
    assert provenance["time_series"]["package_version"] == "1.0.2"
    assert provenance["time_series"]["minimum_finite_run_length"] == 24
    assert provenance["time_series"]["catch24"] is provenance["time_series"]["mask_nans"] is False
    assert provenance["feature_counts"] == {"baseline": 63, "loss_deposit": 78, "win_response": 42,
                                             "time_series": 330, "combined": 513}
    assert len(frames[0]) == 9
    for index, (meta_row, f2, coverage, combined) in enumerate(zip(*frames, strict=True)):
        assert meta_row["coverage_status"] == "unverified"
        assert len({meta_row["observation_id"], f2.pop("observation_id"), coverage.pop("observation_id"),
                    combined["observation_id"]}) == 1
        rows = [] if meta_row["cutoff_utc"] != CUTOFF.isoformat() else datasets[meta_row["player_id"]]
        gap = float(meta_row["session_gap_minutes"])
        estimates, counts, pnn = oracle(rows, gap, 24, characteristics)
        assert set(estimates) == set(f2)
        assert {name: int(value) for name, value in coverage.items()} == counts, index
        assert int(meta_row["observed_round_count"]) == counts["eligible_rounds"]
        assert list(combined)[1:] == definitions["feature_sets"]["combined"]
        assert set(coverage).isdisjoint(combined)
        for table in prior_groups:
            assert all(combined[key] == value for key, value in table[index].items())
        for name, expected in estimates.items():
            assert combined[name] == f2[name]
            if expected is None:
                assert f2[name] == "", (index, name, f2[name])
            else:
                assert math.isclose(float(f2[name]), expected, rel_tol=1e-12, abs_tol=1e-12), (index, name)
            funding_signal, characteristic, aggregation = name.split("__")[1:]
            funding, signal = funding_signal.split("_", 1)
            definition = definitions["features"][name]
            assert definition["signal"] == signal and definition["signal_unit"] == SIGNAL_UNITS[signal]
            assert definition["funding_source"] == funding and definition["characteristic"] == characteristic
            assert definition["aggregation"] == aggregation == "median"
            assert definition["role"] == "predictor" and definition["clock"] == "eligible_round_index"
            assert "unweighted median" in definition["definition"]
        if rows and meta_row["player_id"] == "alpha" and gap == 15:
            run_estimates = pnn["REAL_stake"]
            assert run_estimates == [(25, 1.0), (90, 11 / 89)], run_estimates
            expected_median = (1 + 11 / 89) / 2
            assert math.isclose(float(f2[f"time_series__REAL_stake__{PNN}__median"]), expected_median)
            weighted = (25 + 90 * 11 / 89) / 115
            print(f"Unequal-run REAL stake pNN40 (25 vs 90 observations): median={expected_median:.6f}, sample-length-weighted mean={weighted:.6f}, weighted median={11 / 89:.6f}.")
    assert list(definitions["time_series_coverage"]["columns"]) == list(frames[2][0])
    x, index = load_feature_set(before, "time_series")
    assert x.shape == (9, 330)
    assert load_time_series_coverage(before).observation_id.equals(index.observation_id)

    for player, rows in datasets.items():
        input_path = source / f"synthetic/csv/local/{player}.csv"
        view = prepare_window(load_file(input_path), player, "EUR", CUTOFF, 1, VALIDATION, EDA)
        saved = extract(view, 15, FEATURES)
        event(rows, player, 86400, "selfexclusevOn", skip_order=True)
        event(rows, player, 86400, stake="broken")
        rows[-1]["event_id"] = rows[1]["event_id"]
        rows[-1]["event_order"] = "0"
        event(rows, player, 86401, "GameAction:bet")
        write_csv(input_path, FIELDS, rows)
        view = prepare_window(load_file(input_path), player, "EUR", CUTOFF, 1, VALIDATION, EDA)
        assert extract(view, 15, FEATURES) == saved
    after = run("after")
    for file in (*unchanged, "time_series.csv", "time_series_coverage.csv", "combined.csv", "feature_dictionary.json"):
        assert (before / file).read_bytes() == (after / file).read_bytes()
    assert provenance["raw_input_sha256"] != json.loads((after / "provenance.json").read_text())["raw_input_sha256"]
    print("9 observations: 2,970 F2 cells and 1,242 coverage diagnostics agree with the independent oracle. F0/F1 CSVs match byte-for-byte with F2 disabled. After cutoff appends, all CSVs and the dictionary are byte-identical and input hashes change.")


def main():
    assert version("pycatch22") == "1.0.2"
    characteristics = backend_thresholds()
    with TemporaryDirectory(prefix="ante-audit-catch22-") as directory:
        root = Path(directory)
        signals_and_precision(root / "numeric/input.csv", characteristics)
        verify_export(root, characteristics)


if __name__ == "__main__":
    main()
