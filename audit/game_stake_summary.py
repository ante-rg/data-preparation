"""Aggregate game-aware stake changes without exporting pair or account records."""

from fractions import Fraction

import numpy as np


FUNDINGS = ("REAL", "BONUS", "MIXED")
BANDS = ("zero", "gt0_lt0.20", "ge0.20_lt0.50", "ge0.50_lt1", "ge1_lt2", "ge2_lt5", "ge5_lt10", "ge10")
ABSOLUTE_THRESHOLDS = ("0.10", "0.20", "0.50", "1", "2", "3", "5", "10")
RELATIVE_THRESHOLDS = ("0.10", "0.25", "0.50", "1.00", "1.50", "2.00")
PERCENTILES = (25, 50, 75, 90, 95, 99)
GAME_GROUPS = (("within_game", False), ("cross_game", True))
DIRECTIONS = (("increase", 1), ("decrease", -1))
MIN_PAIRS = 30
MIN_ACCOUNTS = 5


def _share(numerator, denominator):
    return numerator / denominator if denominator else None


def describe(values, accounts):
    """Finite distributions with linear event quantiles and exact-tie account inverse CDF."""
    values = np.asarray(values, dtype=float)
    accounts = np.asarray(accounts)
    finite = np.isfinite(values)
    values, accounts = values[finite], accounts[finite]
    names = [f"p{p}" for p in PERCENTILES]
    if not len(values):
        return {"pairs": 0, "accounts": 0, "event_weighted": None, "equal_account_weighted": None}
    _, account_index, counts = np.unique(accounts, return_inverse=True, return_counts=True)
    order = np.argsort(values, kind="stable")
    sorted_values = values[order]
    sorted_accounts = account_index[order]
    weights = 1 / counts.astype(np.longdouble)
    cumulative = np.cumsum(weights[sorted_accounts])
    tolerance = 4 * np.finfo(np.longdouble).eps * len(values) * len(counts)
    quantiles = []
    for percentile in PERCENTILES:
        target = np.longdouble(percentile * len(counts)) / 100
        left = int(np.searchsorted(cumulative, target - tolerance, side="left"))
        right = int(np.searchsorted(cumulative, target + tolerance, side="left"))
        # Compare rational mass only when the numerical bracket spans multiple ranks.
        while left < right:
            middle = (left + right) // 2
            included = np.bincount(sorted_accounts[:middle + 1], minlength=len(counts))
            exact_mass = sum(Fraction(int(n), int(count)) for n, count in zip(included, counts, strict=True) if n)
            if exact_mass < Fraction(percentile * len(counts), 100):
                left = middle + 1
            else:
                right = middle
        quantiles.append(float(sorted_values[left]))
    account_means = np.bincount(account_index, weights=values) / counts
    return {
        "pairs": len(values),
        "accounts": len(counts),
        "event_weighted": dict(zip(names, np.percentile(sorted_values, PERCENTILES).tolist(), strict=True))
        | {"mean": float(values.mean())},
        "equal_account_weighted": dict(zip(names, quantiles, strict=True)) | {"mean": float(account_means.mean())},
    }


class _Opportunity:
    """Dense indices and equal-account weights within a single denominator."""

    def __init__(self, pairs):
        self.n = len(pairs)
        _, self.account, counts = np.unique(pairs["account"], return_inverse=True, return_counts=True)
        _, self.session = np.unique(pairs["session"], return_inverse=True)
        self.accounts = len(counts)
        self.sessions = int(self.session.max()) + 1 if self.n else 0
        self.weights = 1.0 / (self.accounts * counts[self.account]) if self.n else np.empty(0)

    def affected(self, mask, *, denominator=True):
        hits = int(np.count_nonzero(mask))
        # Dense sums avoid sorting the qualifying rows again for every candidate.
        accounts = int(np.count_nonzero(np.bincount(self.account[mask]))) if hits else 0
        sessions = int(np.count_nonzero(np.bincount(self.session[mask]))) if hits else 0
        return {"pairs": hits, "accounts": accounts, "sessions": sessions,
                "event_rate": _share(hits, self.n) if denominator else None,
                "equal_account_rate": float(self.weights[mask].sum()) if self.accounts and denominator else None}


