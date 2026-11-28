"""Observation-level summaries of frozen HMM inference, with explicit denominators."""

from collections import defaultdict
import csv
import json

import numpy as np

from .f4_data import ANNOTATION_FIELDS


def _definitions(states):
    metrics = {
        "switch_rate": ("fraction", "Within-fragment Viterbi switches per within-fragment edge."),
        "mean_posterior_entropy": ("nats", "Mean posterior state entropy across modeled rounds."),
        "log_likelihood_per_round": ("nats_per_round", "Sum of independent fragment log-likelihoods per modeled round."),
    }
    for index in range(states):
        state = f"state_{index + 1}"
        metrics.update({
            f"{state}_occupancy": ("fraction", "Mean posterior mass across modeled rounds."),
            f"{state}_final_probability": ("probability", "Posterior mass at the last scored source round."),
            f"{state}_dwell_runs": ("count", "Count of observed Viterbi runs of this state across modeled fragments."),
            f"{state}_dwell_mean_rounds": ("rounds", "Mean observed Viterbi run length, including censored runs."),
            f"{state}_complete_dwell_mean_rounds": ("rounds", "Mean length among runs touching neither fragment edge."),
            f"{state}_left_censored_runs": ("count", "Runs touching a modeled fragment's left edge."),
            f"{state}_right_censored_runs": ("count", "Runs touching a modeled fragment's right edge."),
        })
        for destination in range(states):
            metrics[f"{state}_to_{destination + 1}"] = (
                "fraction", "Viterbi edges to the destination per observed outgoing edge of the source state.",
            )
    return {f"f4__{name}": definition for name, definition in metrics.items()}


def _fragments(batch, inference, states):
    total = sum(batch.lengths)
    posterior = np.asarray(inference.posterior)
    decoded = np.asarray(inference.states)
    likelihoods = np.asarray(inference.sequence_log_likelihoods)
    if (posterior.shape != (total, states) or decoded.shape != (total,)
            or likelihoods.shape != (len(batch.lengths),)):
        raise ValueError("Inference does not match the modeled fragment lengths")
    if (not np.isfinite(posterior).all() or (posterior < 0).any()
            or not np.allclose(posterior.sum(axis=1), 1)
            or not np.issubdtype(decoded.dtype, np.integer)
            or (decoded < 0).any() or (decoded >= states).any()
            or not np.isfinite(likelihoods).all()):
        raise ValueError("Invalid HMM inference probabilities, states or likelihoods")

    fragments = defaultdict(list)
    start = 0
    for sequence, length, likelihood in zip(batch.sequences, batch.lengths, likelihoods, strict=True):
        stop = start + length
        if length <= 0 or len(sequence.round_positions) != length:
            raise ValueError("Modeled fragment is empty or has inconsistent source positions")
        fragments[sequence.key].append((sequence, posterior[start:stop], decoded[start:stop], likelihood))
        start = stop
    return fragments


def _summarize(fragments, states, round_count, definitions):
    if not fragments:
        return dict.fromkeys(definitions), {"modeled_rounds": 0, "within_fragment_edges": 0, "final_round_offset": None}

    mass = np.zeros(states)
    transitions = np.zeros((states, states), dtype=np.int64)
    dwell = np.zeros((states, 6), dtype=np.int64)
    entropy = likelihood = 0.0
    total = 0
    final_round = -1
    for sequence, posterior, decoded, log_likelihood in fragments:
        length = len(decoded)
        first, last = int(sequence.round_positions[0]), int(sequence.round_positions[-1])
        if first <= final_round or last < first or last >= round_count:
            raise ValueError("Modeled fragments are out of source round order")
        final_round = last
        final_posterior = posterior[-1]
        mass += posterior.sum(axis=0)
        total += length
        logged = np.zeros_like(posterior)
        np.log(posterior, out=logged, where=posterior > 0)
        entropy -= np.sum(posterior * logged)
        likelihood += log_likelihood
        np.add.at(transitions, (decoded[:-1], decoded[1:]), 1)
        boundaries = np.r_[0, np.flatnonzero(decoded[1:] != decoded[:-1]) + 1, length]
        for start, stop in zip(boundaries[:-1], boundaries[1:], strict=True):
            state = decoded[start]
            run_length = stop - start
            complete = start > 0 and stop < length
            dwell[state] += (1, run_length, int(complete), run_length if complete else 0,
                             int(start == 0), int(stop == length))

    edges = int(transitions.sum())
    scores = {
        "switch_rate": (edges - int(transitions.trace())) / edges if edges else None,
        "mean_posterior_entropy": float(entropy / total),
        "log_likelihood_per_round": float(likelihood / total),
    }
    for index in range(states):
        state = f"state_{index + 1}"
        runs, duration, complete, complete_duration, left, right = map(int, dwell[index])
        scores.update({
            f"{state}_occupancy": float(mass[index] / total),
            f"{state}_final_probability": float(final_posterior[index]),
            f"{state}_dwell_runs": runs,
            f"{state}_dwell_mean_rounds": duration / runs if runs else None,
            f"{state}_complete_dwell_mean_rounds": complete_duration / complete if complete else None,
            f"{state}_left_censored_runs": left,
            f"{state}_right_censored_runs": right,
        })
        outgoing = int(transitions[index].sum())
        for destination in range(states):
            scores[f"{state}_to_{destination + 1}"] = int(transitions[index, destination]) / outgoing if outgoing else None
    return {f"f4__{name}": value for name, value in scores.items()}, {
        "modeled_rounds": total,
        "within_fragment_edges": edges,
        "final_round_offset": round_count - 1 - final_round,
    }


