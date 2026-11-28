"""Aggregate-only coverage, sensitivity and readiness for session F2."""

from collections import Counter, defaultdict
from itertools import combinations

import numpy as np

from .f0_readiness import _distribution
from .f2_session_cache import LENGTH_FLOORS, LENGTH_THRESHOLDS, MINIMUM_RUN_LENGTH
from .f2_session_matrices import (
    GROUPS, VARIANTS, _FEATURE_NAMES, _TRANSITION_NAMES, _records,
)
from .time_series import CHARACTERISTICS


_MIN_PAIRED = 30
_MIN_CORRELATION = 0.98
_MIN_EQUAL = 0.99
_GROUP_WIDTH = len(CHARACTERISTICS)
_STATE = "states"
_CHANGE = "transitions"


def _count(mask):
    return int(np.count_nonzero(mask))


def _share(numerator, denominator):
    return numerator / denominator if denominator else None


def _distribution_finite(values):
    return _distribution([float(value) for value in values])


def _pearson(x, y):
    """Pairwise Pearson with scaling before centering and accumulation."""
    if len(x) < 2:
        return None
    x = x / (np.max(np.abs(x)) or 1.0)
    y = y / (np.max(np.abs(y)) or 1.0)
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        return None
    x, y = x - x.mean(), y - y.mean()
    covariance = np.dot(x, y)
    denominator = np.linalg.norm(x) * np.linalg.norm(y)
    return float(np.clip(covariance / denominator, -1.0, 1.0)) if denominator else None


def _redundancy(values, names):
    """Use pair-specific finite denominators for cross-feature redundancy."""
    finite = np.isfinite(values)
    indicators = finite.astype(np.float64)
    sizes = indicators.T @ indicators
    active = np.flatnonzero(finite.sum(axis=0) >= _MIN_PAIRED)
    pairs = []
    for i, j in combinations(active, 2):
        n = int(sizes[i, j])
        if n < _MIN_PAIRED:
            continue
        paired = finite[:, i] & finite[:, j]
        x, y = values[paired, i], values[paired, j]
        exact = _count(x == y) / n
        correlation = _pearson(x, y)
        if exact >= _MIN_EQUAL or (correlation is not None and abs(correlation) >= _MIN_CORRELATION):
            pairs.append({"left": names[i], "right": names[j], "paired": n, "pearson_r": correlation,
                          "numerically_equal_fraction": exact, "near_identical": exact >= _MIN_EQUAL})
    return pairs


def _endpoint_counts(codes):
    """Availability categories are exclusive; invalid differences had two available endpoints."""
    return {"neither": _count(codes == 0), "origin_only": _count(codes == 1),
            "destination_only": _count(codes == 2), "both_finite_difference": _count(codes == 3),
            "both_invalid_difference": _count(codes == 4),
            "origin_available": _count((codes == 1) | (codes >= 3)),
            "destination_available": _count(codes >= 2)}


def _observations(values, accounts):
    finite = np.isfinite(values)
    observed = finite.any(axis=1) if finite.ndim == 2 else finite
    return {"observations": len(accounts), "with_an_estimate": _count(observed),
            "all_unavailable": len(accounts) - _count(observed), "accounts": len(set(accounts)),
            "accounts_with_an_estimate": len({account for account, keep in zip(accounts, observed, strict=True) if keep})}


