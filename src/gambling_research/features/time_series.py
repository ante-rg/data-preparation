"""Event-indexed catch22 characteristics of contiguous complete-round signals."""

from datetime import timedelta
from decimal import Decimal, MAX_EMAX, MIN_EMIN, Overflow, Underflow, localcontext
from importlib.metadata import version
from itertools import groupby
import math
from statistics import median

import pandas as pd

from ..eda.coverage import ContinuityBreak, PlayerView
from .config import FeatureConfig
from .sequences import prepare_sequences


_ONE_SECOND = timedelta(seconds=1)

SIGNALS = {
    "stake": ("native_account_currency", "Recorded round bet_amount"),
    "net_result": ("native_account_currency", "Recorded gross win_amount minus bet_amount"),
    "stake_change": ("fractional_change", "Stake change divided by the preceding positive stake"),
    "inter_round_seconds": ("seconds", "Elapsed UTC seconds from the preceding round"),
    "payout_ratio": ("ratio", "Gross win_amount divided by the current positive stake"),
}

CHARACTERISTICS = {
    "DN_HistogramMode_5": ("normalized_value", "Mode estimated with five histogram bins"),
    "DN_HistogramMode_10": ("normalized_value", "Mode estimated with ten histogram bins"),
    "DN_OutlierInclude_p_001_mdrmd": ("dimensionless", "Timing of large positive observations"),
    "DN_OutlierInclude_n_001_mdrmd": ("dimensionless", "Timing of large negative observations"),
    "CO_FirstCrossing_acf_1e_pointOfCrossing": ("round_steps", "Interpolated lag of the first 1/e autocorrelation crossing"),
    "CO_FirstMin_ac": ("round_steps", "Lag of the first autocorrelation minimum"),
    "SP_Summaries_fft_area_5_1": ("normalized_power", "Integrated power in the lowest fifth of frequencies"),
    "SP_Summaries_fft_wq_50": ("radians_per_round_step", "Angular frequency at half the cumulative spectral power"),
    "FC_LocalSimple_mean3_stde": ("normalized_value", "Standard deviation of errors from a three-point mean forecast"),
    "FC_LocalSimple_mean1_taurat": ("ratio", "Ratio of decorrelation lags after and before differencing"),
    "MD_pNN_pnn40": ("fraction", "Fraction of successive absolute changes greater than 0.04 normalized units"),
    "SB_BinaryStats_mean_longstretch1": ("round_steps", "Length of the longest above-mean stretch"),
    "SB_BinaryStats_diff_longstretch0": ("round_steps", "Length of the longest stretch of non-positive increments"),
    "SB_MotifThree_quantile_hh": ("dimensionless", "Entropy of adjacent pairs after three-symbol quantile encoding"),
    "CO_HistogramAMI_even_5bin_ami2": ("dimensionless", "Lag-two automutual information estimated with five bins"),
    "CO_trev_1_num": ("dimensionless", "Mean cubed lag-one increment, measuring time asymmetry"),
    "IN_AutoMutualInfoStats_40_gaussian_fmmi": ("round_steps", "Lag of the first Gaussian automutual information minimum"),
    "SB_TransitionMatrix_quantile_3_ac_sumdiagcov": ("dimensionless", "Sum of column variances of the three-symbol transition matrix"),
    "PD_PeriodicityWang_th0_01": ("round_steps", "Periodic lag estimated from a detrended autocorrelation function"),
    "CO_Embed2_Dist_tau_d_expfit_meandiff": ("dimensionless", "Discrepancy from an exponential fit to successive embedding distances"),
    "SC_FluctAnal_2_rsrangefit_50_1_logi_prop_r1": ("fraction", "Share of scales in the first rescaled-range fluctuation regime"),
    "SC_FluctAnal_2_dfa_50_1_2_logi_prop_r1": ("fraction", "Share of scales in the first detrended fluctuation regime"),
}

