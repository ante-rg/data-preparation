"""Diagonal Gaussian HMM and independent-mixture fitting for the bounded F4 pilot."""
from dataclasses import dataclass
from functools import lru_cache
from itertools import permutations
import math
from numbers import Integral

import numpy as np


MAX_FIT_EMISSIONS = 200_000
TRAINING_FIT_EMISSIONS = 3_000_000
MAX_ITERATIONS = 150
COVARIANCE_FLOOR = 1e-6
PLATEAU_PER_EMISSION = 1e-5
DECREASE_TOLERANCE_PER_EMISSION = 1e-9
PLATEAU_UPDATES = 3
HMMLEARN_VERSION = "0.3.3"


def _probabilities(values, shape, name):
    array = np.asarray(values, dtype=float)
    if (array.shape != shape or not np.isfinite(array).all() or (array < 0).any()
            or not np.allclose(array.sum(axis=-1), 1, atol=1e-12, rtol=0)):
        raise ValueError(f"{name} must be normalized probabilities of shape {shape}")
    return array


def _readonly(array):
    result = np.array(array, dtype=float, copy=True, order="C")
    result.setflags(write=False)
    return result


@dataclass(frozen=True, slots=True, eq=False)
class FrozenModel:
    """Portable diagonal emission parameters in the fitted transform's units."""

    kind: str
    means: np.ndarray
    variances: np.ndarray
    initial: np.ndarray
    transition: np.ndarray | None = None

    def __post_init__(self):
        means = np.asarray(self.means, dtype=float)
        variances = np.asarray(self.variances, dtype=float)
        if self.kind not in {"hmm", "gmm"}:
            raise ValueError("kind must be 'hmm' or 'gmm'")
        if (means.ndim != 2 or not 1 <= means.shape[0] <= 4 or means.shape[1] < 1
                or variances.shape != means.shape or not np.isfinite(means).all()
                or not np.isfinite(variances).all() or (variances < COVARIANCE_FLOOR).any()):
            raise ValueError("invalid diagonal means or variances")
        k = len(means)
        initial = _probabilities(self.initial, (k,), "initial")
        if self.kind == "hmm":
            transition = _probabilities(self.transition, (k, k), "transition")
            object.__setattr__(self, "transition", _readonly(transition))
        elif self.transition is not None:
            raise ValueError("an independent mixture has no transition matrix")
        object.__setattr__(self, "means", _readonly(means))
        object.__setattr__(self, "variances", _readonly(variances))
        object.__setattr__(self, "initial", _readonly(initial))

    @property
    def k(self):
        return len(self.means)

    @property
    def parameter_count(self):
        k, dimensions = self.means.shape
        transitions = k * (k - 1) if self.kind == "hmm" else 0
        return 2 * k * dimensions + k - 1 + transitions

    def to_dict(self):
        return {
            "kind": self.kind,
            "means": self.means.tolist(),
            "variances": self.variances.tolist(),
            "initial": self.initial.tolist(),
            "transition": self.transition.tolist() if self.transition is not None else None,
        }

    @classmethod
    def from_dict(cls, payload):
        return cls(**payload)


@dataclass(frozen=True, slots=True)
class FitResult:
    model: FrozenModel | None
    trace: tuple[float, ...]
    usable: bool
    reason: str
    iterations: int
    backend: str

    @property
    def train_log_likelihood(self):
        return self.trace[-1] if self.model is not None and self.trace else None


@dataclass(frozen=True, slots=True)
class Inference:
    sequence_log_likelihoods: np.ndarray
    posterior: np.ndarray
    states: np.ndarray


@lru_cache(maxsize=1)
def _accelerator():
    # This optional native kernel interface is versioned separately from the EM
    # implementation so existing non-F4 workflows have no new runtime dependency.
    try:
        import hmmlearn
        from hmmlearn import _hmmc
    except ImportError:
        return None
    return _hmmc if hmmlearn.__version__ == HMMLEARN_VERSION else None


def _validate_batch(X, lengths):
    values = np.asarray(X, dtype=float)
    lengths = tuple(lengths)
    if values.ndim != 2 or values.shape[1] < 1 or not np.isfinite(values).all():
        raise ValueError("X must be a finite two-dimensional emission matrix")
    if (any(not isinstance(n, Integral) or isinstance(n, (bool, np.bool_)) or n <= 0 for n in lengths)
            or sum(map(int, lengths)) != len(values)):
        raise ValueError("lengths must be positive integers that sum to the emission count")
    return values, tuple(map(int, lengths))