def _direction_rates(pairs):
    opportunity = _Opportunity(pairs)
    directions = {"unchanged": pairs["direction"] == 0,
                  "changed": pairs["direction"] != 0}
    directions.update((name, pairs["direction"] == direction) for name, direction in DIRECTIONS)
    return {name: opportunity.affected(mask) for name, mask in directions.items()}


def _joint_bins(pairs):
    evaluable = (pairs["absolute_level"] >= 0) & (pairs["relative_level"] >= 0)
    subset = pairs[evaluable]
    denominator = _Opportunity(subset)
    shape = (len(ABSOLUTE_THRESHOLDS) + 1, len(RELATIVE_THRESHOLDS) + 1)
    index = np.ravel_multi_index((subset["absolute_level"], subset["relative_level"]), shape)
    counts = np.bincount(index, minlength=int(np.prod(shape))).reshape(shape)
    weights = np.bincount(index, weights=denominator.weights, minlength=int(np.prod(shape))).reshape(shape)
    return {"jointly_evaluable_pairs": denominator.n, "jointly_evaluable_accounts": denominator.accounts,
            "unavailable_pairs": len(pairs) - denominator.n, "counts": counts.tolist(),
            "event_weighted_shares": (counts / denominator.n).tolist() if denominator.n else None,
            "equal_account_weighted_shares": weights.tolist() if denominator.n else None}


def _threshold_grid(pairs):
    evaluable = (pairs["absolute_level"] >= 0) & (pairs["relative_level"] >= 0)
    subset = pairs[evaluable]
    opportunity = _Opportunity(subset)
    directional = {}
    for name, direction in DIRECTIONS:
        member = subset["direction"] == direction
        directional[name] = (member, _Opportunity(subset[member]))
    grid = []
    for abs_index, abs_threshold in enumerate(ABSOLUTE_THRESHOLDS, 1):
        abs_pass = subset["absolute_level"] >= abs_index
        extra_absolute = int(np.count_nonzero(~evaluable & (pairs["absolute_level"] >= abs_index)))
        for rel_index, rel_threshold in enumerate(RELATIVE_THRESHOLDS, 1):
            rel_pass = subset["relative_level"] >= rel_index
            result = {
                "absolute_eur": abs_threshold, "relative_fraction": rel_threshold,
                "absolute_pass_with_other_input_unavailable": extra_absolute,
                "relative_pass_with_other_input_unavailable": int(np.count_nonzero(
                    ~evaluable & (pairs["relative_level"] >= rel_index)
                )),
            }
            for status, hits in (("both", abs_pass & rel_pass),
                                 ("absolute_only", abs_pass & ~rel_pass),
                                 ("relative_only", rel_pass & ~abs_pass)):
                by_direction = {}
                for name, (member, own_opportunity) in directional.items():
                    own = own_opportunity.affected(hits[member])
                    by_direction[name] = own | {
                        "event_rate_all_jointly_evaluable": _share(own["pairs"], opportunity.n),
                        "equal_account_rate_all_jointly_evaluable": float(
                            opportunity.weights[member & hits].sum()
                        ) if opportunity.n else None,
                    }
                result[status] = opportunity.affected(hits) | by_direction
            grid.append(result)
    return {
        "evaluable_pairs": opportunity.n, "evaluable_accounts": opportunity.accounts,
        "evaluable_sessions": opportunity.sessions, "unavailable_pairs": len(pairs) - opportunity.n,
        "directional_opportunities": {
            name: {"pairs": own.n, "accounts": own.accounts, "sessions": own.sessions}
            for name, (_, own) in directional.items()
        },
        "cells": grid,
    }


def _distribution_set(pairs):
    delta, relative = pairs["delta_eur"], pairs["relative"]
    measures = {
        "previous_stake_eur": pairs["previous_eur"],
        "current_stake_eur": pairs["current_eur"],
        "signed_change_eur": delta,
        "absolute_change_eur": np.abs(delta),
        "signed_relative_change": relative,
        "absolute_relative_change": np.abs(relative),
        "elapsed_seconds": pairs["elapsed"],
    }
    return {name: describe(values, pairs["account"]) for name, values in measures.items()}


