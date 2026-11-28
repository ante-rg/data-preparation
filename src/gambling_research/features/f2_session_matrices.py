"""Session catch22 predictors and diagnostics on the accepted common keys."""

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite

import numpy as np
import pyarrow as pa

from .f2_session_cache import MINIMUM_RUN_LENGTH, aggregate_estimates
from .f2_session_signals import FUNDINGS, POLICIES
from .family_publication import _schema
from .time_series import CHARACTERISTICS, SIGNALS, _BACKEND_NOTES


METHODS = {
    "unweighted": "an equal-weight median",
    "sample_count": "a median weighted by the finite sample count of each contributing run",
    "sqrt_count": "a median weighted by the square root of the finite sample count of each contributing run",
}
VARIANTS = {
    f"{policy}{index}": (policy, method)
    for policy in POLICIES
    for index, method in enumerate(METHODS, start=1)
}
GROUPS = tuple((funding, signal) for funding in FUNDINGS for signal in SIGNALS)
_GROUP_INDEX = {group: index for index, group in enumerate(GROUPS)}
_FEATURE_NAMES = tuple(f"{funding}_{signal}__{characteristic}"
                       for funding, signal in GROUPS for characteristic in CHARACTERISTICS)
_TRANSITION_NAMES = tuple(f"abs_change__{name}" for name in _FEATURE_NAMES)


def table_specs(policy, method):
    """Declare identical column order and representation-specific feature definitions."""
    if policy not in POLICIES or method not in METHODS:
        raise ValueError("Unknown F2 representation")
    state, transition, state_coverage, transition_coverage = {}, {}, {}, {}
    for (funding, signal), characteristic, name, change in zip(
        ((funding, signal) for funding, signal in GROUPS for _ in CHARACTERISTICS),
        tuple(CHARACTERISTICS) * len(GROUPS), _FEATURE_NAMES, _TRANSITION_NAMES, strict=True,
    ):
        unit, description = CHARACTERISTICS[characteristic]
        signal_unit, signal_definition = SIGNALS[signal]
        compatible = ("accepted gaming blocks with extra boundaries at game changes for this signal"
                      if policy == "B" and signal != "inter_round_seconds" else "accepted gaming blocks")
        definition = (
            f"{description} on internally normalized, consecutive finite runs of {signal_definition.lower()}, "
            f"using the eligible round index within {compatible}. Summarize the finite run estimates "
            f"for this activity session using {METHODS[method]}. At an exact half-weight tie, "
            "take the midpoint of the adjacent estimates."
        )
        if note := _BACKEND_NOTES.get(characteristic):
            definition += " " + note.replace("contributes to the median", "contributes to aggregation")
        state[name] = {
            "type": "float64", "nullable": True, "unit": unit, "definition": definition,
            "null_rule": (f"No finite estimate from an eligible nonconstant run of at least "
                          f"{MINIMUM_RUN_LENGTH} samples."),
            "zero_rule": "A finite zero run estimate or a zero aggregate is an observed value.",
            "funding": funding, "signal": signal, "signal_unit": signal_unit, "characteristic": characteristic,
            "clock": "eligible_round_index", "segmentation": POLICIES[policy], "aggregation": method,
        }
        transition[change] = state[name] | {
            "definition": f"Destination minus origin {name} for a structurally eligible adjacent common link.",
            "null_rule": "Either endpoint is unavailable or the Float64 difference is unrepresentable.",
            "zero_rule": "The two available endpoint values are equal.",
            "state_feature": name,
        }
        state_coverage[f"contributing_runs__{name}"] = {
            "type": "int64", "nullable": False, "unit": "runs",
            "definition": f"Runs in the activity session producing a finite estimate for {name}.",
        }
        transition_coverage[f"availability__{name}"] = {
            "type": "int64", "nullable": False, "unit": "status_code",
            "definition": f"Availability of {name} at the origin and destination, with subtraction status.",
            "codes": {"0": "neither endpoint", "1": "origin only", "2": "destination only",
                      "3": "both endpoints with a finite difference", "4": "both endpoints with an invalid difference"},
        }
    state_coverage["financial_only"] = {
        "type": "bool", "nullable": False, "unit": "flag",
        "definition": "Common activity session with financial activity and no eligible rounds.",
    }
    state_coverage["available_characteristics"] = {
        "type": "int64", "nullable": False, "unit": "features", "definition": "Number of finite state features.",
    }
    transition_coverage["available_characteristics"] = {
        "type": "int64", "nullable": False, "unit": "features", "definition": "Number of finite transition features.",
    }
    return {"states": ("session_id", state), "transitions": ("transition_id", transition),
            "state_coverage": ("session_id", state_coverage), "transition_coverage": ("transition_id", transition_coverage)}