_BACKEND_NOTES = {
    "IN_AutoMutualInfoStats_40_gaussian_fmmi": (
        "When no local minimum is found, pycatch22 returns its lag search limit, "
        "the smaller of 40 and half the run length rounded up. This finite fallback contributes to the median."
    ),
    "PD_PeriodicityWang_th0_01": (
        "Pycatch22 returns zero when no peak meets the periodicity criteria. "
        "This finite fallback contributes to the median."
    ),
    "SC_FluctAnal_2_rsrangefit_50_1_logi_prop_r1": (
        "Pycatch22 needs at least 40 samples in a run for this characteristic."
    ),
    "SC_FluctAnal_2_dfa_50_1_2_logi_prop_r1": (
        "Pycatch22 needs at least 79 samples in a run for this characteristic."
    ),
}

_BOUNDARY_COUNTS = {
    "order_gap_events": ContinuityBreak.ORDER_GAP,
    "residual_game_action_events": ContinuityBreak.RESIDUAL_GAME_ACTION,
    "unknown_event_type_events": ContinuityBreak.UNKNOWN_EVENT_TYPE,
    "configured_barrier_events": ContinuityBreak.CONFIGURED_EVENT,
    "ineligible_round_events": ContinuityBreak.INELIGIBLE_ROUND,
}

_SIGNAL_COUNTS = (
    "observed_samples", "missing_samples", "short_runs", "constant_runs", "evaluated_runs",
    "max_finite_run_length", "finite_estimates", "available_characteristics",
)


def _finite(value: Decimal | float) -> float | None:
    sample = float(value)
    if not math.isfinite(sample) or (sample == 0 and value != 0):
        return None
    return sample


def _difference(value: Decimal, reference: Decimal, *, relative: bool = False) -> float | None:
    try:
        if relative:
            return _finite((value - reference) / reference) if value else -1.0
        return _finite(value - reference)
    except (Overflow, Underflow):
        return None


def _ratio(numerator: Decimal, denominator: Decimal) -> float | None:
    try:
        return _finite(numerator / denominator)
    except (Overflow, Underflow):
        return None


def round_signals(rounds: pd.DataFrame) -> dict[str, list[float | None]]:
    """Build round-aligned signals for a single block, preserving undefined samples."""
    signals = {name: [] for name in SIGNALS}
    previous_stake = None
    previous_time = None
    # Preserve finite relative changes even when the source amounts lie outside Float64.
    # Trap Decimal underflow so nonzero quantities cannot become observed zeros.
    with localcontext(Emax=MAX_EMAX, Emin=MIN_EMIN) as context:
        context.traps[Overflow] = True
        context.traps[Underflow] = True
        for stake, payout, timestamp in zip(rounds.bet_amount, rounds.win_amount, rounds.timestamp):
            signals["stake"].append(_finite(stake))
            signals["net_result"].append(_difference(payout, stake))
            signals["stake_change"].append(
                _difference(stake, previous_stake, relative=True) if previous_stake else None)
            signals["inter_round_seconds"].append(
                (timestamp - previous_time) / _ONE_SECOND if previous_time is not None else None)
            signals["payout_ratio"].append(_ratio(payout, stake) if stake else None)
            previous_stake, previous_time = stake, timestamp
    return signals


def _catch22(values: list[float]) -> list[float]:
    from pycatch22 import catch22_all

    # Keep the native z-scoring numerically usable at extreme floating point scales.
    magnitude = max(map(abs, values))
    if magnitude > 1e100 or magnitude < 1e-100:
        exponent = math.frexp(magnitude)[1]
        values = [math.ldexp(sample, -exponent) for sample in values]
    result = catch22_all(values, catch24=False, mask_nans=False)
    if tuple(result["names"]) != tuple(CHARACTERISTICS) or len(result["values"]) != len(CHARACTERISTICS):
        raise ValueError("Unexpected pycatch22 characteristic schema")
    return result["values"]


