"""Match the owner-approved F0, F1 and personal policies to Phase A evidence."""

from dataclasses import replace
from math import ceil

from audit.marker_candidates_f01 import FUNDINGS


PRIMARY = "PRIMARY_PILOT"
SENSITIVITY = "SENSITIVITY"
DEFERRED = "DEFERRED"


def _choice(disposition, reason, rule=None, **details):
    return {"disposition": disposition, "reason": reason, "rule": rule, **details}


def _rule(rules, *, rule_class=None, **criteria):
    if rule_class is not None:
        criteria["class"] = rule_class
    matches = [rule for rule in rules if all(rule.get(key) == value for key, value in criteria.items())]
    if len(matches) != 1:
        raise ValueError(f"Expected one authenticated Phase A rule matching {criteria}. Found {len(matches)}.")
    return matches[0]


def _tail(rules, operator=">"):
    return _rule(rules, weighting="account", percentile=90, conditioning="all", operator=operator)


def _recorded(rules):
    return _rule(rules, reporting_reference=True)


def _renamed(definition, concept):
    return {"concept_id": concept, "marker_id": definition["marker_id"].replace(definition["concept_id"], concept)}


def _select_f0(definition, suffix, rules):
    marker_id, concept = definition["marker_id"], definition["concept_id"]
    if definition["scope"] == "history":
        median_or_nonstake = ".mean." not in marker_id
        if median_or_nonstake and suffix[-1] == "absolute":
            primary = suffix[-2] == "prior5"
            return _choice(
                PRIMARY if primary else SENSITIVITY,
                "Compare with the median over at least five strictly earlier eligible sessions." if primary else
                "Compare the stricter ten- or twenty-session historical minimum.",
                _recorded(rules),
                definition_updates={
                    "source": [*definition["source"], "first_event_position", "last_event_position"],
                    "null_conditions": ["Ineligible current descriptor", "Fewer than the required earlier eligible sessions"],
                },
            )
        return _choice(SENSITIVITY, "Retain Phase A evidence for a mean-stake reference or a positive-denominator relative comparison.")
    if concept == "LONG_SESSION":
        return _choice(
            PRIMARY, "Owner-approved 90-minute recorded activity envelope, including financial-only observations.",
            {"candidate_id": None, "marker_id": marker_id, "class": "fixed", "threshold": 5400,
             "operator": ">=", "units": "seconds", "stability": None},
            comparisons=[rule for rule in rules if rule["class"] == "fixed"],
            definition_updates={"positive_rule": "Finite recorded activity duration is at least 5,400 seconds.",
                                "negative_rule": "Finite recorded activity duration is below 5,400 seconds."},
        )
    if concept in {"HIGH_PLAY_INTENSITY", "HIGH_STAKE"}:
        principal = "min5" not in suffix and "mean" not in suffix
        options = {}
        if concept == "HIGH_STAKE":
            options["definition_updates"] = {
                "positive_rule": "The eligible published nominal EUR median strictly exceeds the threshold and is positive.",
                "limitations": definition["limitations"] +
                " The median uses the verified fixed-FX state publication at cent precision.",
            } if "mean" not in suffix else {}
        return _choice(
            PRIMARY if principal else SENSITIVITY,
            "Use the strict equal-account discovery P90 at the accepted one-round minimum." if principal else
            "Compare the five-round minimum or the alternative mean-stake measurement.",
            _tail(rules),
            comparisons=[rule for rule in rules if rule["class"] == "fixed"],
            **options,
        )
    if concept.startswith("SESSION_DURATION_"):
        updates = {"source": [*definition["source"], "session_duration_seconds"]} if suffix != ["absolute"] else {}
        return _choice(
            PRIMARY if suffix == ["hybrid900"] else SENSITIVITY,
            "Require both the signed 15-minute band and the signed 25% relative band." if suffix == ["hybrid900"] else
            "Compare larger hybrid, absolute-only or relative-only duration bands.",
            _recorded(rules),
            definition_updates=updates,
        )
    if suffix == ["relative"]:
        direction = 1 if "INCREASE" in concept else -1
        renamed = _renamed(definition, concept.replace("BET_", "MEAN_STAKE_")) if concept.startswith("BET_") else {}
        return _choice(
            PRIMARY, "Select the signed 25% change from the positive origin under the accepted funding-specific F0 endpoint policy.",
            _rule(rules, threshold=direction * .25, rule_class="relative"),
            definition_updates=renamed | {"source": [*definition["source"], "zero_origin_relative_features"]},
            comparisons=[rule for rule in rules if rule["class"] == "relative" and abs(rule["threshold"]) != .25],
        )
    return _choice(SENSITIVITY, "Keep absolute endpoint changes as a distinct Phase A comparison.")


