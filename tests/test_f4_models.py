from itertools import product
import json
import math

import numpy as np
import pytest

from gambling_research.features import f4_models as f4


def _gaussian(x, mean, variance):
    return math.exp(-((x - mean) ** 2) / (2 * variance)) / math.sqrt(2 * math.pi * variance)


def _enumerate_paths(values, initial, transition, means, variances):
    paths = {}
    for path in product(range(len(initial)), repeat=len(values)):
        weight = initial[path[0]]
        for offset, (value, state) in enumerate(zip(values, path, strict=True)):
            weight *= _gaussian(value, means[state], variances[state])
            if offset:
                weight *= transition[path[offset - 1]][state]
        paths[path] = weight
    probability = sum(paths.values())
    posterior = [[sum(weight for path, weight in paths.items() if path[i] == state) / probability
                  for state in range(len(initial))] for i in range(len(values))]
    return math.log(probability), posterior, max(paths, key=paths.get)


@pytest.fixture(params=("numpy", "native"))
def backend(request, monkeypatch):
    if request.param == "native":
        if f4._accelerator() is None:
            pytest.skip("optional pinned hmmlearn kernels unavailable")
    else:
        monkeypatch.setattr(f4, "_accelerator", lambda: None)
    return request.param


def test_hmm_likelihood_posteriors_and_path_have_independent_block_resets(backend):
    initial = [0.73, 0.27]
    transition = [[0.86, 0.14], [0.19, 0.81]]
    means = [-0.8, 1.4]
    variances = [0.7, 1.6]
    blocks = [[-1.5, 1.2, 1.1], [-2.0, 0.8]]
    X = np.concatenate(blocks).reshape(-1, 1)
    expected = [_enumerate_paths(block, initial, transition, means, variances) for block in blocks]
    model = f4.FrozenModel("hmm", np.reshape(means, (-1, 1)), np.reshape(variances, (-1, 1)),
                           initial, transition)
    before = json.dumps(model.to_dict(), sort_keys=True)
    score = f4.score_model(model, X, [3, 2])
    assert score.sequence_log_likelihoods == pytest.approx([item[0] for item in expected])
    assert np.allclose(score.posterior, np.concatenate([item[1] for item in expected]))
    assert score.states.tolist() == [state for item in expected for state in item[2]]
    improperly_joined = f4.score_model(model, X, [5])
    assert sum(score.sequence_log_likelihoods) != pytest.approx(improperly_joined.sequence_log_likelihoods[0])
    assert json.dumps(model.to_dict(), sort_keys=True) == before
    assert model.parameter_count == 7
    with pytest.raises(ValueError, match="read-only"):
        model.means[0, 0] = 4


def test_matched_independent_mixture_has_density_and_posterior_per_row():
    model = f4.FrozenModel("gmm", [[-1], [2]], [[1.5], [0.6]], [0.4, 0.6])
    X = np.array([[-0.4], [1.1], [2.6]])
    likelihoods = [[weight * _gaussian(row[0], mean, variance)
                    for weight, mean, variance in ((0.4, -1, 1.5), (0.6, 2, 0.6))] for row in X]
    score = f4.score_model(model, X, [1, 2])
    expected = [math.log(sum(values)) for values in likelihoods]
    assert score.sequence_log_likelihoods == pytest.approx([expected[0], expected[1] + expected[2]])
    assert np.allclose(score.posterior, [np.array(values) / sum(values) for values in likelihoods])
    assert score.states.tolist() == [0, 1, 1]
    assert model.parameter_count == 5
    combined = f4.score_model(model, X, [3])
    assert sum(combined.sequence_log_likelihoods) == pytest.approx(sum(score.sequence_log_likelihoods))
    assert np.array_equal(combined.posterior, score.posterior)


def test_hmm_recovers_log_score_when_only_possible_state_has_tiny_density(backend):
    model = f4.FrozenModel("hmm", [[0], [800]], [[1], [1]], [1, 0], [[1, 0], [0, 1]])
    score = f4.score_model(model, [[800], [801]], [2])
    expected = -(800**2 + 801**2) / 2 - math.log(2 * math.pi)
    assert score.sequence_log_likelihoods == pytest.approx([expected])
    assert np.array_equal(score.posterior, [[1, 0], [1, 0]])
    assert score.states.tolist() == [0, 0]


