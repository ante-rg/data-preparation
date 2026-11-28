"""Aggregate comparisons for separately published session F3 representations."""

from collections import Counter
from itertools import combinations

import numpy as np


PHASES = ("discovery", "application")
METRICS = {
    "states": ("presence", "count", "frequency"),
    "transitions": ("appearance", "disappearance", "count_change", "frequency_change"),
}


def distribution(values):
    finite = np.asarray(values, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    if not len(finite):
        return {"n": 0}
    values = np.quantile(finite, [0, .25, .5, .75, .95, 1])
    return {"n": len(finite), "mean": float(finite.mean()),
            **dict(zip(("min", "p25", "median", "p75", "p95", "max"), values.tolist(), strict=True))}


def _correlations(values):
    # Sufficient statistics for pairwise-complete Pearson correlation.
    valid = np.isfinite(values).astype(np.float64)
    numbers = np.nan_to_num(values)
    shared = valid.T @ valid
    sums = numbers.T @ valid
    squares = (numbers ** 2).T @ valid
    products = numbers.T @ numbers
    with np.errstate(divide="ignore", invalid="ignore"):
        variance = np.maximum(0, squares - sums ** 2 / shared)
        correlation = (products - sums * sums.T / shared) / np.sqrt(variance * variance.T)
    pairs = np.triu(shared >= 3, k=1) & np.isfinite(correlation)
    magnitudes = np.minimum(1, np.abs(correlation[pairs]))
    return {"absolute_pearson": distribution(magnitudes),
            "pairs_at_least_0_90": int((magnitudes >= .90).sum()),
            "minimum_shared_rows": 3}


def _metric(values):
    counts = np.isfinite(values).sum(axis=0)
    constant = sum(bool(count) and np.ptp(column[np.isfinite(column)]) == 0
                   for column, count in zip(values.T, counts, strict=True))
    return {"available": int(counts.sum()), "null": int(values.size - counts.sum()),
            "zero": int((values == 0).sum()), "constant_columns": int(constant),
            "all_null_columns": int((counts == 0).sum()), "distribution": distribution(values),
            "correlation": _correlations(values)}


def _column(table, name):
    return table[name].to_numpy(zero_copy_only=False)


def _predictors(table, vocabulary, metric):
    if not vocabulary:
        return np.empty((table.num_rows, 0), dtype=np.float64)
    return np.column_stack([_column(table, f"{row['id']}_{metric}") for row in vocabulary]).astype(np.float64)


def _token_counts(tokens, phases):
    grouped = {phase: Counter() for phase in (*PHASES, "all")}
    for phase, info in zip(phases, tokens, strict=True):
        for target in (grouped[phase], grouped["all"]):
            for key, value in info.items():
                target[key] = max(target[key], value) if key.endswith("_max") else target[key] + value
    return {phase: dict(counts) for phase, counts in grouped.items()}


def analyze_variant(tables, vocabulary, assignments, token_diagnostics, match_diagnostics, token_policy):
    reports, by_pattern = {}, {}
    for name, metrics in METRICS.items():
        table = tables[name]
        coverage = tables["state_coverage" if name == "states" else "transition_coverage"]
        players = np.array(table["player_id"].to_pylist())
        phases = np.array([assignments[key] for key in players])
        values = {metric: _predictors(table, vocabulary, metric) for metric in metrics}
        if name == "states":
            token_report = _token_counts(
                [token_diagnostics[key] for key in table["session_id"].to_pylist()], phases)
            matching = _token_counts(
                [match_diagnostics[key] for key in table["session_id"].to_pylist()], phases)
            if token_policy == "base":
                token_report = {phase: {key: val for key, val in report.items()
                                        if not key.startswith(("modifier/", "unavailable/"))}
                                for phase, report in token_report.items()}
            report_type = "state"
        else:
            report_type = "transition"
        for phase in (*PHASES, "all"):
            mask = np.ones(len(players), dtype=bool) if phase == "all" else phases == phase
            selected = {metric: array[mask] for metric, array in values.items()}
            reports.setdefault(phase, {})[name] = phase_report = {
                "rows": int(mask.sum()), "accounts": len(set(players[mask])),
                "metrics": {metric: _metric(array) for metric, array in selected.items()},
            }
            if name == "states":
                available_rows = np.isfinite(selected["count"]).any(axis=1)
                finance = _column(coverage, "financial_only")[mask].astype(bool)
                phase_report["sessions_without_scoreable_patterns"] = int((~available_rows).sum())
                phase_report["financial_only_sessions"] = int(finance.sum())
                phase_report["financial_only_scoreable"] = int((finance & available_rows).sum())
                for column in ("structural_starts", "evaluable_starts", "unresolved_starts"):
                    covered = _predictors(coverage, vocabulary, column)[mask]
                    phase_report[f"pattern_{column}_sum"] = int(covered.sum())
                    phase_report[f"financial_only_pattern_{column}_sum"] = int(covered[finance].sum())
            else:
                endpoints = {}
                for metric in ("presence", "count", "frequency", "count_lower_bound"):
                    bits = _predictors(coverage, vocabulary, f"{metric}_endpoints")[mask]
                    endpoints[metric] = {str(code): int((bits == code).sum()) for code in range(4)}
                phase_report["endpoint_bit_counts"] = endpoints
            for index, row in enumerate(vocabulary):
                details = {metric: distribution(array[:, index]) for metric, array in selected.items()}
                if name == "states":
                    presence = selected["presence"][:, index]
                    structural = _column(coverage, f"{row['id']}_structural_starts")[mask] > 0
                    opportunities = set(players[mask][structural])
                    confirmed = set(players[mask][presence == 1])
                    unresolved = set(players[mask][structural & np.isnan(presence)]) - confirmed
                    details["prevalence"] = {
                        "sessions_confirmed": int((presence == 1).sum()),
                        "sessions_evaluable": int(np.isfinite(presence).sum()),
                        "accounts_with_opportunity": len(opportunities),
                        "accounts_evaluable": len(opportunities - unresolved),
                        "accounts_confirmed": len(confirmed),
                    }
                else:
                    details["confirmed_appearances"] = int((selected["appearance"][:, index] == 1).sum())
                    details["confirmed_disappearances"] = int((selected["disappearance"][:, index] == 1).sum())
                by_pattern.setdefault(row["id"], {}).setdefault(phase, {})[report_type] = details
    return {"partitions": reports, "tokenization": token_report, "matching": matching, "patterns": by_pattern}


def vocabulary_summary(vocabulary):
    tokens = Counter(token for row in vocabulary for token in row["tokens"])
    return {
        "size": len(vocabulary),
        "category": dict(Counter(row["category"] for row in vocabulary)),
        "length": {str(n): count for n, count in Counter(len(row["tokens"]) for row in vocabulary).items()},
        "funding_positions": {funding: sum(count for token, count in tokens.items()
                                           if token.startswith("ROUND_") and token.endswith("_" + funding))
                              for funding in ("REAL", "BONUS", "MIXED")},
        "financial_positions": {token: count for token, count in tokens.items() if not token.startswith("ROUND_")},
        "modifier": dict(Counter(row["modifier"] for row in vocabulary if row["modifier"])),
        "discovery_account_support": distribution([row["support_accounts"] for row in vocabulary]),
    }


def overlaps(vocabularies):
    identities = {name: {(tuple(row["tokens"]), row["modifier_position"], row["modifier"]) for row in rows}
                  for name, rows in vocabularies.items()}
    results = []
    for left, right in combinations(identities, 2):
        intersection = len(identities[left] & identities[right])
        union = len(identities[left] | identities[right])
        results.append({"left": left, "right": right, "intersection": intersection, "union": union,
                        "jaccard": intersection / union if union else None})
    return results