def _log_density(model, values):
    delta = values[:, None, :] - model.means
    scaled = np.square(delta / np.sqrt(model.variances))
    gaussian_normalizer = np.log(model.variances).sum(axis=1) + model.means.shape[1] * math.log(2 * math.pi)
    result = -0.5 * (np.sum(scaled, axis=2) + gaussian_normalizer)
    if not np.isfinite(result).all():
        raise FloatingPointError("nonfinite emission log density")
    return result


def _log_probability(probability):
    with np.errstate(divide="ignore"):
        return np.log(probability)


def _posterior(log_joint):
    peak = log_joint.max(axis=1)
    weights = np.exp(log_joint - peak[:, None])
    normalizers = weights.sum(axis=1)
    return weights / normalizers[:, None], peak + np.log(normalizers)


def _numpy_log_pass(initial, transition, log_frames, expected_edges):
    n, k = log_frames.shape
    log_transition = _log_probability(transition)
    forward = np.empty_like(log_frames)
    backward = np.zeros_like(log_frames)
    forward[0] = _log_probability(initial) + log_frames[0]
    for offset in range(1, n):
        forward[offset] = log_frames[offset] + np.logaddexp.reduce(
            forward[offset - 1, :, None] + log_transition, axis=0
        )
    for offset in range(n - 2, -1, -1):
        backward[offset] = np.logaddexp.reduce(
            log_transition + log_frames[offset + 1] + backward[offset + 1], axis=1
        )
    log_likelihood = float(np.logaddexp.reduce(forward[-1]))
    posterior, _ = _posterior(forward + backward)
    edges = np.zeros((k, k))
    if expected_edges and n > 1:
        log_edges = (forward[:-1, :, None] + log_transition + log_frames[1:, None, :]
                     + backward[1:, None, :])
        normalized = np.logaddexp.reduce(log_edges.reshape(n - 1, k * k), axis=1)
        edges = np.exp(log_edges - normalized[:, None, None]).sum(axis=0)
    return log_likelihood, posterior, edges


def _native_log_pass(native, model, log_frames, expected_edges):
    log_likelihood, forward = native.forward_log(model.initial, model.transition, log_frames)
    backward = native.backward_log(model.initial, model.transition, log_frames)
    posterior, _ = _posterior(forward + backward)
    edges = (np.exp(native.compute_log_xi_sum(forward, model.transition, backward, log_frames))
             if expected_edges and len(log_frames) > 1 else np.zeros((model.k, model.k)))
    return log_likelihood, posterior, edges


def _native_pass(native, model, log_frames, expected_edges):
    # Frame shifts have already removed the largest log density per round.
    # A permitted path can still underflow if transitions contain zeros.
    frames = np.exp(log_frames)
    try:
        log_likelihood, forward, scaling = native.forward_scaling(model.initial, model.transition, frames)
    except (RuntimeError, ValueError) as exc:
        if "underflow" not in str(exc).lower():
            raise
        return _native_log_pass(native, model, log_frames, expected_edges)
    backward = native.backward_scaling(model.initial, model.transition, frames, scaling)
    with np.errstate(over="ignore", invalid="ignore"):
        weights = forward * backward
        normalizers = weights.sum(axis=1)
    if not np.isfinite(normalizers).all() or (normalizers <= 0).any():
        return _native_log_pass(native, model, log_frames, expected_edges)
    posterior = weights / normalizers[:, None]
    edges = (native.compute_scaling_xi_sum(forward, model.transition, backward, frames)
             if expected_edges else np.zeros((model.k, model.k)))
    if not np.isfinite(edges).all():
        return _native_log_pass(native, model, log_frames, expected_edges)
    return log_likelihood, posterior, edges


def _viterbi(model, log_frames, native):
    if native is not None:
        return native.viterbi(model.initial, model.transition, log_frames)[1]
    log_transition = _log_probability(model.transition)
    best = _log_probability(model.initial) + log_frames[0]
    parent = np.empty(log_frames.shape, dtype=int)
    for offset in range(1, len(log_frames)):
        options = best[:, None] + log_transition
        # The pinned native decoder resolves equal predecessor scores by the
        # largest state index and equal final scores by the smallest one.
        parent[offset] = model.k - 1 - np.argmax(options[::-1], axis=0)
        best = options.max(axis=0) + log_frames[offset]
    path = np.empty(len(log_frames), dtype=int)
    path[-1] = np.argmax(best)
    for offset in range(len(path) - 2, -1, -1):
        path[offset] = parent[offset + 1, path[offset + 1]]
    return path


