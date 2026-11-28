"""Quantile calibration, three-valued scoring and chronological references."""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from math import lcm
import operator

import numpy as np
import pandas as pd


QUANTILES = (1, 5, 10, 25, 50, 75, 90, 95, 99)
TAILS = {"upper": (50, 75, 90, 95, 99), "lower": (1, 5, 10, 25, 50)}
COMPARISONS = {">": operator.gt, ">=": operator.ge, "<": operator.lt,
               "<=": operator.le, "==": operator.eq}
WEIGHTS = ("observation", "account")
MIN_CALIBRATION_ACCOUNTS = 10
ALGORITHM = {
    "observation": "Linear empirical quantile at h=(n-1)*p, interpolating adjacent sorted values.",
    "account": "Left inverse empirical CDF. Each contributing account has total weight one "
               "within the conditioning slice; rows within account divide it equally. "
               "Inclusive cumulative mass comparison uses exact integer arithmetic. Tied values share the same cutoff.",
    "quantiles_percent": list(QUANTILES),
    "strict_inclusive": "Both operators are tested at each population cutoff. Inclusive upper-tail zero "
                        "is omitted so an observed zero cannot be elevated. Lower-tail zero remains meaningful "
                        "for descriptors such as game-set Jaccard.",
    "stability_screen": "Exploratory flags: fewer than ten contributing accounts, fewer than eight "
                        "usable subsamples, fewer than two unique values, or full-discovery prevalence "
                        "range over the ten refits above ten percentage points. These flags do not select candidates.",
    "conditioning": "All finite, nonzero, strictly positive and strictly negative are described independently. "
                    "Only the declared slice fits each marker's thresholds. Scoring uses all eligible finite rows."
}


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def digest(value):
    return sha256(json_bytes(value)).hexdigest()


def existential(confirmed, resolved, opportunity):
    """A confirmed positive suffices. Absence requires opportunity and resolved exclusions."""
    if confirmed:
        return 1
    if resolved and opportunity:
        return 0
    return None


def relative_change(current, reference):
    return (current - reference) / reference if pd.notna(current) and pd.notna(reference) and reference > 0 else np.nan


@dataclass
class Sample:
    values: np.ndarray
    players: np.ndarray

    @classmethod
    def from_series(cls, series):
        return cls(series.to_numpy(dtype=float, na_value=np.nan),
                   series.index.get_level_values("player_id").to_numpy())

    def take(self, mask):
        return Sample(self.values[mask], self.players[mask])

    def accounts(self, identifiers):
        return self.take(np.isin(self.players, list(identifiers)))

    def conditioning(self, name):
        finite = np.isfinite(self.values)
        return self.take({
            "all": finite, "nonzero": finite & (self.values != 0),
            "positive": finite & (self.values > 0), "negative": finite & (self.values < 0),
        }[name])


