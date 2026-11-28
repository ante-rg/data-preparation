"""Within-representation temporal gain and frozen session HMM diagnostics."""

from collections import defaultdict
from itertools import pairwise
from math import isfinite
from statistics import mean

import numpy as np

from . import f4_models
from .f4_pilot import _account_scores, _mean_summary, _paired_gain, _se


def predictive_log_increments(model, batch):
    """Return a conditional log score per modeled round, with genuine resets."""
    frames = f4_models._log_density(model, batch.X)
    if model.kind == "gmm" or model.k == 1:
        return np.logaddexp.reduce(frames + f4_models._log_probability(model.initial), axis=1)
    native = f4_models._accelerator()
    if native is None:
        raise RuntimeError("Conditional score comparison requires the pinned compiled HMM kernels")
    scores = np.empty(len(frames))
    for start, stop in pairwise(np.cumsum((0, *batch.lengths))):
        # Differencing log-prefix likelihoods keeps all frame values in log space
        # and uses this policy's actual prior and preceding in-fragment rounds.
        _, forward = native.forward_log(model.initial, model.transition, frames[start:stop])
        prefixes = np.logaddexp.reduce(forward, axis=1)
        scores[start:stop] = np.diff(prefixes, prepend=0.0)
    if not np.isfinite(scores).all():
        raise FloatingPointError("Nonfinite conditional model score")
    return scores


def _account_gains(batch, hmm, gmm):
    scores = predictive_log_increments(hmm, batch) - predictive_log_increments(gmm, batch)
    positions = defaultdict(list)
    values = defaultdict(list)
    for sequence, (start, stop) in zip(batch.sequences, pairwise(np.cumsum((0, *batch.lengths))), strict=True):
        positions[sequence.key].append(sequence.source_positions)
        values[sequence.key].append(scores[start:stop])
    return {key: (np.concatenate(positions[key]), np.concatenate(values[key])) for key in positions}


def _gain_comparison(left, right, *, left_label, right_label):
    if left.keys() != right.keys() or any(left[key][0] != right[key][0] for key in left):
        raise ValueError("Matched gains require identical account and modeled-round counts")
    n = sum(count for count, _ in left.values())
    differences = [right[key][1] - left[key][1] for key in left]
    return {
        "accounts": len(left), "modeled_rounds": n,
        "account_mean_gains": {
            left_label: mean(gain for _, gain in left.values()) if n else None,
            right_label: mean(gain for _, gain in right.values()) if n else None,
        },
        "pooled_gains": {
            label: sum(count * gain for count, gain in rows.values()) / n if n else None
            for label, rows in ((left_label, left), (right_label, right))
        },
        "paired_account_mean_gain_difference_right_minus_left": mean(differences) if n else None,
        "paired_difference_standard_error": _se(differences),
    }


def compare_conditionals(left, right, *, left_label, right_label):
    """Compare two frozen pairs on the same identities with original HMM history."""
    left_rows, right_rows = _account_gains(*left), _account_gains(*right)
    common_left, common_right = {}, {}
    for key in sorted(left_rows.keys() & right_rows.keys()):
        lp, lg = left_rows[key]
        rp, rg = right_rows[key]
        if (np.diff(lp) <= 0).any() or (np.diff(rp) <= 0).any():
            raise ValueError("Source round identities must be unique and chronological per account")
        _, li, ri = np.intersect1d(lp, rp, assume_unique=True, return_indices=True)
        if len(li):
            common_left[key] = len(li), float(np.mean(lg[li]))
            common_right[key] = len(ri), float(np.mean(rg[ri]))
    return _gain_comparison(common_left, common_right, left_label=left_label, right_label=right_label) | {
        "state_counts": {left_label: left[1].k, right_label: right[1].k},
        "natural_round_counts": {left_label: sum(left[0].lengths), right_label: sum(right[0].lengths)},
    }


def common_state_count_comparison(left_folds, right_folds):
    """Compare matched native/EUR refits using the same whole validation sequences."""
    result = {}
    for k in range(1, 5):
        def collect(folds):
            combined = {}
            for fold in folds:
                hmm = fold["account_scores"][f"hmm_{k}"]
                gmm = fold["account_scores"].get(f"gmm_{k}", hmm if k == 1 else {})
                for account in hmm.keys() & gmm.keys():
                    a, b = hmm[account], gmm[account]
                    if a["modeled_rounds"] != b["modeled_rounds"] or account in combined:
                        raise ValueError("F4 matched validation scoring differs by family or folds overlap")
                    combined[account] = (
                        a["modeled_rounds"], a["log_likelihood_per_round"] - b["log_likelihood_per_round"],
                    )
            return combined
        left, right = collect(left_folds), collect(right_folds)
        shared = sorted(left.keys() & right.keys())
        result[str(k)] = _gain_comparison({a: left[a] for a in shared}, {a: right[a] for a in shared},
                                         left_label="native", right_label="eur") | {
            "accounts_with_defined_pair_per_monetary_policy": {"native": len(left), "eur": len(right)},
        }
    return result


