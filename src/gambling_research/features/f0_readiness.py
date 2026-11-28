"""Aggregate descriptive checks of the serialized F0 matrices."""

from collections import Counter
from itertools import combinations
from math import isfinite

import numpy as np


_QUANTILES = {"p25": 0.25, "median": 0.50, "p75": 0.75, "p90": 0.90,
              "p95": 0.95, "p99": 0.99}
_MIN_PAIRED = 30
_HIGH_CORRELATION = 0.98
_NEAR_IDENTICAL = 0.99


def _counts(values):
    observed = [value for value in values if value is not None]
    nonfinite = sum(not isfinite(value) for value in observed)
    return {
        "available": len(observed), "null": len(values) - len(observed),
        "zero": sum(value == 0 for value in observed), "nonfinite": nonfinite,
        "distinct": len(set(observed)), "constant": len(set(observed)) == 1,
    }


def _distribution(values):
    summary = _counts(values)
    observed = [value for value in values if value is not None and isfinite(value)]
    if not observed:
        return summary | dict.fromkeys(("mean", "std_sample", "min", "max", *_QUANTILES))
    vector = np.asarray(observed, dtype=np.float64)
    scale = float(np.max(np.abs(vector))) or 1.0
    scaled = vector / scale
    std = float(np.std(scaled, ddof=1)) * scale if len(vector) > 1 else None
    quantiles = np.quantile(scaled, list(_QUANTILES.values()), method="linear") * scale
    return summary | {"mean": float(np.mean(scaled)) * scale,
                      "std_sample": std if std is not None and isfinite(std) else None,
                      "min": float(np.min(vector)), "max": float(np.max(vector))} | dict(
                          zip(_QUANTILES, map(float, quantiles), strict=True))


def _state_opportunity(name, columns, coverage):
    if name == "mean_deposit_gap_seconds":
        pairs = coverage["deposit_gap_pair_count"]
        return {"basis": "compatible adjacent deposit pairs", "positive": sum(count > 0 for count in pairs),
                "pairs": sum(pairs)}
    funding, _, feature = name.partition("_")
    if funding not in {"REAL", "BONUS", "MIXED"}:
        return None
    if feature == "mean_round_gap_seconds":
        pairs = coverage[f"{funding}_round_gap_pair_count"]
        return {"basis": "eligible gaming-block round pairs", "positive": sum(count > 0 for count in pairs),
                "pairs": sum(pairs)}
    rounds = columns[f"{funding}_rounds"]
    stakes = coverage[f"{funding}_positive_stake_round_count"]
    if feature == "rounds_per_minute":
        denominator = columns["session_duration_seconds"]
        return {"basis": "positive activity-session duration", "positive": sum(value > 0 for value in denominator)}
    if feature == "stake_cv":
        return {"basis": "two eligible rounds and positive mean stake",
                "positive": sum(n >= 2 and positive > 0 for n, positive in zip(rounds, stakes, strict=True))}
    if feature == "std_stake_sample_eur":
        return {"basis": "two or more eligible rounds", "positive": sum(n >= 2 for n in rounds)}
    if feature == "payout_to_stake_ratio":
        return {"basis": "positive total stake", "positive": sum(n > 0 for n in stakes)}
    if feature in {"loss_round_ratio", "unique_games_ratio", "mean_stake_eur", "median_stake_eur",
                   "min_stake_eur", "max_stake_eur"}:
        return {"basis": "at least one eligible round", "positive": sum(n > 0 for n in rounds)}
    return None


def _redundancy(columns):
    numerics = {name: np.array([np.nan if v is None else float(v) for v in values])
                for name, values in columns.items()}
    result = []
    for left, right in combinations(columns, 2):
        x, y = numerics[left], numerics[right]
        mask = np.isfinite(x) & np.isfinite(y)
        size = int(mask.sum())
        if size < _MIN_PAIRED:
            continue
        a, b = x[mask], y[mask]
        if np.ptp(a / (float(np.max(np.abs(a))) or 1)) == 0 or np.ptp(b / (float(np.max(np.abs(b))) or 1)) == 0:
            continue
        a, b = a / np.max(np.abs(a)), b / np.max(np.abs(b))
        correlation = float(np.corrcoef(a, b)[0, 1])
        fraction = None
        if float(np.mean(x[mask] == y[mask])) >= _NEAR_IDENTICAL:
            left_values, right_values = columns[left], columns[right]
            fraction = sum(left_values[i] == right_values[i] for i in np.flatnonzero(mask)) / size
        if abs(correlation) >= _HIGH_CORRELATION or (fraction is not None and fraction >= _NEAR_IDENTICAL):
            result.append({"left": left, "right": right, "paired": size, "pearson_r": correlation,
                           "near_identical": fraction is not None and fraction >= _NEAR_IDENTICAL,
                           "numerically_equal_fraction": fraction})
    return result