def _loss_updates(definition):
    funding = definition["funding"]
    sources = [*definition["source"], f"{funding}_left_censored_loss_runs"]
    return {
        "source": sources,
        "positive_rule": "An observed run reaches the threshold, including a censored run with sufficient observed length.",
        "negative_rule": "Eligible observed rounds, observed maximum below threshold and no observed left- or right-censored loss run that could reach it.",
        "null_conditions": [*definition["null_conditions"], "Unresolved shorter observed left- or right-censored loss run"],
        "minimum_evidence": "At least one eligible funding round. A below-threshold maximum also requires resolved run evidence.",
    }


def _select_loss(definition, rules):
    fixed = _rule(rules, threshold=10, rule_class="fixed")
    if not fixed["discovery"]["evaluable"]:
        raise ValueError("The fixed ten-round loss rule has no authenticated discovery evidence.")
    supported = fixed["discovery"]["positive_accounts"] > 0
    updates = _loss_updates(definition)
    inclusive = _tail(rules, ">=")
    integer_threshold = ceil(inclusive["threshold"])
    if integer_threshold != inclusive["threshold"]:
        raise ValueError("An empirical quantile of integer loss-run lengths must have an integer cutoff.")
    common = {
        "phase_a_counts_comparable": False,
        "evidence_override": "loss_run_censoring",
        "calibration_support": "Use all evaluable observed loss-run maxima for calibration. Diagnose unresolved censoring after the threshold is fixed.",
    }
    return _choice(
        PRIMARY if supported else DEFERRED,
        "Select the descriptive ten-round cutoff after reviewing discovery and application support." if supported else
        "The ten-round rule has no observed discovery positives in this funding scope. Retain its evidence for owner review.",
        fixed,
        definition_updates=updates,
        **common,
        additional=[_choice(
            PRIMARY,
            "Select the inclusive, integer equal-account P90 under the separately funded observed-run estimand.",
            inclusive | {"threshold": integer_threshold},
            definition_updates=updates | _renamed(definition, "LONG_LOSS_STREAK"),
            comparisons=[_tail(rules)],
            **common,
        )],
    )


def _select_destination(definition, suffix, rules):
    context, statistic, width = suffix
    if statistic == "relative":
        return _choice(SENSITIVITY, "Keep the positive-denominator relative deviation as a separate historical comparison.")
    rule = _recorded(rules)
    supported = rule["discovery"]["evaluable_accounts"] >= 10
    window = f"rounds_{width.removeprefix('rounds')}_"
    updates = {"source": [*definition["source"], "prior_median_eur", "prior_p95_eur", "prior_p25_eur",
                          "prior_p75_eur", window + "inside_prior_iqr"]}
    if width != "rounds1":
        renamed = "DESTINATION_GAME_PERSISTENCE_ABOVE_PRIOR_P95"
        updates |= _renamed(definition, renamed)
    reason = f"Use verified {context.replace('_', ' ')} opportunities and the frozen game/funding reference."
    if not supported:
        reason = "Retain the historical evidence with fewer than ten evaluable discovery accounts in this context and funding scope."
    return _choice(PRIMARY if supported else DEFERRED, reason, rule, definition_updates=updates)