def _records(rows):
    return rows.to_pylist() if isinstance(rows, pa.Table) else list(rows)


def _as_table(spec, rows, arrays):
    key, fields = spec
    schema = _schema(key, fields)
    keys = [pa.array([row[name] for row in rows], type=pa.string()) for name in ("player_id", key)]
    columns = []
    for field, values in zip(list(schema)[2:], arrays, strict=True):
        mask = np.isnan(values) if pa.types.is_floating(field.type) else None
        columns.append(pa.array(values, mask=mask, type=field.type))
    return pa.Table.from_arrays(keys + columns, schema=schema)


@dataclass(frozen=True, slots=True)
class F2Matrices:
    tables: dict
    states: np.ndarray
    transitions: np.ndarray
    contributors: np.ndarray
    min_length: np.ndarray
    max_length: np.ndarray
    transition_availability: np.ndarray
    origin: np.ndarray
    destination: np.ndarray


def build_matrices(sessions, links, run_rows, policy, method):
    """Aggregate original run estimates and subtract finite common endpoint values."""
    specs = table_specs(policy, method)
    sessions = _records(sessions)
    eligible_links = [row for row in _records(links) if row["structurally_eligible"]]
    index = {(row["player_id"], row["session_id"]): i for i, row in enumerate(sessions)}
    if len(index) != len(sessions):
        raise ValueError("Common session keys must be unique")
    dimension = (len(sessions), len(_FEATURE_NAMES))
    states = np.full(dimension, np.nan)
    contributors = np.zeros(dimension, dtype=np.int64)
    min_length = np.zeros(dimension, dtype=np.int64)
    max_length = np.zeros(dimension, dtype=np.int64)
    grouped = defaultdict(list)
    for row in _records(run_rows):
        if policy not in row["policies"]:
            continue
        column_group = _GROUP_INDEX[row["funding_source"], row["signal"]]
        owner = (row["player_id"], row["session_id"])
        if owner not in index:
            raise ValueError("A cache run refers to a session outside the common generation")
        if row["status"] == "evaluated":
            grouped[index[owner], column_group].append(row)
    for (session, group), runs in grouped.items():
        for characteristic_index, characteristic in enumerate(CHARACTERISTICS):
            estimates = [(row[characteristic], row["finite_samples"]) for row in runs
                         if row[characteristic] is not None]
            if not estimates:
                continue
            column = group * len(CHARACTERISTICS) + characteristic_index
            values, counts = zip(*estimates, strict=True)
            if not all(map(isfinite, values)):
                raise ValueError("Cache estimates must be finite or null")
            value = aggregate_estimates(estimates, method)
            if value is None or not isfinite(value):
                raise ValueError("Finite catch22 estimates must have a finite weighted median")
            states[session, column] = value
            contributors[session, column] = len(counts)
            min_length[session, column] = min(counts)
            max_length[session, column] = max(counts)

    origin = np.array([index[(row["player_id"], row["from_session_id"])] for row in eligible_links], dtype=np.intp)
    destination = np.array([index[(row["player_id"], row["to_session_id"])] for row in eligible_links], dtype=np.intp)
    if not np.all(destination == origin + 1):
        raise ValueError("Eligible common links must connect adjacent sessions of one account")
    a, b = states[origin], states[destination]
    origin_finite, destination_finite = np.isfinite(a), np.isfinite(b)
    availability = origin_finite.astype(np.int64) + 2 * destination_finite
    with np.errstate(over="ignore", invalid="ignore"):
        transitions = b - a
    invalid = (availability == 3) & (
        ~np.isfinite(transitions) | ((transitions == 0) & (a != b))
    )
    availability[invalid] = 4
    transitions[invalid] = np.nan

    financial_only = np.asarray([row["financial_only"] for row in sessions], dtype=bool)
    tables = {
        "states": _as_table(specs["states"], sessions, states.T),
        "transitions": _as_table(specs["transitions"], eligible_links, transitions.T),
        "state_coverage": _as_table(specs["state_coverage"], sessions,
                                    (*contributors.T, financial_only, (contributors > 0).sum(axis=1))),
        "transition_coverage": _as_table(specs["transition_coverage"], eligible_links,
                                         (*availability.T, (availability == 3).sum(axis=1))),
    }
    return F2Matrices(tables, states, transitions, contributors, min_length, max_length, availability,
                      origin, destination)