def _structure(variants, run_rows, block_rows):
    by_group_runs, by_group_blocks = defaultdict(list), defaultdict(list)
    for row in run_rows:
        for policy in row["policies"]:
            by_group_runs[policy, row["funding_source"], row["signal"]].append(row)
    for row in block_rows:
        by_group_blocks[row["policy"], row["funding_source"], row["signal"]].append(row)
    result = {}
    for policy in ("A", "B"):
        matrix = variants[f"{policy}1"]
        state_accounts = matrix.tables[_STATE]["player_id"].to_pylist()
        link_accounts = matrix.tables[_CHANGE]["player_id"].to_pylist()
        table = {}
        for group_index, (funding, signal) in enumerate(GROUPS):
            index = group_index * _GROUP_WIDTH
            columns = slice(index, index + _GROUP_WIDTH)
            runs = by_group_runs[policy, funding, signal]
            blocks = by_group_blocks[policy, funding, signal]
            lengths = np.array([row["finite_samples"] for row in runs], dtype=np.int64)
            calculated = [row for row in runs if row["status"] == "evaluated"]
            calculated_lengths = np.array([row["finite_samples"] for row in calculated], dtype=np.int64)
            extra = [row for row in blocks if row["game_boundaries"]]
            finite = {}
            for offset, characteristic in enumerate(CHARACTERISTICS):
                length_minimum = LENGTH_FLOORS.get(characteristic, MINIMUM_RUN_LENGTH)
                contributing_lengths = np.array([row["finite_samples"] for row in calculated
                                                 if row[characteristic] is not None], dtype=np.int64)
                coverage = len(contributing_lengths)
                length_possible = _count(calculated_lengths >= length_minimum)
                finite[characteristic] = {
                    "finite_estimates": coverage,
                    "length_unavailable_estimates": len(calculated) - length_possible,
                    "backend_nonfinite_estimates": length_possible - coverage,
                    "finite_estimates_by_minimum_run_length": {str(n): _count(contributing_lengths >= n)
                                                               for n in LENGTH_THRESHOLDS},
                    "states": _observations(matrix.states[:, index + offset], state_accounts),
                    "transitions": _observations(matrix.transitions[:, index + offset], link_accounts),
                    "transition_endpoint_availability": _endpoint_counts(matrix.transition_availability[:, index + offset]),
                    "contributing_run_lengths": _distribution_finite(contributing_lengths),
                    "contributing_run_weights": {
                        "unweighted": _distribution_finite(np.ones(coverage)),
                        "sample_count": _distribution_finite(contributing_lengths),
                        "sqrt_count": _distribution_finite(np.sqrt(contributing_lengths)),
                    },
                }
            table[f"{funding}_{signal}"] = {
                "gaming_blocks": len(blocks),
                "signal_sequences": sum(row["sequences"] for row in blocks),
                "additional_same_game_sequences": sum(row["game_boundaries"] for row in blocks),
                "game_boundaries": sum(row["game_boundaries"] for row in blocks),
                "affected_sessions": len({row["session_id"] for row in extra}),
                "affected_accounts": len({row["player_id"] for row in extra}),
                **{name: sum(row[name] for row in blocks)
                   for name in ("observed_samples", "missing_samples", "undefined_samples", "invalid_samples")},
                "finite_run_lengths": _distribution_finite(lengths),
                "finite_run_length_histogram": {str(int(n)): int(count) for n, count in Counter(lengths).items()},
                "runs_at_least_length": {str(n): _count(lengths >= n) for n in LENGTH_THRESHOLDS},
                "evaluated_runs_at_least_length": {str(n): _count(calculated_lengths >= n) for n in LENGTH_THRESHOLDS},
                "short_runs": sum(row["status"] == "short" for row in runs),
                "constant_runs": sum(row["status"] == "constant" for row in runs),
                "eligible_nonconstant_runs": len(calculated),
                "finite_estimates": sum(item["finite_estimates"] for item in finite.values()),
                "states": _observations(matrix.states[:, columns], state_accounts),
                "transitions": _observations(matrix.transitions[:, columns], link_accounts),
                "characteristics": finite,
            }
        result[policy] = {
            "states": _observations(matrix.states, state_accounts),
            "transitions": _observations(matrix.transitions, link_accounts),
            "sessions_affected_by_extra_segmentation": len(
                {row["session_id"] for row in block_rows if row["policy"] == policy and row["game_boundaries"]}),
            "accounts_affected_by_extra_segmentation": len(
                {row["player_id"] for row in block_rows if row["policy"] == policy and row["game_boundaries"]}),
            "groups": table,
        }
    return result