def quantiles(sample, levels=QUANTILES):
    """Calculate both weighting estimators on a finite, already-conditioned sample."""
    if not len(sample.values):
        return {method: {str(q): None for q in levels} for method in WEIGHTS}
    order = np.argsort(sample.values, kind="stable")
    ordered = sample.values[order]
    observed = np.quantile(ordered, np.array(levels) / 100, method="linear")
    counts = Counter(sample.players)
    mass = lcm(*set(counts.values()))
    account_weights = {player: mass // count for player, count in counts.items()}
    targets = [(mass * len(counts) * q + 99) // 100 for q in levels]
    weighted = []
    cumulative = 0
    for position in order:
        cumulative += account_weights[sample.players[position]]
        while len(weighted) < len(targets) and cumulative >= targets[len(weighted)]:
            weighted.append(float(sample.values[position]))
        if len(weighted) == len(targets):
            break
    return {"observation": dict(zip(map(str, levels), map(float, observed), strict=True)),
            "account": dict(zip(map(str, levels), weighted, strict=True))}


def structure(sample):
    finite = np.isfinite(sample.values)
    values = sample.values[finite]
    unique = int(len(np.unique(values)))
    return {
        "total": len(sample.values), "finite": len(values), "zeros": int(np.count_nonzero(values == 0)),
        "positive": int(np.count_nonzero(values > 0)), "negative": int(np.count_nonzero(values < 0)),
        "unique_finite": unique, "null": int(np.count_nonzero(~finite)), "constant": unique == 1,
        "all_null": unique == 0, "contributing_accounts": len(set(sample.players[finite])),
        "represented_accounts": len(set(sample.players)),
    }


def distributions(sample):
    result = {"structure": structure(sample), "slices": {}}
    for name in ("all", "nonzero", "positive", "negative"):
        subset = sample.conditioning(name)
        result["slices"][name] = {"observations": len(subset.values), "accounts": len(set(subset.players)),
                                  "quantiles": quantiles(subset)}
    return result


def evaluate(values, rule):
    result = np.full(len(values), -1, dtype=np.int8)
    valid = np.isfinite(values)
    if rule["threshold"] is not None:
        result[valid] = COMPARISONS[rule["operator"]](values[valid], rule["threshold"])
    return result


def rates(values, players):
    resolved = values >= 0
    positives = values == 1
    negatives = values == 0
    n = int(np.count_nonzero(resolved))
    p = int(np.count_nonzero(positives))
    missing = ~resolved
    resolved_players = players[resolved]
    account_values = Counter(resolved_players)
    positive_accounts = Counter(players[positives])
    return {
        "total": len(values), "positive": p, "negative": n - p, "unresolved": len(values) - n,
        "evaluable": n, "evaluability": n / len(values) if len(values) else None,
        "positive_prevalence": p / n if n else None, "negative_prevalence": (n - p) / n if n else None,
        "equal_account_positive_prevalence": (
            sum(positive_accounts[key] / count for key, count in account_values.items()) / len(account_values)
            if account_values else None
        ),
        "accounts": len(set(players)), "evaluable_accounts": len(account_values),
        "positive_accounts": len(positive_accounts), "negative_accounts": len(set(players[negatives])),
        "unresolved_accounts": len(set(players[missing])),
    }


def threshold_rates(sample, rule):
    return rates(evaluate(sample.values, rule), sample.players)


def candidate_rules(definition, full_distribution):
    ident = definition["marker_id"]
    rules = [dict(rule, candidate_id=f"{ident}/rule-{i:02d}")
             for i, rule in enumerate(definition.get("fixed", ()), 1)]
    direction = definition["direction"]
    if direction == "binary" and not rules:
        rules.append({"candidate_id": f"{ident}/presence", "threshold": 1, "operator": "==", "class": "fixed"})
    if definition.get("calibrate"):
        slice_name = definition.get("conditioning", "all")
        methods = full_distribution["slices"][slice_name]["quantiles"]
        strict, inclusive = (">", ">=") if direction == "upper" else ("<", "<=")
        for weight in WEIGHTS:
            for level in TAILS[direction]:
                threshold = methods[weight][str(level)]
                for operator_name, comparison in (("strict", strict), ("inclusive", inclusive)):
                    if threshold == 0 and comparison == ">=":
                        continue
                    rules.append({
                        "candidate_id": f"{ident}/{slice_name}-{weight}-p{level:02d}-{operator_name}",
                        "threshold": threshold, "operator": comparison, "class": "population",
                        "conditioning": slice_name, "weighting": weight, "percentile": level,
                    })
    return rules


def stability(sample, subsets, rule, full):
    subset_results = []
    for replicate, (subset, subset_dist) in enumerate(subsets, 1):
        q = subset_dist["quantiles"][rule["weighting"]][str(rule["percentile"])]
        # The same zero-elevation exclusion applies when a subsample's quantile is zero.
        usable = q is not None and not (q == 0 and rule["operator"] == ">=")
        test_rule = rule | {"threshold": q if usable else None}
        subset_results.append({
            "replicate": replicate, "threshold": q, "usable": usable,
            "fit_observations": subset_dist["observations"], "fit_accounts": subset_dist["accounts"],
            "subsample": threshold_rates(subset, test_rule),
            "full_discovery": threshold_rates(sample, test_rule),
            "fixed_rule_subsample_evaluability": threshold_rates(subset, rule)["evaluability"],
        })
    good = [row for row in subset_results if row["usable"]]
    thresholds = [row["threshold"] for row in good]
    prevalences = [row["full_discovery"]["positive_prevalence"] for row in good]
    fixed_coverage = [row["fixed_rule_subsample_evaluability"] for row in subset_results
                      if row["fixed_rule_subsample_evaluability"] is not None]
    span = max(prevalences) - min(prevalences) if prevalences else None
    flags = []
    if full["slices"][rule["conditioning"]]["accounts"] < MIN_CALIBRATION_ACCOUNTS:
        flags.append("fewer_than_ten_calibration_accounts")
    if len(good) < 8:
        flags.append("fewer_than_eight_usable_subsamples")
    if structure(sample.conditioning(rule["conditioning"]))["unique_finite"] < 2:
        flags.append("fewer_than_two_distinct_calibration_values")
    if span is not None and span > 0.10:
        flags.append("prevalence_range_above_ten_percentage_points")
    return {
        "full_discovery_threshold": rule["threshold"], "usable_subsamples": len(good),
        "threshold_range": [min(thresholds), max(thresholds)] if thresholds else None,
        "threshold_sd": float(np.std(thresholds, ddof=1)) if len(thresholds) > 1 else None,
        "full_discovery_prevalence_range": [min(prevalences), max(prevalences)] if prevalences else None,
        "fixed_rule_evaluability_range": [min(fixed_coverage), max(fixed_coverage)] if fixed_coverage else None,
        "flags": flags, "replicates": subset_results,
    }


def pair_metrics(left, right):
    valid = (left >= 0) & (right >= 0)
    left, right = left[valid], right[valid]
    n = len(left)
    both = int(np.count_nonzero((left == 1) & (right == 1)))
    a, b = int(np.count_nonzero(left)), int(np.count_nonzero(right))
    neither = n - a - b + both
    union = a + b - both
    denominator = (a * b * (n - a) * (n - b)) ** 0.5
    return {
        "jointly_evaluable": n, "left_positive": a, "right_positive": b, "both_positive": both,
        "left_only_positive": a - both, "right_only_positive": b - both, "both_negative": neither,
        "joint_positive_prevalence": both / n if n else None,
        "positive_jaccard": both / union if union else None,
        "binary_agreement": (both + neither) / n if n else None,
        "phi": (n * both - a * b) / denominator if denominator else None,
        "identical_on_common_support": bool(n and a == b == both),
    }


def chronological_references(values, sessions, minima=(5, 10, 20)):
    """Retrospective expanding medians from completed, strictly earlier source-ordered sessions."""
    if not values.index.equals(sessions.index) or not values.index.is_unique:
        raise ValueError("Personal reference requires exact ordered common session keys")
    first = sessions["first_event_position"]
    last = sessions["last_event_position"]
    if first.isna().any() or last.isna().any() or (first > last).any():
        raise ValueError("Personal reference requires valid source positions")
    results = pd.DataFrame(index=values.index, columns=[
        "prior_count", "median", "delta", "relative", *(f"recent_{n}_median_difference" for n in minima)
    ], dtype=float)
    for _, group in sessions.groupby(level="player_id", sort=False):
        ordered = group.sort_values("first_event_position", kind="stable")
        prior = []
        previous_last = -1
        for key, row in ordered.iterrows():
            if row["first_event_position"] <= previous_last:
                raise ValueError("Personal reference sessions overlap in accepted source order")
            previous_last = row["last_event_position"]
            current = values.at[key]
            results.at[key, "prior_count"] = len(prior)
            if not pd.notna(current) or not np.isfinite(float(current)):
                continue
            current = float(current)
            if prior:
                ref = float(np.median(prior))
                results.loc[key, ["median", "delta", "relative"]] = (
                    ref, current - ref, relative_change(current, ref))
                for minimum in minima:
                    if len(prior) >= minimum:
                        results.at[key, f"recent_{minimum}_median_difference"] = float(np.median(prior[-minimum:])) - ref
            prior.append(current)
    return results


def personal_candidates(definition, values, sessions):
    reference = chronological_references(values, sessions)
    for minimum in (5, 10, 20):
        enough = reference["prior_count"] >= minimum
        for unit, column in ((definition["units"], "delta"), ("fraction", "relative")):
            result = reference[column].where(enough)
            prefix = definition["marker_id"].replace(".state.", ".history.")
            rule_class = "absolute" if column == "delta" else "relative"
            yield (definition | {
                "marker_id": f"{prefix}.prior{minimum}.{rule_class}", "scope": "history",
                "concept_id": "PERSONAL_" + definition["concept_id"],
                "key_columns": ["player_id", "session_id"], "direction": "upper", "units": unit,
                "calibrate": False, "fixed": [{"threshold": 0, "operator": ">", "class": "personal"}],
                "formula": "Current eligible session descriptor minus median of all strictly earlier eligible "
                           "sessions of this account" + (", divided by that positive median." if column == "relative" else "."),
                "opportunity": "Eligible current session and preceding eligible sessions under the same representation.",
                "minimum_evidence": f"Current finite descriptor and at least {minimum} prior eligible sessions"
                                    + (" with a strictly positive prior median." if column == "relative" else "."),
                "positive_rule": "Strictly positive deviation from the paired earlier median.",
                "negative_rule": "Available comparison and equal to or below the earlier median.",
                "null_conditions": "Ineligible current descriptor, insufficient history, or nonpositive relative denominator.",
                "historical_dependency": "Strictly earlier completed sessions ordered by source position. "
                                         "Same descriptor, funding, unit and frozen representation.",
                "availability": "After the current retrospective session descriptor is measurable. "
                                "Provider as-of availability remains unverified.",
                "limitations": "Recorded account history can be left-truncated. Prior behavior supplies a comparison.",
                "disposition": "Multiple viable candidates",
                "owner_decision": "Choose minimum history support and whether to carry an absolute or relative "
                                  "personal deviation into Phase B.",
                "null_reasons": {"insufficient_historical_reference": ~enough,
                                 "missing_current_descriptor": values.isna(),
                                 **({"unavailable_denominator": enough & reference["median"].le(0)}
                                    if column == "relative" else {})},
                "support_evidence": {"prior_eligible_sessions": reference["prior_count"],
                                     "prior_median": reference["median"].where(enough),
                                     "recent_median_minus_expanding_median":
                                         reference[f"recent_{minimum}_median_difference"]},
            }, result)