def _table(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def _write_state_profiles(stage, fragments, model):
    decoded_counts = np.zeros(model.k, dtype=np.int64)
    posterior_mass = np.zeros(model.k)
    annotations = np.zeros((model.k, len(ANNOTATION_FIELDS)), dtype=np.int64)
    for sections in fragments.values():
        for sequence, posterior, states, _ in sections:
            context = np.asarray(sequence.annotations)
            if context.shape != (len(states), len(ANNOTATION_FIELDS)):
                raise ValueError("Financial annotation rows do not align to modeled rounds")
            decoded_counts += np.bincount(states, minlength=model.k)
            posterior_mass += posterior.sum(axis=0)
            np.add.at(annotations, states, context)
    profiles = []
    for state in range(model.k):
        profiles.append({
            "state": state + 1,
            "emission_center_scaled_units": np.asarray(model.means[state]).tolist(),
            "emission_variance_scaled_units": np.asarray(model.variances[state]).tolist(),
            "decoded_rounds": int(decoded_counts[state]),
            "posterior_mass_rounds": float(posterior_mass[state]),
            "observed_financial_annotations_by_decoded_round": dict(
                zip(ANNOTATION_FIELDS, map(int, annotations[state]), strict=True)
            ),
        })
    (stage / "state_profiles.json").write_text(json.dumps(profiles, indent=2, allow_nan=False) + "\n",
                                               encoding="utf-8")


def write_features(stage, accounts, batch, inference, model):
    """Write aligned application features and denominator diagnostics for a frozen HMM."""
    definitions = _definitions(model.k)
    fragments = _fragments(batch, inference, model.k)
    keys = [account.key for account in accounts]
    if len(keys) != len(set(keys)) or not fragments.keys() <= set(keys):
        raise ValueError("Scored fragments do not align to unique requested observations")
    scores, coverage = [], []
    for account in accounts:
        fields, counts = _summarize(fragments[account.key], model.k, account.round_count, definitions)
        scores.append({"observation_id": account.key, **fields})
        coverage.append({"observation_id": account.key, **counts})
    _table(stage / "observation_features.csv", ("observation_id", *definitions), scores)
    _table(stage / "feature_coverage.csv",
           ("observation_id", "modeled_rounds", "within_fragment_edges", "final_round_offset"), coverage)
    dictionary = {
        "schema_version": 1,
        "feature_sets": {"observation_features.csv": list(definitions)},
        "features": {
            name: {"unit": unit, "definition": description, "role": "predictor"}
            for name, (unit, description) in definitions.items()
        },
        "identifier": {"name": "observation_id", "role": "identifier", "use_as_predictor": False},
        "diagnostic_files": ["feature_coverage.csv"],
        "blank": "The observation or the metric denominator is unavailable.",
    }
    (stage / "feature_dictionary.json").write_text(json.dumps(dictionary, indent=2) + "\n", encoding="utf-8")
    _write_state_profiles(stage, fragments, model)