def _stratum(pairs):
    accounts = len(np.unique(pairs["account"]))
    sessions = len(np.unique(pairs["session"]))
    relative_available = np.isfinite(pairs["relative"])
    changed = pairs[pairs["direction"] != 0]
    return {
        "counts": {
            "pairs": len(pairs), "accounts": accounts, "sessions": sessions,
            "previous_zero_stake": int(np.count_nonzero(pairs["previous_native"] == 0)),
            "current_zero_stake": int(np.count_nonzero(pairs["current_native"] == 0)),
            "relative_unavailable": int(np.count_nonzero(~relative_available)),
            "relative_unavailable_other_than_previous_zero": int(np.count_nonzero(
                ~relative_available & (pairs["previous_native"] != 0)
            )),
            "monetary_change_unavailable": int(np.count_nonzero(~np.isfinite(pairs["delta_eur"]))),
        },
        "sufficient_support": len(pairs) >= MIN_PAIRS and accounts >= MIN_ACCOUNTS,
        "rates": _direction_rates(pairs),
        "distributions": {"all_pairs": _distribution_set(pairs), "changed_pairs": _distribution_set(changed)},
        "joint_magnitude_bins": {"all_pairs": _joint_bins(pairs), "changed_pairs": _joint_bins(changed)},
        "threshold_grid": _threshold_grid(pairs),
    }


def _matched_accounts(pairs):
    within, cross = (pairs[pairs["switch"] == switch] for _, switch in GAME_GROUPS)
    matched = np.intersect1d(within["account"], cross["account"])
    results = {}
    for name, group in (("within_game", within), ("cross_game", cross)):
        selected = group[np.isin(group["account"], matched)]
        changed = selected[selected["direction"] != 0]
        results[name] = {
            "pairs": len(selected),
            "sessions": len(np.unique(selected["session"])),
            "sufficient_support": len(selected) >= MIN_PAIRS and len(matched) >= MIN_ACCOUNTS,
            "rates": _direction_rates(selected),
            "distributions": {"all_pairs": _distribution_set(selected), "changed_pairs": _distribution_set(changed)},
        }
    return {"accounts_with_both_pair_types": len(matched)} | results


def _game_strata(pairs):
    return {"all_pairs": _stratum(pairs)} | {
        name: _stratum(pairs[pairs["switch"] == switch]) for name, switch in GAME_GROUPS
    }


def summarize_pairs(pairs):
    """Describe eligible adjacent pairs by funding, prior stake band and game change."""
    fundings = {}
    for code, funding in enumerate(FUNDINGS):
        selected = pairs[pairs["funding"] == code]
        bands = {}
        for index, name in enumerate(BANDS):
            stratum = selected[selected["band"] == index]
            bands[name] = _game_strata(stratum) | {"matched_accounts": _matched_accounts(stratum)}
        fundings[funding] = _game_strata(selected) | {"bands": bands}
    return {
        "methods": {
            "funding": "All-pair margins combine game statuses or prior-stake bands within funding.",
            "quantiles": "Linear event percentiles. Equal-account percentiles use the first value meeting "
                         "the cumulative proportion. Each contributing account has unit mass per metric and subset.",
            "threshold_rates": "Both criteria must be evaluable. Single-criterion passes have an observed "
                               "failure of the other criterion. Each direction reports its own and the full "
                               "joint opportunity denominators. Unavailable counterparts are separate.",
            "joint_bins": "Both measures must be evaluable. Bin indices count the thresholds met. "
                          "A value exactly on a threshold enters the bin starting at that threshold.",
            "matched_accounts": "Restrict each funding and band to accounts with both game statuses. Give each "
                                "account equal weight separately within each status and evaluable subset.",
            "descriptive_support": {"minimum_pairs": MIN_PAIRS, "minimum_distinct_accounts": MIN_ACCOUNTS,
                                    "meaning": "Exploratory flag only. All strata are retained."},
        },
        "absolute_thresholds_eur": list(ABSOLUTE_THRESHOLDS), "relative_thresholds_fraction": list(RELATIVE_THRESHOLDS),
        "prior_stake_bands_eur": list(BANDS), "fundings": fundings,
    }
