"""Aggregate matched, descriptive comparisons for the game-aware F1 candidate."""

from collections import defaultdict
from math import fsum

from gambling_research.features.f0_readiness import _distribution
from gambling_research.features.f1_game_history import PERSISTENCE_WINDOWS
from gambling_research.features.f1_game_pairs import ADJACENT_COVERAGE
from gambling_research.features.f1_game_responses import (
    LINK_FINANCIAL_COVERAGE, STATE_RESPONSE_COVERAGE, STATE_RESPONSE_FEATURES,
)
from gambling_research.features.f1_inputs import FUNDINGS


def weighted(rows, value, exposure):
    """Report pooled and equal-account means over the same eligible observations."""
    accounts = defaultdict(list)
    for row in rows:
        measurement, weight = row[value], exposure(row)
        if measurement is not None and weight:
            accounts[row["player_id"]].append((measurement, weight))
    account_results = [
        (fsum(value * count for value, count in items), sum(count for _, count in items))
        for items in accounts.values()
    ]
    denominator = sum(weight for _, weight in account_results)
    return {
        "observations": denominator,
        "accounts": len(account_results),
        "event_weighted": fsum(total for total, _ in account_results) / denominator if denominator else None,
        "equal_account_weighted": (fsum(total / weight for total, weight in account_results) / len(account_results)
                                   if account_results else None),
    }


def _rate(rows, numerator, denominator):
    selected = []
    successes = 0
    for row in rows:
        n = denominator(row)
        if n:
            count = row[numerator] if isinstance(numerator, str) else numerator(row)
            successes += count
            selected.append({"player_id": row["player_id"], "value": count / n, "n": n})
    result = weighted(selected, "value", lambda row: row["n"])
    result["event_weighted"] = successes / result["observations"] if selected else None
    return result


def adjacency(rows):
    strata = {}
    collected = defaultdict(int)
    switched = set()
    accounts = set()
    for funding in FUNDINGS:
        root = f"{funding}_game_adjacent_"
        if not rows or root + "cross_game_pairs" not in rows[0]:
            continue
        strata[funding] = groups = {}
        collected["block_starts_without_predecessor"] += sum(row[root + "no_predecessor"] for row in rows)
        for relation in ("same_game", "cross_game"):
            prefix = root + relation + "_"
            totals = {key: sum(row[prefix + key] for row in rows)
                      for key in ("pairs", "increases", "decreases", "unchanged", "stake_unavailable",
                                  "eur_available", "relative_available")}
            summary = {"counts": totals}
            groups[relation] = summary
            collected["compatible_adjacent_pairs"] += totals["pairs"]
            def observed(row):
                return row[prefix + "pairs"] - row[prefix + "stake_unavailable"]

            summary["directions"] = {key: _rate(rows, prefix + key, observed)
                                     for key in ("increases", "decreases", "unchanged")}
            summary["directions"]["any_change"] = _rate(
                rows, lambda row: row[prefix + "increases"] + row[prefix + "decreases"], observed,
            )
            for suffix, count in (("mean_delta_eur", "eur_available"),
                                  ("mean_relative_delta", "relative_available")):
                summary[suffix] = weighted(rows, prefix + suffix, lambda row: row[prefix + count])
            if relation == "same_game":
                continue
            collected["game_switches"] += totals["pairs"]
            switched.update(row["session_id"] for row in rows if row[prefix + "pairs"])
            accounts.update(row["player_id"] for row in rows if row[prefix + "pairs"])
            summary["thresholds"] = rules = {}
            for policy in ("primary", "sensitivity"):
                base = prefix + policy + "_"
                statuses = ("both", "absolute_only", "relative_only", "neither", "unavailable")
                details = {suffix.removeprefix(base): sum(row[suffix] for row in rows)
                           for suffix in ADJACENT_COVERAGE if suffix.startswith(base)}
                def available(row):
                    return row[prefix + "pairs"] - row[base + "unavailable"]

                classified = [name for name in details if any(
                    name == status or name.startswith(status + "_")
                    for status in statuses if status != "unavailable"
                )]
                rules[policy] = {
                    "counts": details,
                    "joint_classification": {name: _rate(rows, base + name, available) for name in classified},
                    "unavailable": _rate(rows, base + "unavailable", lambda row: row[prefix + "pairs"]),
                    "absolute_pass": _rate(rows, base + "absolute_pass", lambda row: row[prefix + "eur_available"]),
                    "relative_pass": _rate(rows, base + "relative_pass", lambda row: row[prefix + "relative_available"]),
                }
                collected[f"{policy}_switches"] += details["both"]
    totals = {name: collected[name] for name in (
        "block_starts_without_predecessor", "compatible_adjacent_pairs", "game_switches",
        "primary_switches", "sensitivity_switches",
    )}
    return {"total": totals | {"sessions_with_switch": len(switched), "accounts_with_switch": len(accounts)},
            "funding": strata}


