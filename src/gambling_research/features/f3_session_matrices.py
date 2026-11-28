"""Publishable F3 scores on the common activity-session and eligible-link keys."""

from collections.abc import Mapping, Sequence
import re

from .common_parquet import CommonGeneration
from .f3_v2_mining import Score
from .family_publication import encode_table


_TOKEN_COVERAGE = {
    "retained_events": ("Retained gaming and financial events in the activity envelope.", "events"),
    "retained_financial_events": ("Retained financial events in the activity envelope.", "events"),
    "leading_financial_events": ("Retained financial events before the first gaming round.", "events"),
    "trailing_financial_events": ("Retained financial events after the last gaming round.", "events"),
    "continuity_segments_with_tokens": ("Conservative session fragments containing retained events.", "fragments"),
    "gaming_blocks": ("Accepted gaming blocks within the activity session.", "blocks"),
}

_STATE_METRICS = {
    "presence": (
        "int64", "indicator",
        "One when at least one distinct start matches the frozen motif.",
        "No structural opportunity, or unresolved starts prevent establishing absence.",
        "All structural starts were evaluable and none matched.",
    ),
    "count": (
        "int64", "starts",
        "Number of distinct confirmed starts. The count is a lower bound when unresolved starts remain.",
        "No evaluable start is available.",
        "At least one start was evaluable and no start is confirmed.",
    ),
    "frequency": (
        "float64", "fraction",
        "Distinct confirmed starts divided by evaluable starts for the frozen motif.",
        "No evaluable start is available.",
        "At least one start was evaluable and no start is confirmed.",
    ),
}

_TRANSITION_METRICS = {
    "appearance": (
        "int64", "indicator",
        "One when the motif changes from established absence to confirmed presence.",
        "Either endpoint presence is unavailable.",
        "Both endpoint presences are available and the appearance condition is false.",
    ),
    "disappearance": (
        "int64", "indicator",
        "One when the motif changes from confirmed presence to established absence.",
        "Either endpoint presence is unavailable.",
        "Both endpoint presences are available and the disappearance condition is false.",
    ),
    "count_change": (
        "int64", "starts",
        "Destination minus origin observed count. A difference involving a lower bound need not equal the change in true totals.",
        "Either endpoint observed count is unavailable.",
        "Both available endpoint counts are equal.",
    ),
    "frequency_change": (
        "float64", "fraction",
        "Destination minus origin observed frequency using each endpoint's evaluable-start denominator.",
        "Either endpoint observed frequency is unavailable.",
        "Both available endpoint frequencies are equal.",
    ),
}


def _predictor(spec, motif):
    kind, unit, definition, null_rule, zero_rule = spec
    return {
        "type": kind, "unit": unit, "nullable": True, "definition": definition,
        "null_rule": null_rule, "zero_rule": zero_rule, "pattern_id": motif["id"],
        "tokens": list(motif["tokens"]), "modifier_position": motif["modifier_position"],
        "modifier": motif["modifier"],
    }


def _coverage(definition, *, kind="int64", unit="starts", nullable=False):
    return {"type": kind, "unit": unit, "nullable": nullable, "definition": definition}


def _endpoint_mask(definition):
    return _coverage(
        definition + " Bit 1 denotes the origin and bit 2 denotes the destination.",
        unit="endpoint mask",
    ) | {"allowed": [0, 1, 2, 3]}


