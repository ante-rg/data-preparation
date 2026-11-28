"""Select Phase B sequence and latent-state markers from the reviewed evidence."""

from dataclasses import replace

from audit.marker_candidates_f234 import (
    F4_VARIANTS,
    _F4_PUBLISHED_FUNDING,
    _f4_hypothesis,
    _model_identity,
)
from gambling_research.features.f2_session_cache import MINIMUM_RUN_LENGTH
from gambling_research.features.f2_session_matrices import VARIANTS
from gambling_research.features.f2_session_signals import POLICIES


def _rule(rules, **conditions):
    matching = [rule for rule in rules if all(rule.get(key) == value for key, value in conditions.items())]
    if len(matching) != 1:
        raise ValueError(f"Expected one reviewed Phase A rule for {conditions}, found {len(matching)}")
    return matching[0]


def _f2(definition, rules):
    if definition["scope"] == "history":
        return {"disposition": "DEFERRED", "reason": "Personal F2 requires wider Training reference coverage.",
                "rule": _rule(rules, operator=">", threshold=0)}
    upper = definition["direction"] == "upper"
    conditions = {
        "operator": ">" if upper else "<",
        "percentile": 90 if upper else 10,
        "conditioning": definition.get("conditioning", "all"),
    }
    rule = _rule(rules, weighting="account", **conditions)
    if definition["funding"] == "MIXED":
        return {"disposition": "UNSUPPORTED", "reason": "Published MIXED descriptors are unavailable.",
                "rule": rule}
    state = definition["scope"] == "state"
    if definition["concept_id"] == "NORMALIZED_STAKE_CHANGE_STEP_RATE":
        signal, characteristic = "stake_change", "MD_pNN_pnn40"
    else:
        signal, characteristic = "stake", "FC_LocalSimple_mean3_stde"
    funding = definition["funding"]
    column = f"{funding}_{signal}__{characteristic}"
    source_fields = [
        f"state_coverage.contributing_runs__{column}",
        f"common.sessions.{funding.lower()}_round_count",
        "common.sessions.eligible_round_count",
    ]
    if state:
        source_fields.insert(0, f"states.{column}")
    else:
        source_fields += [f"transitions.abs_change__{column}", f"transition_coverage.availability__{column}",
                          "common.adjacent_links.from_session_id", "common.adjacent_links.to_session_id"]
    policy, aggregation = VARIANTS[definition["representation"].removeprefix("F2-")]
    definition_updates = {
        "signal": signal, "characteristic": characteristic, "segmentation": POLICIES[policy],
        "aggregation": aggregation, "clock": "eligible_round_index", "source_fields": source_fields,
        "minimum_finite_run_samples": MINIMUM_RUN_LENGTH,
        "minimum_scoreable_runs": 2 if definition["marker_id"].endswith(".min2runs") else 1,
    }
    if state:
        definition_updates["concept_id"] = f"HIGH_{definition['concept_id']}"
    comparisons = [
        _rule(rules, weighting="observation", **conditions),
        next(candidate for candidate in rules if candidate["class"] == "fixed"),
    ]
    if rule["threshold"] is None or rule["stability"]["flags"]:
        return {"disposition": "DEFERRED", "reason": "The requested Phase A tail fails a calibration screen.",
                "rule": rule, "comparisons": comparisons, "definition_updates": definition_updates}
    if definition["marker_id"].endswith(".min2runs"):
        return {"disposition": "SENSITIVITY", "reason": "Additional contributing-run requirement.",
                "rule": rule, "comparisons": comparisons, "definition_updates": definition_updates}
    return {"disposition": "PRIMARY_PILOT",
            "reason": "The equal-account signed or upper-tail threshold passes the Phase A discovery screens.",
            "rule": rule, "comparisons": comparisons, "definition_updates": definition_updates}


def _f3(definition, rules):
    if "motif" not in definition:
        return {"disposition": "UNSUPPORTED", "reason": definition["null_conditions"]}
    rule = _rule(rules, operator="==", threshold=1)
    if definition["marker_id"].endswith(".min5starts"):
        return {"disposition": "SENSITIVITY", "reason": "Applies the exploratory five-start requirement.",
                "rule": rule}
    if definition["equivalent_in_pilot_to"]:
        return {"disposition": "ALIAS",
                "reason": "The corresponding primary variant has the same frozen vocabulary and numerical payloads on this pilot.",
                "rule": rule}
    return {"disposition": "PRIMARY_PILOT",
            "reason": "A named Phase A motif with an exact published indicator under the selected vocabulary.",
            "rule": rule}


def _f4_source_fields(definition):
    state_number = definition["frozen_model_state"]
    occupancy = state_number is not None
    column = f"f4__state_{state_number}_occupancy" if occupancy else "f4__switch_rate"
    coverage = ["state_coverage.eligible_rounds", "state_coverage.frozen_model_sha256"]
    if definition["funding"] != _F4_PUBLISHED_FUNDING:
        coverage.append(f"state_coverage.{definition['funding'].lower()}_eligible_rounds")
    if definition["scope"] == "state":
        return [f"states.{column}", *coverage, "state_coverage.scoreable", "state_coverage.modeled_rounds",
                *([] if occupancy else ["state_coverage.within_fragment_edges"])]
    if not occupancy:
        coverage += ["transition_coverage.origin_within_fragment_edges",
                     "transition_coverage.destination_within_fragment_edges"]
    return [f"transitions.{column}_change", *coverage, "transition_coverage.scoreable",
            "transition_coverage.frozen_model_sha256", f"transition_coverage.{column}_endpoints",
            "transition_coverage.origin_modeled_rounds", "transition_coverage.destination_modeled_rounds",
            "common.adjacent_links.from_session_id", "common.adjacent_links.to_session_id"]