def _readiness(matrix, structure):
    summaries = {}
    for kind, values, names in ((_STATE, matrix.states, _FEATURE_NAMES),
                                (_CHANGE, matrix.transitions, _TRANSITION_NAMES)):
        fields = {}
        for column, name in enumerate(names):
            vector = values[:, column]
            row = _distribution([None if np.isnan(value) else float(value) for value in vector])
            row["all_null"] = not row["available"]
            group_index, characteristic_index = divmod(column, _GROUP_WIDTH)
            funding, signal = GROUPS[group_index]
            characteristic = tuple(CHARACTERISTICS)[characteristic_index]
            row["funding"], row["signal"], row["characteristic"] = funding, signal, characteristic
            if kind == _STATE:
                channel = structure["groups"][f"{funding}_{signal}"]
                details = channel["characteristics"][characteristic]
                row["backend_nonfinite_run_estimates"] = details["backend_nonfinite_estimates"]
                row["length_unavailable_run_estimates"] = details["length_unavailable_estimates"]
                row["invalid_source_signal_samples"] = channel["invalid_samples"]
            else:
                row["endpoint_availability"] = _endpoint_counts(matrix.transition_availability[:, column])
                row["invalid_differences"] = row["endpoint_availability"]["both_invalid_difference"]
            fields[name] = row
        summaries[kind] = {
            "observations": _observations(values, matrix.tables[kind]["player_id"].to_pylist()),
            "fields": fields,
            "cells": {field: sum(row[field] for row in fields.values())
                      for field in ("available", "null", "zero", "nonfinite")},
            "constant_columns": sum(row["constant"] for row in fields.values()),
            "all_null_columns": sum(row["all_null"] for row in fields.values()),
            "redundant_pairs": _redundancy(values, names),
        }
    return summaries | {
        "diagnostic_failures": {
            "invalid_source_signal_samples": sum(ch["invalid_samples"] for ch in structure["groups"].values()),
            "backend_nonfinite_run_estimates": sum(
                cha["backend_nonfinite_estimates"] for ch in structure["groups"].values()
                for cha in ch["characteristics"].values()),
            "invalid_transitions": _count(matrix.transition_availability == 4),
        },
        "redundancy_contract": {
            "minimum_finite_pairs": _MIN_PAIRED, "minimum_abs_pearson": _MIN_CORRELATION,
            "minimum_equal_fraction": _MIN_EQUAL,
            "structural_dependencies": [
                "Signals from one gaming block share eligible rounds and continuity boundaries.",
                "Stake, payout ratio and net result reuse recorded stake or payout.",
                "Catch22 characteristics can encode related properties of the same finite run.",
                "Each transition is an endpoint difference. Adjacent transitions can reuse a state endpoint.",
            ],
        },
    }


def _counts_for_comparison(a, b):
    left, right = np.isfinite(a), np.isfinite(b)
    both = left & right
    shared = _count(both)
    changed = _count(both & (a != b))
    return {
        "jointly_available": shared, "changed": changed, "changed_share": _share(changed, shared),
        "retained_equal": shared - changed, "left_available_only": _count(left & ~right),
        "right_available_only": _count(right & ~left), "neither_available": _count(~left & ~right),
    }


def _feature_comparison(a, b, names):
    details = {}
    for index, name in enumerate(names):
        x, y = a[:, index], b[:, index]
        paired = np.isfinite(x) & np.isfinite(y)
        finite_x, finite_y = x[paired], y[paired]
        with np.errstate(over="ignore"):
            differences = np.abs(finite_y - finite_x)
        representable = np.isfinite(differences)
        details[name] = _counts_for_comparison(x, y) | {
            "absolute_difference": _distribution_finite(differences[representable]),
            "unrepresentable_absolute_differences": _count(~representable),
            "pearson_r": _pearson(finite_x, finite_y),
            "paired_pearson_denominator": len(finite_x),
        }
    groups = {f"{funding}_{signal}": _counts_for_comparison(a[:, n * _GROUP_WIDTH:(n + 1) * _GROUP_WIDTH],
                                                            b[:, n * _GROUP_WIDTH:(n + 1) * _GROUP_WIDTH])
              for n, (funding, signal) in enumerate(GROUPS)}
    return _counts_for_comparison(a, b) | {"groups": groups, "fields": details}


def _bucket_comparison(a, b, values, limits):
    """Count changed jointly finite cells per ordered, nonoverlapping bucket."""
    both = np.isfinite(a) & np.isfinite(b)
    changed = both & (a != b)
    records, lower = [], None
    for upper in (*limits, None):
        mask = both.copy()
        if upper is not None:
            mask &= values <= upper
        if lower is not None:
            mask &= values > lower
        paired, changed_count = _count(mask), _count(mask & changed)
        records.append({"greater_than": lower, "at_most": upper, "jointly_available": paired,
                        "changed": changed_count, "changed_share": _share(changed_count, paired)})
        lower = upper
    return records