def _select_f1(definition, suffix, rules):
    concept, funding = definition["concept_id"], definition["funding"]
    if not rules:
        if suffix == ["any_above_magnitude"]:
            return _choice(DEFERRED, "Phase A means and signed counts cannot resolve per-trigger magnitudes.")
        return _choice("UNSUPPORTED", "No executable Phase A descriptor supports this rule.")
    if definition["scope"] == "history":
        return _select_destination(definition, suffix, rules)
    if concept == "LOSS_STREAK":
        return _select_loss(definition, rules)
    if "AFTER_LOSS" in concept or concept == "BIG_WIN":
        return _choice(
            PRIMARY if not suffix else SENSITIVITY,
            "Use the accepted positive-stake tenfold gross payout or the one-round financial chronology rule." if not suffix else
            "Retain longer observed loss prefixes as sensitivity evidence.",
            _recorded(rules),
        )
    if concept.startswith("POST_"):
        if suffix[-1] == "any_positive":
            return _choice(SENSITIVITY, "Keep the existential response sign separate from the aggregate mean.")
        zero = _rule(rules, threshold=0, operator=">", rule_class="relative")
        representative = suffix[-1] == "min1"
        supported = zero["discovery"]["evaluable"] > 0
        updates = _renamed(definition, concept.replace("ESCALATION", "MEAN_STAKE_RESPONSE_INCREASE"))
        if suffix[0] == "matched_prepost":
            trigger = "loss" if concept.startswith("POST_LOSS") else "win"
            prefix = f"{funding}_game_{trigger}_"
            updates["source"] = [*definition["source"], prefix + "matched_prepost_windows",
                                 prefix + "matched_prepost_positive_denominator"]
        return _choice(
            (PRIMARY if representative else SENSITIVITY) if supported else DEFERRED,
            ("Use a positive mean over comparable complete responses with the accepted ten-round horizon." if representative else
             "Compare the three-complete-response minimum.") if supported else
            "No evaluable complete discovery response in this funding scope.",
            zero,
            definition_updates=updates,
            comparisons=[rule for rule in rules if rule["class"] == "relative" and rule["threshold"] > 0],
        )
    if concept.startswith("PACE_"):
        operator = ">" if "INCREASE" in concept else "<"
        zero = _rule(rules, threshold=0, operator=operator, rule_class="relative")
        trigger = suffix[-1].upper()
        updates = _renamed(definition, f"POST_{trigger}_MEAN_{concept.replace('PACE_', 'PACE_RESPONSE_')}")
        if definition["scope"] == "state":
            updates["source"] = [*definition["source"], f"{funding}_{trigger.lower()}_triggers"]
        supported = zero["discovery"]["evaluable"] > 0
        return _choice(
            PRIMARY if supported else DEFERRED,
            "Use the accepted paired loss- or win-triggered mean pace response and its verified endpoint difference." if supported else
            "No evaluable paired discovery pace response in this funding scope.",
            zero,
            definition_updates=updates,
            comparisons=[rule for rule in rules if rule["class"] == "relative" and rule["threshold"] != 0],
        )
    if concept.startswith(("CROSS_GAME_STAKE_", "SAME_GAME_STAKE_")) or concept == "GAME_SWITCH":
        structural = suffix in ([], ["primary"])
        rule = _recorded(rules)
        supported = rule["discovery"]["evaluable"] > 0
        updates = {}
        if concept.startswith("CROSS_GAME_STAKE_"):
            prefix = f"{funding}_game_adjacent_cross_game_{suffix[0]}_"
            updates["source"] = [*definition["source"], prefix + "unavailable", prefix + "both"]
        return _choice(
            (PRIMARY if structural else SENSITIVITY) if supported else DEFERRED,
            ("Use the approved signed within-game comparison or the signed inclusive EUR and relative cross-game comparison." if structural else
             "Compare the lesser joint band or five comparable pairs.") if supported else
            "No evaluable discovery pair in this funding scope.",
            rule, definition_updates=updates,
        )
    if concept == "GAME_COMPOSITION_SHIFT":
        return _choice(PRIMARY, "Disjoint observed game sets with covered funding-specific play at both endpoints.",
                       _rule(rules, threshold=0, operator="<=", rule_class="fixed"))
    if concept.startswith("GAME_CONTROLLED_STAKE_"):
        sign = 1 if concept.endswith("INCREASE") else -1
        return _choice(
            SENSITIVITY, "Compare 25% at the structural, 50% and 80% shared-game coverage conditions. The principal support floor remains open.",
            _rule(rules, threshold=sign * .25, rule_class="relative"),
        )
    if concept == "OBSERVED_STAKE_MOVEMENT":
        return _choice(SENSITIVITY, "Compare exact native movement with the game-conditioned directional measures.")
    raise ValueError(f"No Phase B disposition for Phase A F1 concept {concept}")


def select(definitions, cards, rules_by_marker):
    """Return one disposition per F0/F1 Phase A definition, with rule-level refinements."""
    selections = {}
    for marker_id, definition in definitions.items():
        family = definition["family"]
        if family not in {"F0", "F1"}:
            continue
        _, _, _, funding, *suffix = marker_id.split(".")
        if funding not in {*FUNDINGS, "all"} or definition["funding"] != funding:
            raise ValueError(f"Unexpected funding scope for {marker_id}")
        rules = rules_by_marker.get(marker_id, ())
        selection = (_select_f0 if family == "F0" else _select_f1)(definition, suffix, rules)
        selections[marker_id] = selection | {"phase_a_disposition": cards[marker_id]["proposed_disposition"]}
    return selections


def adapt(marker_id, marker, pilot, rule=None):
    """Keep a confirmed observed loss run even if its continuation is censored."""
    if not marker_id.startswith(("F1.state.LOSS_STREAK.", "F1.state.LONG_LOSS_STREAK.")):
        return marker
    if rule is None or rule["operator"] not in {">=", ">"}:
        raise ValueError("A loss-run marker requires the exact frozen upper-tail comparison.")
    funding = marker.definition["funding"]
    coverage = pilot.inputs["F1"]["state_coverage"]
    left = coverage[f"{funding}_left_censored_loss_runs"]
    right = coverage[f"{funding}_right_censored_loss_runs"]
    if not left.index.equals(marker.values.index) or left.isna().any() or right.isna().any():
        raise ValueError("Loss-run censoring coverage is incomplete or misaligned.")
    cutoff = rule["threshold"]
    below = marker.values.lt(cutoff) if rule["operator"] == ">=" else marker.values.le(cutoff)
    unresolved = below & (left.gt(0) | right.gt(0))
    supporting = marker.supporting | {
        "null_reasons": marker.supporting["null_reasons"] | {"Unresolved shorter observed left- or right-censored loss run": unresolved},
        "support_evidence": marker.supporting["support_evidence"] | {"left-censored loss runs": left},
    }
    return replace(marker, values=marker.values.mask(unresolved), supporting=supporting)
