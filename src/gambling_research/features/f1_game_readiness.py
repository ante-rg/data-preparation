"""Describe the game-aware candidate and screen pairwise-complete predictor overlap."""

from collections import Counter
from itertools import combinations, product
from math import isfinite, sqrt

import numpy as np

from .f0_readiness import _distribution, _HIGH_CORRELATION, _MIN_PAIRED, _NEAR_IDENTICAL


_KEYS = {"states": "session_id", "transitions": "transition_id"}


def _columns(table, observation_key):
    return {name: table[name].to_pylist() for name in table.column_names
            if name not in {"player_id", observation_key}}


def _numeric(columns):
    return {
        name: np.asarray([np.nan if value is None else float(value) for value in values], dtype=np.float64)
        for name, values in columns.items()
    }


def _pair_statistics(left, right, exact_left, exact_right):
    mask = np.isfinite(left) & np.isfinite(right)
    paired = int(mask.sum())
    if paired < _MIN_PAIRED:
        return paired, "insufficient_pairs", None
    x, y = left[mask], right[mask]
    x_scaled = x / (float(np.max(np.abs(x))) or 1.0)
    y_scaled = y / (float(np.max(np.abs(y))) or 1.0)
    if np.ptp(x_scaled) == 0 or np.ptp(y_scaled) == 0:
        return paired, "constant_endpoint", None
    x_centered = x_scaled - x_scaled.mean()
    y_centered = y_scaled - y_scaled.mean()
    x_norm = sqrt(float(np.dot(x_centered, x_centered)))
    y_norm = sqrt(float(np.dot(y_centered, y_centered)))
    if x_norm == 0 or y_norm == 0:
        return paired, "constant_endpoint", None

    correlation = float(np.dot(x_centered / x_norm, y_centered / y_norm))
    if not isfinite(correlation):
        raise ValueError("Pairwise feature correlation must be finite")
    correlation = min(1.0, max(-1.0, correlation))
    equal_as_float = x == y
    equal_indices = np.flatnonzero(mask)[equal_as_float]
    equal_count = sum(exact_left[i] == exact_right[i] for i in equal_indices)
    equality = equal_count / paired
    measurement = {
        "pearson_r": correlation, "equal_fraction": equality,
        "high_abs_correlation": abs(correlation) >= _HIGH_CORRELATION,
        "near_identical": equality >= _NEAR_IDENTICAL,
    }
    return paired, "evaluable", measurement


def _record(paired, status, result, left, right):
    return {"left": left, "right": right, "paired_finite_rows": paired, "status": status} | (
        result or {"pearson_r": None, "equal_fraction": None, "high_abs_correlation": False, "near_identical": False}
    )


def _pair_screen(columns, refs, vectors, ref_vectors, pairs, *, preserved=()):
    statuses, denominators = Counter(), Counter()
    control_statuses, control_denominators = Counter(), Counter()
    flagged, added_vs_control = [], []
    for left, right in pairs:
        paired, status, result = _pair_statistics(vectors[left], ref_vectors[right], columns[left], refs[right])
        statuses[status] += 1
        denominators[paired] += 1
        material = result is not None and (result["high_abs_correlation"] or result["near_identical"])
        if material:
            flagged.append(_record(paired, status, result, left, right))
        if (left in preserved) != (right in preserved):
            added, control = (right, left) if left in preserved else (left, right)
            added_vs_control.append(_record(paired, status, result, added, control))
            control_statuses[status] += 1
            control_denominators[paired] += 1
    screen = {
        "pair_count": sum(statuses.values()),
        "calculation_status_counts": dict(statuses),
        "finite_pair_count_distribution": {str(size): number for size, number in sorted(denominators.items())},
        "flagged": flagged,
    }
    if preserved:
        screen["added_vs_original_f1"] = {
            "pair_count": len(added_vs_control),
            "calculation_status_counts": dict(control_statuses),
            "finite_pair_count_distribution": {str(size): number for size, number in sorted(control_denominators.items())},
            "pairs": added_vs_control,
        }
    return screen


def _describe(columns):
    features = {name: _distribution(values) for name, values in columns.items()}
    return {
        "matrix": {
            "feature_count": len(features),
            "available_cells": sum(item["available"] for item in features.values()),
            "null_cells": sum(item["null"] for item in features.values()),
            "zero_cells": sum(item["zero"] for item in features.values()),
            "nonfinite_cells": sum(item["nonfinite"] for item in features.values()),
            "constant_columns": [name for name, item in features.items() if item["constant"]],
            "all_null_columns": [name for name, item in features.items() if item["available"] == 0],
        },
        "features": features,
    }


def _verify_comparators(candidate, control, f0, key):
    for table in (control, f0):
        if any(not candidate[name].equals(table[name]) for name in ("player_id", key)):
            raise ValueError("Readiness requires identical ordered common observation keys")
    control_features = [name for name in control.column_names if name not in {"player_id", key}]
    for name in control_features:
        if (name not in candidate.column_names
                or candidate.schema.field(name) != control.schema.field(name)
                or not candidate[name].equals(control[name])):
            raise ValueError(f"Candidate does not exactly preserve original F1 predictor {name}")
    return frozenset(control_features)


def readiness(tables, control_tables, f0_tables):
    """Check exact F1 retention and summarize serialized, aligned predictor values."""
    summary = {
        "version": "f1-game-aware-readiness-v1",
        "scope": "Locked Training pilot, all aligned common keys.",
        "measurements": (
            "Distributions use published values. Nulls, exact zeros, constants and all-null columns are recorded. "
            "Correlations use jointly finite rows, with no imputation. Equal fractions use exact equality "
            "of the published numerical values. Highly correlated or near-identical pairs are exploratory "
            "overlap flags. Shared observation rows and response windows can be statistically dependent."
        ),
        "minimum_finite_pairs": _MIN_PAIRED,
        "minimum_abs_pearson": _HIGH_CORRELATION,
        "minimum_equal_fraction": _NEAR_IDENTICAL,
    }
    for name, key in _KEYS.items():
        candidate, original, f0 = tables[name], control_tables[name], f0_tables[name]
        preserved = _verify_comparators(candidate, original, f0, key)
        columns, f0_columns = _columns(candidate, key), _columns(f0, key)
        vectors, f0_vectors = _numeric(columns), _numeric(f0_columns)
        retained = {field: values for field, values in columns.items() if field in preserved}
        added = {field: values for field, values in columns.items() if field not in preserved}
        within = _pair_screen(
            columns, columns, vectors, vectors, combinations(columns, 2), preserved=preserved
        )
        correlations = within.pop("added_vs_original_f1")
        summary[name] = {
            "rows": candidate.num_rows,
            "exact_original_f1_parity": {"columns": len(preserved), "cells": len(preserved) * candidate.num_rows},
            "candidate": _describe(columns),
            "original": _describe(retained),
            "added": _describe(added),
            "within_candidate_redundancy": within,
            "added_vs_original_f1": correlations,
            "candidate_vs_f0": _pair_screen(
                columns, f0_columns, vectors, f0_vectors, product(columns, f0_columns)
            ),
        }
    return summary