def _scope_metrics(rows, prefix, definitions):
    counts, samples, weighted_means = {}, {}, {}
    if not rows:
        return {"counts": counts, "distributions": samples, "event_weighted_means": weighted_means}
    for name, spec in definitions.items():
        if not name.startswith(prefix):
            continue
        key = name.removeprefix(prefix)
        values = [row[name] for row in rows]
        observed = [value for value in values if value is not None]
        if spec["type"] in {"int64", "bool"}:
            counts[key] = {"sum": sum(observed), "observations_available": len(observed),
                           "positive_rows": sum(value > 0 for value in observed),
                           "positive_accounts": len({row["player_id"] for row in rows
                                                     if row[name] is not None and row[name] > 0})}
        else:
            samples[key] = _distribution(values)
            count_name = spec.get("denominator")
            if count_name in definitions:
                weighted_means[key] = weighted(rows, name, lambda row: row[count_name])
    return {"counts": counts, "distributions": samples, "event_weighted_means": weighted_means}


def trigger_and_financial(states, transitions):
    state_definitions = STATE_RESPONSE_COVERAGE | STATE_RESPONSE_FEATURES
    triggers = {kind: {funding: _scope_metrics(states, f"{funding}_game_{kind}_", state_definitions)
                       for funding in FUNDINGS} for kind in ("loss", "win")}
    finance = {
        scope: {kind: {funding: _scope_metrics(rows, f"{funding}_game_{scope}_{kind}_", definitions)
                       for funding in FUNDINGS} for kind in ("deposit", "bonus_credit")}
        for scope, rows, definitions in (("within", states, STATE_RESPONSE_COVERAGE),
                                          ("cross", transitions, LINK_FINANCIAL_COVERAGE))
    }
    return triggers, finance


def historical(rows):
    result = {}
    scopes = ("adjacent_switch", "within_deposit", "within_bonus_credit", "cross_deposit", "cross_bonus_credit")
    for scope in scopes:
        funding_results = {}
        for funding in FUNDINGS:
            selected = [row for row in rows if row["scope"] == scope and row["funding"] == funding]
            reference = [row for row in selected if row["prior_reference_available"]]
            qualifying = [row for row in reference if row["primary_status"] == "both"]
            funding_results[funding] = {
                "comparisons": len(selected), "accounts": len({row["player_id"] for row in selected}),
                "prior_reference_available": len(reference),
                "first_observed_game_visit": sum(row["first_observed_game_visit"] for row in selected),
                "no_prior_same_funding": sum(row["prior_count"] == 0 for row in selected),
                "prior_1_to_19": sum(0 < row["prior_count"] < 20 for row in selected),
                "positive_reference_relative_available": sum(row["relative_to_prior_median"] is not None
                                                             for row in reference),
                "inside_prior_iqr": sum(row["inside_prior_iqr"] for row in reference),
                "above_prior_p95": sum(row["above_prior_p95"] for row in reference),
                "primary_with_reference": len(qualifying),
                "primary_inside_prior_iqr": sum(row["inside_prior_iqr"] for row in qualifying),
                "primary_above_prior_p95": sum(row["above_prior_p95"] for row in qualifying),
                "current_reference_deviation_eur": _distribution([row["delta_from_prior_median_eur"]
                                                                  for row in selected]),
                "persistence": {},
            }
            for width in PERSISTENCE_WINDOWS:
                prefix = f"rounds_{width}_"
                complete = [row for row in selected if row[prefix + "complete"]]
                referenced = [row for row in complete if row["prior_reference_available"]]
                funding_results[funding]["persistence"][str(width)] = {
                    "complete": len(complete), "incomplete": len(selected) - len(complete),
                    "complete_with_frozen_reference": len(referenced),
                    "inside_prior_iqr": sum(row[prefix + "inside_prior_iqr"] for row in referenced),
                    "above_prior_p95": sum(row[prefix + "above_prior_p95"] for row in referenced),
                    "delta_from_origin_eur": _distribution([row[prefix + "delta_from_origin_eur"] for row in complete]),
                    "delta_from_prior_median_eur": _distribution([row[prefix + "delta_from_prior_median_eur"]
                                                                  for row in complete]),
                    "first_round_delta_from_origin_eur_on_same_population": _distribution([
                        row["rounds_1_delta_from_origin_eur"] for row in complete]),
                    "first_round_delta_from_prior_median_eur_on_same_population": _distribution([
                        row["rounds_1_delta_from_prior_median_eur"] for row in complete]),
                }
        result[scope] = funding_results
    return result