def analyze_f0(tables, state_fields, transition_fields):
    """Report nulls, opportunities, distributions and redundancy without account keys."""
    states = {name: tables["states"][name].to_pylist() for name in state_fields}
    transitions = {name: tables["transitions"][name].to_pylist() for name in transition_fields}
    diagnostics = {name: tables["state_coverage"][name].to_pylist()
                   for name in tables["state_coverage"].column_names if name not in {"player_id", "session_id"}}
    financial_only = diagnostics["financial_only"]
    invalid_states = Counter(feature for names in diagnostics["invalid_numeric_features"] for feature in names)
    links = tables["transition_coverage"]
    missing_origins = Counter(name for names in links["unavailable_origin_features"].to_pylist() for name in names)
    missing_destinations = Counter(name for names in links["unavailable_destination_features"].to_pylist() for name in names)
    zero_origins = Counter(name for names in links["zero_origin_relative_features"].to_pylist() for name in names)

    state_summaries = {}
    for name, values in states.items():
        state_summaries[name] = _distribution(values) | {
            "funding": state_fields[name].get("funding"),
            "invalid_calculations": invalid_states[name],
            "opportunity": _state_opportunity(name, states, diagnostics),
            "by_session_kind": {
                "financial_only": _counts([v for v, finance in zip(values, financial_only, strict=True) if finance]),
                "gaming": _counts([v for v, finance in zip(values, financial_only, strict=True) if not finance]),
            },
        }
    transition_summaries = {}
    for name, values in transitions.items():
        operator, base = name.split("__", 1)
        summary = _distribution(values)
        transition_summaries[name] = summary | {
            "funding": state_fields[base].get("funding"),
            "invalid_calculations": summary["nonfinite"],
            "positive_changes": sum(v is not None and v > 0 for v in values),
            "negative_changes": sum(v is not None and v < 0 for v in values),
            "zero_changes": summary["zero"],
            "unavailable_origin": missing_origins[base], "unavailable_destination": missing_destinations[base],
            "undefined_relative_changes": summary["null"] if operator == "rel_change" else None,
            "zero_origin_with_evaluable_endpoints": zero_origins[base] if operator == "rel_change" else None,
        }
    return {
        "version": "f0-readiness-v1",
        "scope": "bounded locked Training pilot",
        "measurement": "Published values. Decimal counts use exact equality. Ranges, means, sample standard deviations, linear quantiles and correlations use Float64.",
        "states": state_summaries,
        "transitions": transition_summaries,
        "state_diagnostics": {name: _distribution([int(v) if isinstance(v, bool) else v for v in values])
                              for name, values in diagnostics.items()
                              if all(v is None or isinstance(v, (bool, int, float)) or hasattr(v, "is_finite") for v in values)},
        "invalid_calculations": {"state_values_unrepresentable_as_float64": sum(invalid_states.values()),
                                 "nonfinite_published_cells": sum(item["nonfinite"] for item in
                                                                (*state_summaries.values(), *transition_summaries.values())),
                                 "monetary_overflow_or_serialization_failures": 0,
                                 "failure_policy": "Invalid or overflowed required values abort publication."},
        "redundancy": {
            "minimum_finite_pairs": _MIN_PAIRED, "minimum_abs_pearson": _HIGH_CORRELATION,
            "minimum_equal_fraction": _NEAR_IDENTICAL,
            "states": _redundancy(states), "transitions": _redundancy(transitions),
            "structural_dependencies": [
                "Funding outcome counts sum to the eligible round count.",
                "Unrounded net result equals gross payout minus stake. Export rounding can prevent exact published additivity.",
                "Game ratios and outcome ratios reuse eligible round counts. Funding intensities share the same session duration.",
                "Mean stake uses total stake and eligible rounds. CV uses the sample standard deviation and positive mean stake.",
                "Relative and absolute changes reuse the same endpoint difference wherever both are evaluable.",
            ],
        },
    }