def extract(view: PlayerView, gap_minutes: float, config: FeatureConfig) -> tuple[dict, dict]:
    """Return numeric predictors and separate diagnostics for the same observation."""
    sequences = prepare_sequences(view, gap_minutes)
    reasons = view.events["_continuity_reasons"] if len(view.events) else pd.Series(dtype=int)
    status_barrier_flags = (ContinuityBreak.UNKNOWN_EVENT_TYPE | ContinuityBreak.CONFIGURED_EVENT).value
    if len(reasons) and ((reasons & status_barrier_flags).ne(0) & view.events.event_type.eq("selfexclusevOn")).any():
        raise ValueError("F2 requires self-exclusion to be recognized and excluded from configured barriers")
    coverage = {
        "eligible_rounds": len(sequences.rounds),
        "round_sessions": sequences.blocks[-1].session_id if sequences.blocks else 0,
        "round_blocks": len(sequences.blocks),
        "continuity_boundaries": int(reasons.ne(0).sum()),
        **{key: int((reasons & flag.value).ne(0).sum()) for key, flag in _BOUNDARY_COUNTS.items()},
    }

    estimates = {}
    for funding in config.funding_sources:
        coverage.update({f"{funding}_{field}": 0 for field in ("blocks", "rounds", "max_block_rounds")})
        for signal in SIGNALS:
            key = f"{funding}_{signal}"
            estimates[key] = {name: [] for name in CHARACTERISTICS}
            coverage.update({f"{key}_{field}": 0 for field in _SIGNAL_COUNTS})

    for block in sequences.blocks:
        funding = block.funding_source
        if funding not in config.funding_sources:
            continue
        rounds = sequences.rounds.iloc[block.round_slice]
        coverage[f"{funding}_blocks"] += 1
        coverage[f"{funding}_rounds"] += len(rounds)
        maximum = f"{funding}_max_block_rounds"
        coverage[maximum] = max(coverage[maximum], len(rounds))

        for signal, samples in round_signals(rounds).items():
            key = f"{funding}_{signal}"
            _estimate_runs(samples, config.catch22_min_length, key, estimates[key], coverage)

    predictors = {}
    for key, by_characteristic in estimates.items():
        for name, values in by_characteristic.items():
            predictors[f"{key}__{name}__median"] = median(values) if values else None
        coverage[f"{key}_available_characteristics"] = sum(bool(values) for values in by_characteristic.values())
    return predictors, coverage


def _estimate_runs(samples: list[float | None], minimum: int, key: str, estimates: dict, coverage: dict) -> None:
    for is_missing, group in groupby(samples, key=lambda sample: sample is None):
        run = list(group)
        if is_missing:
            coverage[f"{key}_missing_samples"] += len(run)
            continue
        coverage[f"{key}_observed_samples"] += len(run)
        maximum = f"{key}_max_finite_run_length"
        coverage[maximum] = max(coverage[maximum], len(run))
        if len(run) < minimum:
            coverage[f"{key}_short_runs"] += 1
            continue
        if min(run) == max(run):
            coverage[f"{key}_constant_runs"] += 1
            continue
        coverage[f"{key}_evaluated_runs"] += 1
        for name, value in zip(CHARACTERISTICS, _catch22(run), strict=True):
            if math.isfinite(value):
                estimates[name].append(float(value))
                coverage[f"{key}_finite_estimates"] += 1


def catalog_entry(name: str, funding_sources: tuple[str, ...]) -> dict:
    group, channel, characteristic, aggregation = name.split("__")
    funding, signal = channel.split("_", 1)
    if group != "time_series" or funding not in funding_sources or aggregation != "median":
        raise ValueError(f"Unknown time-series feature {name}")
    unit, description = CHARACTERISTICS[characteristic]
    signal_unit, signal_definition = SIGNALS[signal]
    definition = (f"{description} on internally z-scored runs of {signal_definition.lower()}. "
                  "Take the unweighted median of finite estimates across eligible runs in the observation.")
    if backend_note := _BACKEND_NOTES.get(characteristic):
        definition += f" {backend_note}"
    return dict(name=name, group=group, role="predictor", funding_source=funding, unit=unit,
                definition=definition,
                missing_value="Blank if no eligible run yields a finite estimate for this characteristic.",
                signal=signal, signal_unit=signal_unit, clock="eligible_round_index",
                characteristic=characteristic, aggregation=aggregation)


def method_metadata(config: FeatureConfig) -> dict:
    return dict(method="catch22", package="pycatch22", package_version=version("pycatch22"),
                clock="eligible_round_index", signals=list(SIGNALS), characteristics=list(CHARACTERISTICS),
                minimum_finite_run_length=config.catch22_min_length,
                segmentation="shared continuity, round session and contiguous funding; split each signal at missing samples",
                catch24=False, mask_nans=False, aggregation="unweighted median of finite run-level estimates",
                coverage_artifact="time_series_coverage.csv")