def _aggregation_sensitivity(variants):
    result = {}
    for policy in ("A", "B"):
        labels = [f"{policy}{number}" for number in range(1, 4)]
        result[policy] = {}
        for left, right in combinations(labels, 2):
            a, b = variants[left], variants[right]
            ratios = np.divide(a.max_length, a.min_length, out=np.zeros_like(a.min_length, dtype=float),
                               where=a.min_length > 0)
            if not np.array_equal(a.contributors, b.contributors):
                raise ValueError("F2 aggregation variants must use the same characteristic contributors")
            states = _feature_comparison(a.states, b.states, _FEATURE_NAMES)
            states["by_contributing_run_count"] = _bucket_comparison(a.states, b.states, a.contributors, (1, 2, 3, 5, 10))
            states["by_longest_to_shortest_ratio"] = _bucket_comparison(a.states, b.states, ratios, (1, 2, 4, 8, 16))
            changes = _feature_comparison(a.transitions, b.transitions, _TRANSITION_NAMES)
            for endpoint, index in (("origin", a.origin), ("destination", a.destination)):
                changes[f"by_{endpoint}_contributing_run_count"] = _bucket_comparison(
                    a.transitions, b.transitions, a.contributors[index], (1, 2, 3, 5, 10))
                changes[f"by_{endpoint}_longest_to_shortest_ratio"] = _bucket_comparison(
                    a.transitions, b.transitions, ratios[index], (1, 2, 4, 8, 16))
            result[policy][f"{left}_vs_{right}"] = {_STATE: states, _CHANGE: changes}
        agreements = {}
        for kind in (_STATE, _CHANGE):
            a, b, c = (getattr(variants[label], kind) for label in labels)
            jointly_available = np.isfinite(a) & np.isfinite(b) & np.isfinite(c)
            agreements[kind] = {"jointly_available": _count(jointly_available),
                                "all_three_equal": _count(jointly_available & (a == b) & (b == c)),
                                "weighted_methods_differ": _count(np.isfinite(b) & np.isfinite(c) & (b != c))}
        result[policy]["agreement"] = agreements
    return result


def _segmentation_sensitivity(variants):
    result = {}
    pace = np.array(["_inter_round_seconds__" in name for name in _FEATURE_NAMES], dtype=bool)
    for number in range(1, 4):
        a, b = variants[f"A{number}"], variants[f"B{number}"]
        for attribute in ("states", "transitions", "contributors", "min_length", "max_length", "transition_availability"):
            if not np.array_equal(getattr(a, attribute)[:, pace], getattr(b, attribute)[:, pace], equal_nan=True):
                raise ValueError(f"Game policies give different pace values or coverage in {attribute}")
        result[f"A{number}_vs_B{number}"] = {
            _STATE: _feature_comparison(a.states, b.states, _FEATURE_NAMES),
            _CHANGE: _feature_comparison(a.transitions, b.transitions, _TRANSITION_NAMES),
            "pace_identical": True,
        }
    return result


def analyze_variants(variants, run_rows, block_diagnostics):
    """Report finite yield independently from structural length and segmentation counts."""
    if set(variants) != set(VARIANTS):
        raise ValueError("The F2 comparison requires all six versions")
    first = variants["A1"]
    for matrix in variants.values():
        for name, keys in ((_STATE, ["player_id", "session_id"]), (_CHANGE, ["player_id", "transition_id"])):
            if not first.tables[name].select(keys).equals(matrix.tables[name].select(keys)):
                raise ValueError("F2 variant observation keys differ")
    structure = _structure(variants, _records(run_rows), _records(block_diagnostics))
    for funding, signal in GROUPS:
        if signal == "inter_round_seconds":
            channel = f"{funding}_{signal}"
            if structure["A"]["groups"][channel] != structure["B"]["groups"][channel]:
                raise ValueError(f"Game policies give different pace diagnostics for {funding}")
    segmentation = _segmentation_sensitivity(variants)
    return {
        "version": "f2-readiness-v1",
        "measurement": "Exact Float64 equality and finite paired values. Sample SD and linear quantiles "
                       "are computed within each characteristic; differences across unlike units are never pooled.",
        "comparisons": "Left-only means unavailable in the right representation. Right-only means "
                       "unavailable in the left. Joint denominators exclude nulls.",
        "structural_and_finite": structure,
        "aggregation_sensitivity": _aggregation_sensitivity(variants),
        "segmentation_sensitivity": segmentation,
        "pace_invariance": {"same_values_and_coverage_for_all_three_weights": True},
        "readiness": {label: _readiness(matrix, structure[label[0]]) for label, matrix in variants.items()},
    }