def _evaluate(model, values, lengths, native, *, expected_edges=False, decode=False):
    log_density = _log_density(model, values)
    starts = np.cumsum((0, *lengths[:-1]))
    edges = np.zeros((model.k, model.k))
    if not lengths:
        return Inference(np.empty(0), log_density, np.empty(0, dtype=int)), edges
    if model.kind == "gmm" or model.k == 1:
        posterior, round_ll = _posterior(log_density + _log_probability(model.initial))
        states = np.argmax(posterior, axis=1) if decode else np.empty(0, dtype=int)
        return Inference(np.add.reduceat(round_ll, starts), posterior, states), edges

    ll = np.empty(len(lengths))
    posterior = np.empty_like(log_density)
    states = np.empty(len(values) if decode else 0, dtype=int)
    offsets = log_density.max(axis=1)
    log_density -= offsets[:, None]
    for index, (start, length) in enumerate(zip(starts, lengths, strict=True)):
        selection = slice(start, start + length)
        if native is None:
            score, state_prob, counts = _numpy_log_pass(
                model.initial, model.transition, log_density[selection], expected_edges
            )
        else:
            score, state_prob, counts = _native_pass(native, model, log_density[selection], expected_edges)
        ll[index] = score + offsets[selection].sum()
        posterior[selection] = state_prob
        edges += counts
        if decode:
            states[selection] = _viterbi(model, log_density[selection], native)
    return Inference(ll, posterior, states), edges


def score_model(model, X, lengths):
    """Score frozen parameters with independent sequence resets in both families."""
    values, lengths = _validate_batch(X, lengths)
    if values.shape[1] != model.means.shape[1]:
        raise ValueError("emission dimension differs from the frozen model")
    native = _accelerator() if model.kind == "hmm" and model.k > 1 else None
    inference, _ = _evaluate(model, values, lengths, native, decode=True)
    if (not np.isfinite(inference.sequence_log_likelihoods).all()
            or not np.isfinite(inference.posterior).all()):
        raise FloatingPointError("nonfinite frozen model score")
    return inference


def _initial_model(kind, k, values, seed):
    variance = np.maximum(values.var(axis=0), COVARIANCE_FLOOR)
    if k == 1:
        return FrozenModel(kind, [values.mean(axis=0)], [variance], [1],
                           [[1]] if kind == "hmm" else None)

    rng = np.random.default_rng(seed)
    indices = [int(rng.integers(len(values)))]
    distance = np.full(len(values), np.inf)
    for _ in range(1, k):
        distance = np.minimum(distance, np.square(values - values[indices[-1]]).sum(axis=1))
        total = distance.sum()
        if total > 0:
            indices.append(int(rng.choice(len(values), p=distance / total)))
        else:
            unchosen = np.setdiff1d(np.arange(len(values)), indices)
            indices.append(int(rng.choice(unchosen)))
    initial = rng.dirichlet(np.ones(k))
    transition = rng.dirichlet(np.ones(k), size=k) if kind == "hmm" else None
    return FrozenModel(kind, values[indices], np.tile(variance, (k, 1)), initial, transition)


def _update(model, values, lengths, inference, edges):
    posterior = inference.posterior
    mass = posterior.sum(axis=0)
    if (mass <= 0).any():
        raise FloatingPointError("a state has no posterior support")
    means = (posterior.T @ values) / mass[:, None]
    variances = np.empty_like(means)
    for state, mean in enumerate(means):
        variances[state] = posterior[:, state] @ np.square(values - mean) / mass[state]

    transition = None
    if model.kind == "hmm":
        initial = posterior[np.cumsum((0, *lengths[:-1]))].mean(axis=0)
        row_sums = edges.sum(axis=1, keepdims=True)
        transition = np.divide(edges, row_sums, out=model.transition.copy(), where=row_sums > 0)
    else:
        initial = mass / mass.sum()
    return FrozenModel(model.kind, means, np.maximum(variances, COVARIANCE_FLOOR), initial, transition)


