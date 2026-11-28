"""Aggregate Training-only diagnostics for the published F1 representation."""

from collections import Counter, defaultdict
from fractions import Fraction
from math import fsum

from .f0_readiness import _distribution, _redundancy
from .f1_inputs import FUNDINGS, SECOND_NS


_PERCENTILES = ((25, "p25"), (50, "median"), (75, "p75"), (90, "p90"), (95, "p95"), (99, "p99"))
_CANDIDATES = ("max_observed_loss_run", "max_gross_payout_to_stake_multiple", "mean_loss_to_",
               "mean_prepost_stake_change", "mean_prepost_intensity_change")


def _equal_group_distribution(values, group_ids):
    observed = [(float(value), group) for value, group in zip(values, group_ids, strict=True) if value is not None]
    if not observed:
        return {"available": 0, "groups": 0, "mean": None} | dict.fromkeys(name for _, name in _PERCENTILES)
    group_counts = Counter(group for _, group in observed)
    total_weight = len(group_counts)
    expected = {name: Fraction(percent * total_weight, 100) for percent, name in _PERCENTILES}
    ordered = sorted(observed, key=lambda pair: pair[0])
    quantiles = {}
    cumulative = Fraction(0)
    for value, group in ordered:
        cumulative += Fraction(1, group_counts[group])
        for name, threshold in expected.items():
            if name not in quantiles and cumulative >= threshold:
                quantiles[name] = value
        if len(quantiles) == len(expected):
            break
    mean = fsum(value / group_counts[group] / total_weight for value, group in observed)
    return {"available": len(observed), "groups": total_weight, "mean": mean} | quantiles


def _scope_prevalence(values, opportunities, accounts):
    available = positive = opportunities_count = association_count = 0
    observed_accounts = set()
    opportunities_by_account = Counter()
    positives_by_account = Counter()
    for value, opportunity, account in zip(values, opportunities, accounts, strict=True):
        if value is not None:
            available += 1
            observed_accounts.add(account)
            association_count += value
            positive += value > 0
        if opportunity:
            opportunities_count += 1
            opportunities_by_account[account] += 1
            positives_by_account[account] += value is not None and value > 0
    return {
        "association_events": association_count, "positive_rows": positive,
        "positive_accounts": sum(value > 0 for value in positives_by_account.values()),
        "available_rows": available, "available_accounts": len(observed_accounts),
        "opportunity_rows": opportunities_count, "opportunity_accounts": len(opportunities_by_account),
        "opportunity_weighted_positive_share": positive / opportunities_count if opportunities_count else None,
        "equal_account_positive_share": (
            fsum(positives_by_account[key] / count for key, count in opportunities_by_account.items())
            / len(opportunities_by_account) if opportunities_by_account else None),
    }


def _relation_elapsed(samples):
    grouped = defaultdict(list)
    for scope, player, key, funding, kind, delay_ns, followup_ns in samples:
        grouped[scope, kind, funding].append((player, key, delay_ns, followup_ns))
    result = {}
    for scope in ("within", "cross"):
        for kind in ("deposit", "bonus_credit"):
            for funding in FUNDINGS:
                records = grouped[scope, kind, funding]
                accounts = [player for player, *_ in records]
                keys = [key for _, key, *_ in records]
                result[f"{scope}_{kind}_{funding}"] = {
                    "association_events": len(records),
                    "events_with_compatible_gaming": sum(followup is not None for *_, followup in records),
                }
                for index, name in ((2, "loss_to_event_seconds"), (3, "event_to_compatible_round_seconds")):
                    values = [row[index] / SECOND_NS if row[index] is not None else None for row in records]
                    result[f"{scope}_{kind}_{funding}"][name] = {
                        "event_weighted": _distribution(values),
                        "equal_observation_weighted": _equal_group_distribution(values, keys),
                        "equal_account_weighted": _equal_group_distribution(values, accounts),
                    }
    return result