def test_alignment_permutations_preserve_density_and_both_transition_axes():
    reference = f4.FrozenModel("hmm", [[-1, 2], [3, 5]], [[1, 3], [2, 1]], [0.62, 0.38],
                               [[0.81, 0.19], [0.27, 0.73]])
    other = f4.permute_states(reference, (1, 0))
    assert np.array_equal(other.transition, [[0.73, 0.27], [0.19, 0.81]])
    assert np.array_equal(other.initial, [0.38, 0.62])
    assert f4.align_states(reference, other) == (1, 0)
    assert f4.canonicalize_states(other).to_dict() == reference.to_dict()
    assert f4.FrozenModel.from_dict(json.loads(json.dumps(other.to_dict()))).to_dict() == other.to_dict()


@pytest.mark.parametrize("kind", ("hmm", "gmm"))
def test_one_state_fit_is_closed_form_and_respects_covariance_floor(kind):
    X = np.array([[0, 3], [2, 3], [4, 3], [6, 3]])
    fit = f4.fit_candidate(kind, 1, X, [1, 3], seed=8)
    assert fit.usable and fit.reason == "closed_form"
    assert fit.iterations == 0
    assert fit.model.means.tolist() == [[3.0, 3.0]]
    assert fit.model.variances.tolist() == [[5.0, f4.COVARIANCE_FLOOR]]
    expected = sum(math.log(_gaussian(x, 3, 5) * _gaussian(3, 3, f4.COVARIANCE_FLOOR))
                   for x in X[:, 0])
    assert fit.train_log_likelihood == pytest.approx(expected)
    score = f4.score_model(fit.model, X, [1, 3])
    assert score.posterior.tolist() == [[1], [1], [1], [1]]
    assert score.states.tolist() == [0, 0, 0, 0]


@pytest.mark.parametrize("kind", ("hmm", "gmm"))
def test_multistate_em_trace_contains_exact_final_objective(kind, backend):
    X = np.array([-5.0, -4.78, -5.2, -4.92, 4.9, 5.1, 4.8, 5.2,
                  -5.1, -4.9, -5.04, -4.96, 4.95, 5.06, 5.12, 4.96]).reshape(-1, 1)
    fit = f4.fit_candidate(kind, 2, X, [8, 8], seed=8, max_iter=40)
    assert fit.usable and fit.reason == "converged"
    assert fit.iterations == len(fit.trace) - 1 < 40
    assert np.diff(fit.trace).min() >= -len(X) * f4.DECREASE_TOLERANCE_PER_EMISSION
    assert (np.diff(fit.trace[-4:]) / len(X) <= f4.PLATEAU_PER_EMISSION).all()
    model = f4.canonicalize_states(fit.model)
    score = f4.score_model(model, X, [8, 8])
    assert sum(score.sequence_log_likelihoods) == pytest.approx(fit.train_log_likelihood)
    assert score.states.tolist() == [0, 0, 0, 0, 1, 1, 1, 1] * 2


def test_step_cap_and_negative_gain_do_not_mark_a_fit_usable():
    X = np.array([[-3], [-2], [4], [5]])
    fit = f4.fit_candidate("gmm", 2, X, [4], seed=2, max_iter=1)
    assert not fit.usable and fit.reason == "iteration_limit"
    assert f4._trace_status([-10, -9, -8, -8.001], 1000, 3, 150) == "likelihood_decrease"
    assert f4._trace_status([-10, -9.999, -9.998, -9.997], 1000, 3, 150) == "converged"


def test_length_validation_fit_cap_and_empty_observations():
    model = f4.FrozenModel("gmm", [[-1], [2]], [[1], [1]], [0.4, 0.6])
    for invalid in ([0, 2], [1.5, 0.5], [True, 1], [3]):
        with pytest.raises(ValueError, match="lengths"):
            f4.score_model(model, [[0], [1]], invalid)
    with pytest.raises(ValueError, match="200,000"):
        f4.fit_candidate("gmm", 1, np.zeros((200_001, 1)), [200_001], seed=1)
    empty = f4.score_model(model, np.empty((0, 1)), ())
    assert empty.sequence_log_likelihoods.size == empty.states.size == 0
    assert empty.posterior.shape == (0, 2)