def _f4_stronger(definition, rule, minimum_edges=None):
    ident = definition["marker_id"].rsplit(".min", 1)[0] + ".min50rounds.halfcoverage"
    if minimum_edges == 1:
        ident += ".positiveedges"
    state = definition["scope"] == "state"
    support = "At least 50 modeled rounds and at least half of eligible rounds modeled"
    if minimum_edges is not None:
        support += f", with at least {minimum_edges} within-fragment decoded edge(s)"
    support += " in the session." if state else " independently at each endpoint."
    return {
        "disposition": "PRIMARY_PILOT" if minimum_edges is None else "DEFERRED",
        "reason": (
            "Applies the approved 50-round and half-coverage floors to the exact frozen occupancy descriptor."
            if minimum_edges is None else
            "Descriptive switching support comparison. Owner selection of a minimum decoded-edge count remains open."
        ),
        "rule": {
            "candidate_id": f"{ident}/phase-b-fixed", "marker_id": ident,
            "class": "hybrid", "threshold": rule["threshold"], "operator": rule["operator"],
            "units": definition["units"],
        },
        "phase_a_counts_comparable": False,
        "definition_updates": {
            "marker_id": ident, "minimum_modeled_rounds": 50,
            "minimum_eligible_round_fraction": 0.5, "minimum_modeled_edges": minimum_edges,
            "minimum_evidence": support, "source_fields": _f4_source_fields(definition),
        },
    }


def _f4(definition, rules):
    if definition["representation"] not in F4_VARIANTS:
        return {"disposition": "UNSUPPORTED",
                "reason": "F4-B1 remains diagnostic without a successful frozen model publication."}
    if definition["scope"] == "history":
        return {"disposition": "DEFERRED", "reason": "Personal F4 requires wider Training reference coverage.",
                "rule": _rule(rules, operator=">", threshold=0)}

    threshold = 0.75 if definition["concept_id"] == "STATE_OCCUPANCY_HIGH" else 0.10
    lower = definition["direction"] == "lower"
    rule = _rule([candidate for candidate in rules if candidate["class"] in {"fixed", "hybrid"}],
                 threshold=-threshold if lower else threshold, operator="<=" if lower else ">=")
    occupancy = definition["frozen_model_state"] is not None
    strong = definition["minimum_modeled_rounds"] == 50 and definition["minimum_eligible_round_fraction"] == 0.5
    base = definition["minimum_modeled_rounds"] == 5 and definition["funding"] == _F4_PUBLISHED_FUNDING
    result = {
        "disposition": "SENSITIVITY",
        "reason": "The Phase A support variant is retained for comparison under the same frozen model.",
        "rule": rule,
    }
    if occupancy:
        if strong:
            result.update(disposition="PRIMARY_PILOT",
                          reason="The approved occupancy threshold and both coverage floors match Phase A exactly.")
        elif base and not (definition["representation"] == "F4-A2"
                           and definition["scope"] == "state" and definition["frozen_model_state"] == 2):
            result["additional"] = [_f4_stronger(definition, rule)]
    elif strong:
        result.update(disposition="DEFERRED",
                      reason="The 50-round and half-coverage comparison uses the Phase A four-edge floor. "
                             "The principal minimum decoded-edge count remains an owner decision.",
                      additional=[_f4_stronger(definition, rule, minimum_edges=1)])
    elif base and not (definition["representation"] == "F4-A2" and definition["scope"] == "state"):
        result["additional"] = [
            _f4_stronger(definition, rule, minimum_edges=4),
            _f4_stronger(definition, rule, minimum_edges=1),
        ]
    result["definition_updates"] = {"source_fields": _f4_source_fields(definition),
                                    "minimum_modeled_edges": None if occupancy else 4}
    return result


def select(definitions, cards, rules_by_marker):
    """Map every reviewed F2, F3 and F4 definition to its pilot disposition."""
    selectors = {"F2": _f2, "F3": _f3, "F4": _f4}
    selected = {}
    for ident, definition in definitions.items():
        family = definition["family"]
        if family in selectors:
            if ident not in cards:
                raise ValueError(f"Reviewed Phase A decision card is absent: {ident}")
            selected[ident] = selectors[family](definition, rules_by_marker.get(ident, ()))
    return selected


def adapt(marker_id, marker, pilot, rule):
    """Use original frozen descriptors when stronger policy support has to be evaluated."""
    definition = marker.definition
    if definition["family"] != "F4" or marker_id == definition["marker_id"]:
        return marker
    variant = definition["representation"]
    data = pilot.inputs[variant]
    identity = _model_identity(data)
    if identity[0] != definition["frozen_model_sha256"]:
        raise ValueError(f"Phase B F4 model identity changed: {variant}")
    scope = definition["scope"]
    evidence, values = _f4_hypothesis(
        pilot.inputs, variant, identity, scope, state_number=definition["frozen_model_state"],
        direction=definition["direction"], minimum_rounds=50, half_coverage=True,
    )
    if definition["minimum_modeled_edges"] == 1:
        # A modeled fragment has at least five rounds and contributes at least four edges.
        # Verify the implied equivalence directly where the stronger round and coverage floors hold.
        support = evidence["support_evidence"]
        sides = ("",) if scope == "state" else ("origin_", "destination_")
        for side in sides:
            edges = support[f"{side}within_fragment_edges"]
            enough = (support[f"{side}modeled_rounds"].ge(50)
                      & support[f"{side}modeled_round_fraction"].ge(0.5))
            if (enough & edges.gt(0) & edges.lt(4)).any():
                raise ValueError(f"Frozen fragment coverage contradicts the decoded-edge minimum: {variant}")
    return replace(marker, values=values, supporting={
        key: evidence[key] for key in ("null_reasons", "support_evidence")
    })