def table_specs(vocabulary: Sequence[Mapping]) -> dict:
    """Declare the four ordered schemas for a frozen vocabulary."""
    labels = [motif["id"] for motif in vocabulary]
    if any(not isinstance(label, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", label) for label in labels):
        raise ValueError("Invalid frozen F3 pattern identifier")
    if len(set(labels)) != len(labels):
        raise ValueError("Duplicate frozen F3 pattern identifier")

    state_coverage = {
        "financial_only": _coverage("Accepted common session with no eligible gaming rounds.",
                                    kind="bool", unit="indicator"),
    }
    state_coverage.update({
        name: _coverage(definition, unit=unit, nullable=True)
        for name, (definition, unit) in _TOKEN_COVERAGE.items()
    })
    transition_coverage = {}
    for metric in _STATE_METRICS:
        state_coverage[f"patterns_with_available_{metric}"] = _coverage(
            f"Number of frozen patterns with a defined session {metric}.", unit="patterns",
        )
        transition_coverage[f"patterns_with_available_{metric}_pair"] = _coverage(
            f"Number of frozen patterns with defined {metric} at both endpoints.", unit="patterns",
        )

    states, transitions = {}, {}
    for label, motif in zip(labels, vocabulary, strict=True):
        for metric, spec in _STATE_METRICS.items():
            states[f"{label}_{metric}"] = _predictor(spec, motif)
            transition_coverage[f"{label}_{metric}_endpoints"] = _endpoint_mask(
                f"Endpoints with a defined {metric} for pattern {label}.",
            )
        for metric, spec in _TRANSITION_METRICS.items():
            transitions[f"{label}_{metric}"] = _predictor(spec, motif)
        state_coverage[f"{label}_structural_starts"] = _coverage(
            f"Starts with at least one structurally legal path of the length of pattern {label}.",
        )
        state_coverage[f"{label}_evaluable_starts"] = _coverage(
            f"Structural starts resolved as a match or nonmatch for pattern {label}."
        )
        state_coverage[f"{label}_unresolved_starts"] = _coverage(
            f"Structural starts that may match pattern {label} and have no confirmed matching path.",
        )
        state_coverage[f"{label}_count_is_lower_bound"] = _coverage(
            f"A defined count with unresolved starts for pattern {label}.", kind="bool", unit="indicator",
        )
        transition_coverage[f"{label}_count_lower_bound_endpoints"] = _endpoint_mask(
            f"Endpoints where the observed count for pattern {label} is a lower bound.",
        )
        for endpoint in ("origin", "destination"):
            transition_coverage[f"{label}_{endpoint}_unresolved_starts"] = _coverage(
                f"Unresolved starts in the {endpoint} session for pattern {label}.",
            )

    return {
        "states": ("session_id", states),
        "transitions": ("transition_id", transitions),
        "state_coverage": ("session_id", state_coverage),
        "transition_coverage": ("transition_id", transition_coverage),
    }


def _count_is_lower_bound(score: Score) -> bool:
    return score.count is not None and score.unresolved_starts > 0


def _endpoint_values(origin, destination):
    return int(origin is not None) + 2 * int(destination is not None)


def _state_rows(session, scores, labels, diagnostics):
    key = {field: session[field] for field in ("player_id", "session_id")}
    state = key.copy()
    coverage = key | {"financial_only": session["financial_only"]}
    coverage.update({name: diagnostics.get(name) for name in _TOKEN_COVERAGE})
    available = dict.fromkeys(_STATE_METRICS, 0)
    for label, score in zip(labels, scores, strict=True):
        structural, evaluable, unresolved = score.structural_starts, score.evaluable_starts, score.unresolved_starts
        if min(evaluable, unresolved) < 0 or structural != evaluable + unresolved:
            raise ValueError("F3 structural starts must partition into evaluable and unresolved starts")
        for metric in _STATE_METRICS:
            value = getattr(score, metric)
            state[f"{label}_{metric}"] = value
            available[metric] += value is not None
        coverage[f"{label}_structural_starts"] = structural
        coverage[f"{label}_evaluable_starts"] = evaluable
        coverage[f"{label}_unresolved_starts"] = unresolved
        coverage[f"{label}_count_is_lower_bound"] = _count_is_lower_bound(score)
    coverage.update({f"patterns_with_available_{metric}": count for metric, count in available.items()})
    return state, coverage


def _transition_rows(link, origin_scores, destination_scores, labels):
    key = {field: link[field] for field in ("player_id", "transition_id")}
    transition = key.copy()
    coverage = key.copy()
    available_pairs = dict.fromkeys(_STATE_METRICS, 0)
    for label, origin, destination in zip(labels, origin_scores, destination_scores, strict=True):
        presence = _endpoint_values(origin.presence, destination.presence)
        count = _endpoint_values(origin.count, destination.count)
        frequency = _endpoint_values(origin.frequency, destination.frequency)
        transition[f"{label}_appearance"] = int(origin.presence == 0 and destination.presence == 1) if presence == 3 else None
        transition[f"{label}_disappearance"] = int(origin.presence == 1 and destination.presence == 0) if presence == 3 else None
        transition[f"{label}_count_change"] = destination.count - origin.count if count == 3 else None
        transition[f"{label}_frequency_change"] = destination.frequency - origin.frequency if frequency == 3 else None
        for metric, mask in zip(_STATE_METRICS, (presence, count, frequency), strict=True):
            coverage[f"{label}_{metric}_endpoints"] = mask
            available_pairs[metric] += mask == 3
        coverage[f"{label}_count_lower_bound_endpoints"] = (
            int(_count_is_lower_bound(origin)) + 2 * int(_count_is_lower_bound(destination))
        )
        coverage[f"{label}_origin_unresolved_starts"] = origin.unresolved_starts
        coverage[f"{label}_destination_unresolved_starts"] = destination.unresolved_starts
    coverage.update({f"patterns_with_available_{metric}_pair": count for metric, count in available_pairs.items()})
    return transition, coverage


def build_matrices(
    common: CommonGeneration,
    vocabulary: Sequence[Mapping],
    scores_by_session: Mapping[str, Sequence[Score]],
    token_diagnostics: Mapping[str, Mapping] | None = None,
) -> tuple[dict, dict]:
    """Build four ordered Arrow tables without rediscovering or rematching motifs.

    The fixed tokenization diagnostics are nullable when callers lack
    token evidence. Other token diagnostics stay in the analytical evidence.
    """
    specs = table_specs(vocabulary)
    labels = [motif["id"] for motif in vocabulary]
    rows = {name: [] for name in specs}
    sessions = common.tables["sessions"].select(["player_id", "session_id", "financial_only"]).to_pylist()
    players = {session["session_id"]: session["player_id"] for session in sessions}
    if len(players) != len(sessions) or scores_by_session.keys() != players.keys():
        raise ValueError("F3 scores must cover exactly the common session keys")
    if token_diagnostics is not None and token_diagnostics.keys() != players.keys():
        raise ValueError("F3 token diagnostics must cover exactly the common session keys")

    for session in sessions:
        session_id = session["session_id"]
        diagnostics = token_diagnostics[session_id] if token_diagnostics is not None else {}
        state, coverage = _state_rows(session, scores_by_session[session_id], labels, diagnostics)
        rows["states"].append(state)
        rows["state_coverage"].append(coverage)

    links = common.tables["session_links"]
    eligible = links.filter(links["structurally_eligible"])
    projected = eligible.select(["player_id", "transition_id", "from_session_id", "to_session_id"])
    for link in projected.to_pylist():
        origin, destination = link["from_session_id"], link["to_session_id"]
        if players.get(origin) != link["player_id"] or players.get(destination) != link["player_id"]:
            raise ValueError("F3 transition endpoints must be common sessions of the link account")
        transition, coverage = _transition_rows(link, scores_by_session[origin], scores_by_session[destination], labels)
        rows["transitions"].append(transition)
        rows["transition_coverage"].append(coverage)

    return specs, {name: encode_table(*spec, rows[name]) for name, spec in specs.items()}