def _trace_status(trace, count, iterations, max_iter):
    """Use actual likelihood gains, independent of the native optimizer monitor."""
    if not trace or not math.isfinite(trace[-1]):
        return "nonfinite_likelihood"
    gains = np.diff(trace[-PLATEAU_UPDATES - 1:]) / count
    if len(gains) and gains[-1] < -DECREASE_TOLERANCE_PER_EMISSION:
        return "likelihood_decrease"
    if (len(gains) == PLATEAU_UPDATES and np.all(gains >= -DECREASE_TOLERANCE_PER_EMISSION)
            and np.all(gains <= PLATEAU_PER_EMISSION)):
        return "converged"
    if iterations >= max_iter:
        return "iteration_limit"
    return None


def fit_candidate(kind, k, X, lengths, seed, max_iter=MAX_ITERATIONS, *, emission_limit=MAX_FIT_EMISSIONS):
    """Fit one initialization by constrained maximum likelihood on fitting rows."""
    if kind not in {"hmm", "gmm"}:
        raise ValueError("kind must be 'hmm' or 'gmm'")
    if (not isinstance(k, Integral) or isinstance(k, (bool, np.bool_)) or not 1 <= k <= 4
            or not isinstance(max_iter, Integral) or isinstance(max_iter, (bool, np.bool_))
            or not 1 <= max_iter <= MAX_ITERATIONS):
        raise ValueError("fit requires one to four states and one to 150 EM updates")
    values, lengths = _validate_batch(X, lengths)
    if emission_limit not in (MAX_FIT_EMISSIONS, TRAINING_FIT_EMISSIONS):
        raise ValueError("F4 fitting requires an approved emission cap")
    if not k <= len(values) <= emission_limit:
        raise ValueError(f"fit needs at least k and at most {emission_limit:,} modeled emissions")
    native = _accelerator() if kind == "hmm" and k > 1 else None
    backend = f"hmmlearn {HMMLEARN_VERSION} kernels" if native is not None else "numpy"
    trace = []
    iterations = 0
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            model = _initial_model(kind, k, values, seed)
            for iterations in range(max_iter + 1):
                inference, edges = _evaluate(model, values, lengths, native, expected_edges=kind == "hmm")
                objective = float(inference.sequence_log_likelihoods.sum())
                if not math.isfinite(objective) or not np.isfinite(inference.posterior).all():
                    return FitResult(None, tuple(trace), False, "nonfinite_likelihood", iterations, backend)
                trace.append(objective)
                reason = "closed_form" if k == 1 else _trace_status(trace, len(values), iterations, max_iter)
                if reason is not None:
                    return FitResult(model, tuple(trace), reason in {"closed_form", "converged"},
                                     reason, iterations, backend)
                model = _update(model, values, lengths, inference, edges)
    except (FloatingPointError, ValueError):
        return FitResult(None, tuple(trace), False, "invalid_parameters", iterations, backend)
    raise AssertionError("EM exited without a convergence disposition")


def permute_states(model, order):
    """Put candidate states into the reference order, including both transition axes."""
    order = tuple(order)
    if (len(order) != model.k or any(not isinstance(index, Integral) for index in order)
            or set(order) != set(range(model.k))):
        raise ValueError("order must permute every state index exactly once")
    indices = np.asarray(order, dtype=int)
    transition = model.transition[np.ix_(indices, indices)] if model.transition is not None else None
    return FrozenModel(model.kind, model.means[indices], model.variances[indices], model.initial[indices], transition)


def align_states(reference, candidate):
    """Return a minimum-distance assignment on means and log variances."""
    if reference.kind != candidate.kind or reference.means.shape != candidate.means.shape:
        raise ValueError("alignment requires the same family and emission shape")
    left = np.column_stack((reference.means, np.log(reference.variances)))
    right = np.column_stack((candidate.means, np.log(candidate.variances)))
    distance = np.square(left[:, None, :] - right[None, :, :]).sum(axis=2)
    return min(permutations(range(reference.k)), key=lambda order: sum(distance[i, j] for i, j in enumerate(order)))


def canonicalize_states(model):
    """Define stable labels by lexicographic emission means and variances."""
    order = sorted(range(model.k), key=lambda state: (*model.means[state], *model.variances[state], state))
    return permute_states(model, order)