def _distribution_profiles(hmm, scaler, references):
    # The normal fit can assign mass outside the physical nonnegative support
    # of stake and time. Report those inverse-transformed endpoints as unavailable.
    center = hmm.means * scaler.scale + scaler.center
    deviation = np.sqrt(hmm.variances) * scaler.scale
    with np.errstate(over="ignore", invalid="ignore"):
        limits = np.stack((center - deviation, center, center + deviation), axis=-1)
        inverse = np.stack((np.expm1(limits[:, 0]), np.sinh(limits[:, 1]), np.expm1(limits[:, 2])), axis=1)
    rows = []
    for state, values in enumerate(inverse):
        row = {
            "state": state, "scaled_mean": hmm.means[state].tolist(),
            "scaled_diagonal_variance": hmm.variances[state].tolist(),
            "transformed_mean_before_robust_scaling": center[state].tolist(),
            "transformed_standard_deviation_before_robust_scaling": deviation[state].tolist(),
            "inverse_quantiles_about_0_159_0_5_0_841": {
                "stake_reference_multiples": [float(x) if isfinite(x) and x >= 0 else None for x in values[0]],
                "net_reference_multiples": [float(x) if isfinite(x) else None for x in values[1]],
                "elapsed_seconds": [float(x) if isfinite(x) and x >= 0 else None for x in values[2]],
            },
        }
        row["monetary_median_by_reference"] = {}
        for currency, scale in sorted(references.items()):
            native = float(scale) * values[:2, 1]
            row["monetary_median_by_reference"][currency] = {
                "stake": float(native[0]) if isfinite(native[0]) and native[0] >= 0 else None,
                "signed_net": float(native[1]) if isfinite(native[1]) else None,
            }
        rows.append(row)
    return rows


def frozen_analysis(batch, hmm, gmm, inference, gmm_inference, scaler, refs, assignments):
    """Describe frozen state composition and comparative scores by internal partition."""
    hmm_scores, _ = _account_scores(batch, inference)
    gmm_scores, _ = _account_scores(batch, gmm_inference)
    partitions = {}
    groups = defaultdict(list)
    for index, (fragment, (start, stop)) in enumerate(zip(
            batch.sequences, pairwise(np.cumsum((0, *batch.lengths)).tolist()), strict=True)):
        scope = assignments[fragment.key]
        currency = batch.coverage[fragment.key]["currency"]
        for label in ((scope, "all", "all"), (scope, "currency", currency), (scope, "funding", fragment.funding)):
            groups[label].append((fragment.key, index, start, stop))
    for scope in ("discovery", "application"):
        a = {key: row for key, row in hmm_scores.items() if assignments[key] == scope}
        b = {key: row for key, row in gmm_scores.items() if assignments[key] == scope}
        stratum = {"hmm": _mean_summary(a), "gmm": _mean_summary(b), "paired_gain": _paired_gain(a, b),
                   "state_composition": {"all": {}, "currency": {}, "funding": {}}}
        for (partition, kind, label), entries in groups.items():
            if partition != scope:
                continue
            n = sum(stop - start for _, _, start, stop in entries)
            counts = np.zeros(hmm.k, dtype=int)
            posterior = np.zeros(hmm.k, dtype=float)
            account_support = [set() for _ in range(hmm.k)]
            switches = edges = 0
            for key, _, start, stop in entries:
                decoded = inference.states[start:stop]
                posterior += inference.posterior[start:stop].sum(axis=0)
                counts += np.bincount(decoded, minlength=hmm.k)
                edges += len(decoded) - 1
                switches += int(np.count_nonzero(decoded[:-1] != decoded[1:]))
                for state in np.unique(decoded):
                    account_support[state].add(key)
            stratum["state_composition"][kind][label] = {
                "modeled_rounds": n, "modeled_fragments": len(entries),
                "accounts": len({key for key, _, _, _ in entries}),
                "posterior_mass_fraction": (posterior / n).tolist(), "decoded_rounds": counts.tolist(),
                "decoded_account_support": [len(keys) for keys in account_support],
                "viterbi_edges": edges, "viterbi_switches": switches, "viterbi_switch_rate": switches / edges,
            }
        partitions[scope] = stratum
    return {"partitions": partitions, "hmm_state_emissions": _distribution_profiles(hmm, scaler, refs)}