def analyze_f1(tables, state_fields, transition_fields, samples):
    """Describe columns, financial event timing and opportunity coverage without exporting IDs."""
    predictors = {"states": state_fields, "transitions": transition_fields}
    summaries, weighted, redundancy, columns, players = {}, {}, {}, {}, {}
    invalid = Counter()
    diagnostics = {}
    for name, key in (("state_coverage", "session_id"), ("transition_coverage", "transition_id")):
        rows = tables[name]
        diagnostics[name] = {}
        for column in rows.column_names:
            if column in {"player_id", key}:
                continue
            observed = rows[column].to_pylist()
            sample = next((value for value in observed if value is not None), None)
            if isinstance(sample, list):
                counts = Counter(value for items in observed if items for value in items)
                diagnostics[name][column] = dict(counts)
                if "invalid" in column and "numeric_features" in column:
                    invalid.update(counts)
            elif isinstance(sample, str):
                diagnostics[name][column] = dict(Counter(value for value in observed if value is not None))
            else:
                diagnostics[name][column] = _distribution(observed)

    for table, fields in predictors.items():
        players[table] = tables[table]["player_id"].to_pylist()
        columns[table] = {name: tables[table][name].to_pylist() for name in fields}
        summaries[table] = {
            name: _distribution(values) | {"funding": fields[name].get("funding"), "invalid_calculations": invalid[name]}
            for name, values in columns[table].items()
        }
        weighted[table] = {
            name: {"equal_observation_weighted": _equal_group_distribution(values, range(len(values))),
                   "equal_account_weighted": _equal_group_distribution(values, players[table])}
            for name, values in columns[table].items() if any(term in name for term in _CANDIDATES)
        }
        redundancy[table] = _redundancy(columns[table])

    relation_prevalence = {}
    for funding in FUNDINGS:
        for kind, name in (("deposit", "loss_deposit_links"), ("bonus_credit", "bonus_credit_after_loss_count")):
            within = columns["states"][f"{funding}_{name}"]
            opportunity = [value > 0 for value in columns["states"][f"{funding}_loss_runs"]]
            relation_prevalence[f"within_{kind}_{funding}"] = _scope_prevalence(within, opportunity, players["states"])
            cross = columns["transitions"][f"{funding}_cross_{kind}_after_loss_count"]
            relation_prevalence[f"cross_{kind}_{funding}"] = _scope_prevalence(
                cross, [value is not None for value in cross], players["transitions"])

    elapsed = _relation_elapsed(samples)
    if any(elapsed[key]["association_events"] != row["association_events"] for key, row in relation_prevalence.items()):
        raise ValueError("F1 event-level timing and relation counts disagree")
    return {
        "version": "f1-readiness-v1", "scope": "bounded locked Training pilot",
        "measurement": "Published values for feature summaries. Elapsed event timing uses accepted unrounded UTC nanoseconds.",
        "weighting": "Finite observations only. Empirical weighted quantiles use first cumulative mass at each percentile. "
                     "Within each group, evaluable values share unit weight. Positive shares use declared opportunities.",
        "states": summaries["states"], "transitions": summaries["transitions"], "diagnostics": diagnostics,
        "candidate_distributions": weighted, "relation_prevalence": relation_prevalence, "relation_elapsed": elapsed,
        "response_opportunities": {
            funding: {kind: {suffix: sum(columns["states"][f"{funding}_{kind}_{suffix}"])
                             for suffix in ("triggers", "complete", "truncated", "zero_followup", "truncated_observed",
                                            "prepost_pairs", "intensity_pairs", "deposit_in_complete_response")}
                      for kind in ("loss", "win")}
            for funding in FUNDINGS
        },
        "bonus_award_evidence": "Observed balance credits and separately classified bonus-related records. Confirmed new awards are unavailable.",
        "nonfinite_published_cells": sum(row["nonfinite"] for fields in summaries.values() for row in fields.values()),
        "flagged_invalid_calculations": sum(invalid.values()),
        "redundancy": redundancy | {
            "minimum_finite_pairs": 30, "minimum_abs_pearson": 0.98, "minimum_equal_fraction": 0.99,
            "dependencies": ["Observed losses are also loss triggers and partition into observed loss runs.",
                             "Complete and truncated windows partition triggers. Zero follow-up is a truncated subset.",
                             "Association means and compatible follow-up share their observed event denominators.",
                             "Overlapping response windows reuse rounds and their estimates are statistically dependent."],
        },
    }
