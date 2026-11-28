"""Independent small calculations for matched conditional F4 scoring."""

from itertools import product
import json
from math import exp, log, pi, sqrt

import numpy as np
import pytest

from gambling_research.features.f4_data import Batch, Scaler
from gambling_research.features.f4_models import FrozenModel, score_model
from gambling_research.features.f4_session_analysis import (
    compare_conditionals, frozen_analysis, predictive_log_increments,
)
from gambling_research.features.f4_session_data import SessionSequence


def _batch(*fragments):
    sequences = []
    for positions, values in fragments:
        rounds = np.asarray(positions)
        sequences.append(SessionSequence(
            "a", "REAL", np.asarray(values).reshape(-1, 1), rounds, rounds, rounds,
            np.empty((len(rounds), 0)), "s", "b",
        ))
    return Batch(tuple(sequences), {}, ("synthetic",))


def _pdf(x, mu):
    return exp(-(x - mu) ** 2 / 2) / sqrt(2 * pi)


def _prefix_scores(values, transition):
    previous = 0.0
    increments = []
    for width in range(1, len(values) + 1):
        likelihood = 0.0
        for path in product(range(2), repeat=width):
            probability = (0.8, 0.2)[path[0]] * _pdf(values[0], 2 * path[0])
            for current in range(1, width):
                probability *= transition[path[current - 1]][path[current]] * _pdf(values[current], 2 * path[current])
            likelihood += probability
        increments.append(log(likelihood) - previous)
        previous = log(likelihood)
    return increments


def test_matched_round_gain_keeps_each_model_sequence_history():
    pytest.importorskip("hmmlearn._hmmc")
    transition = ((0.9, 0.1), (0.15, 0.85))
    hmm = FrozenModel("hmm", [[0.0], [2.0]], [[1.0], [1.0]], [0.8, 0.2], transition)
    gmm = FrozenModel("gmm", [[0.0], [2.0]], [[1.0], [1.0]], [0.8, 0.2])
    a = _batch(([10, 20, 30, 40], [0, 2, 2, 0]))
    b = _batch(([20], [2]), ([40], [0]))
    scores_a = _prefix_scores([0, 2, 2, 0], transition)
    scores_b = _prefix_scores([2], transition) + _prefix_scores([0], transition)
    base = [log(0.8 * _pdf(x, 0) + 0.2 * _pdf(x, 2)) for x in (2, 0)]
    np.testing.assert_allclose(predictive_log_increments(hmm, a), scores_a)
    np.testing.assert_allclose(predictive_log_increments(hmm, b), scores_b)
    np.testing.assert_allclose(predictive_log_increments(gmm, b), base)
    report = compare_conditionals((a, hmm, gmm), (b, hmm, gmm), left_label="A", right_label="B")
    expected_a = (scores_a[1] + scores_a[3] - sum(base)) / 2
    assert report["account_mean_gains"] == pytest.approx({"A": expected_a, "B": 0.0})
    assert report["paired_account_mean_gain_difference_right_minus_left"] == pytest.approx(-expected_a)
    assert report["paired_difference_standard_error"] is None
    assert report["modeled_rounds"] == 2


def test_frozen_aggregate_round_counts_are_json_integers():
    batch = _batch(([10, 20], [0.0, 1.0]), ([30, 40], [1.0, 2.0]))
    batch.coverage["a"] = {"currency": "EUR"}
    # Use three dimensions as in the production analysis, with one state so
    # this report serialization check can also run without the native backend.
    from dataclasses import replace
    batch = Batch(tuple(replace(seq, X=np.repeat(seq.X, 3, axis=1)) for seq in batch.sequences),
                  batch.coverage)
    hmm = FrozenModel("hmm", [[0.0, 0.0, 0.0]], [[1.0, 1.0, 1.0]], [1.0], [[1.0]])
    gmm = FrozenModel("gmm", hmm.means, hmm.variances, hmm.initial)
    scaler = Scaler(np.zeros(3), np.ones(3), np.zeros(3, dtype=bool))
    report = frozen_analysis(batch, hmm, gmm, score_model(hmm, batch.X, batch.lengths),
                             score_model(gmm, batch.X, batch.lengths), scaler, {"EUR": 1}, {"a": "application"})
    serialized = json.loads(json.dumps(report, allow_nan=False))
    row = serialized["partitions"]["application"]["state_composition"]["currency"]["EUR"]
    assert row["modeled_rounds"] == 4
    assert row["viterbi_edges"] == 2
    assert row["posterior_mass_fraction"] == [1.0]
