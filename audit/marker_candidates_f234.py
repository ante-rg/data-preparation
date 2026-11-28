"""Provisional F2, F3 and F4 markers from authenticated Training publications."""

import numpy as np
import pandas as pd

from gambling_research.features.f2_session_cache import MINIMUM_RUN_LENGTH
from gambling_research.features.f4_data import MIN_MODELED_ROUNDS
from gambling_research.features.f4_session_fit import _digest as frozen_digest


F2_VARIANTS = tuple(f"F2-{policy}{weight}" for policy in "AB" for weight in (1, 2, 3))
F3_VARIANTS = tuple(f"F3-{policy}{number}" for policy in "AB" for number in (1, 2, 3, 4))
F3_SENSITIVITY = {f"{variant}-S": variant for variant in F3_VARIANTS if variant.startswith("F3-B")}
F4_VARIANTS = ("F4-A1", "F4-A2", "F4-B2")
FUNDINGS = ("REAL", "BONUS", "MIXED")

_PNN = "NORMALIZED_STAKE_CHANGE_STEP_RATE"
_RESIDUAL = "NORMALIZED_STAKE_FORECAST_ERROR_DISPERSION"
_F2_DESCRIPTORS = {
    _PNN: (
        "stake_change", "MD_pNN_pnn40", "fraction",
        "At each compatible round with a positive preceding stake, x equals current stake / preceding "
        "stake − 1. Within each finite run z = (x − mean(x)) / sample SD(x). The run statistic is "
        "count(|z[i] − z[i−1]| > 0.04) / (n−1).",
        "The internal 0.04 constant is in run-standardized units. The statistic describes "
        "successive movements in the stake-change signal, with direction discarded within each run. "
        "The aggregated run fractions do not give the pooled fraction of round pairs or a raw-money threshold.",
    ),
    _RESIDUAL: (
        "stake", "FC_LocalSimple_mean3_stde", "normalized stake units",
        "Within each finite native-stake run z = (stake − mean(stake)) / sample SD(stake). "
        "For i from 3 to n−1, residual[i] = z[i] − mean(z[i−3:i]). Take the sample SD of those residuals.",
        "This describes dispersion of one-step forecast errors after within-run standardization. "
        "Absolute stake variance in native units or nominal EUR is outside the source statistic.",
    ),
}

_F2_WEIGHTING = {
    "unweighted": "one equal weight per finite run estimate",
    "sample_count": "the finite sample count of each contributing run as weight",
    "sqrt_count": "the square root of the finite sample count of each contributing run as weight",
}
_F2_SOURCES = (
    "https://pypi.org/project/pycatch22/1.0.2/",
    "https://raw.githubusercontent.com/DynamicsAndNeuralSystems/catch22/main/C/FC_LocalSimple.c",
    "https://raw.githubusercontent.com/DynamicsAndNeuralSystems/catch22/v1.1.0/C/stats.c",
)


def _definition(variant, scope, concept, funding, *, source, formula, direction, units, opportunity,
                minimum_evidence, positive_rule, negative_rule, null_conditions, limitations, owner_decision,
                suffix="", disposition="Multiple viable candidates", **details):
    return {
        "marker_id": ".".join(filter(None, [variant, scope, concept, funding.lower(), suffix])),
        "concept_id": concept,
        "family": variant.split("-")[0],
        "representation": variant,
        "scope": scope,
        "funding": funding,
        "source": source,
        "formula": formula,
        "direction": direction,
        "units": units,
        "opportunity": opportunity,
        "minimum_evidence": minimum_evidence,
        "positive_rule": positive_rule,
        "negative_rule": negative_rule,
        "null_conditions": null_conditions,
        "historical_dependency": None,
        "availability": (
            "Available retrospectively at completion of the admitted activity session and its "
            "required inputs." if scope == "state" else
            "Available retrospectively after completion of the destination activity session and both "
            "endpoints' required inputs."
        ) + " Point-in-time availability of provider-derived records is unverified.",
        "limitations": limitations,
        "disposition": disposition,
        "owner_decision": owner_decision,
        **details,
    }


def _fixed(bounds, direction):
    operator = ">=" if direction == "upper" else "<="
    return [{"threshold": bound, "operator": operator, "class": "fixed"} for bound in bounds]


def _finite(series):
    values = series.astype("Float64").astype(float)
    return values.where(np.isfinite(values))


def _common_links(inputs):
    common = inputs["common"]
    links = common.get("session_links") if "session_links" in common else common["adjacent_links"]
    if "structurally_eligible" in links:
        links = links.loc[links["structurally_eligible"]]
    return links


def _endpoint(values, links, endpoint):
    lookup = pd.MultiIndex.from_arrays(
        [links.index.get_level_values("player_id"), links[endpoint]], names=values.index.names,
    )
    if not lookup.isin(values.index).all():
        raise ValueError("Common link endpoint is outside its account's state keys")
    result = values.reindex(lookup)
    result.index = links.index
    return result


def _endpoint_pair(values, links):
    return _endpoint(values, links, "from_session_id"), _endpoint(values, links, "to_session_id")


def _f2_hypothesis(inputs, variant, descriptor, funding, scope, *, minimum_runs=1, direction="upper"):
    data = inputs[variant]
    configuration = data["manifest"]["configuration"]
    sessions = inputs["common"]["sessions"]
    signal, characteristic, units, math, limits = _F2_DESCRIPTORS[descriptor]
    col = f"{funding}_{signal}__{characteristic}"
    runcol = f"contributing_runs__{col}"
    runs = data["state_coverage"][runcol]
    funding_rounds = sessions[f"{funding.lower()}_round_count"]
    state = scope == "state"
    opportunity = "An eligible nonconstant finite run of the named funding, signal and segmentation."
    minimum_evidence = (
        f"At least {minimum_runs} finite characteristic estimate(s) from eligible nonconstant runs "
        f"of at least {MINIMUM_RUN_LENGTH} finite samples per "
        + ("session." if state else "endpoint.")
    )
    descriptor_math = (
        f"{math} Aggregate the finite run estimates by median using "
        f"{_F2_WEIGHTING[configuration['aggregation']]}. At an exact half-weight tie, "
        f"use the midpoint of the adjacent estimates. Segmentation: {configuration['segmentation']}."
    )
    if state:
        concept = descriptor
        expressed = "The supported session statistic"
        source = f"states.{col}; state_coverage.{runcol}"
        formula = descriptor_math
        no_rounds = sessions["eligible_round_count"].eq(0)
        wrong_funding = funding_rounds.eq(0)
        support = runs.ge(minimum_runs)
        supporting = {"scoreable_runs": runs}
        values = _finite(data["state"][col]).where(support & ~no_rounds & ~wrong_funding)
        bounds = (0.75, 0.90) if descriptor == _PNN else (0.75, 1.0)
        related_concept = "FREQUENT_LARGE_STAKE_CHANGES" if descriptor == _PNN else "HIGH_STAKE_VARIABILITY"
    else:
        concept = "NORMALIZED_STAKE_FORECAST_ERROR_DISPERSION_" + (
            "INCREASE" if direction == "upper" else "DECREASE"
        )
        expressed = "The supported signed destination-minus-origin difference"
        links = _common_links(inputs)
        if not data["transition"].index.equals(links.index):
            raise ValueError("F2 transition keys differ from the eligible common links")
        available = data["transition_coverage"][f"availability__{col}"].eq(3)
        left_runs, right_runs = _endpoint_pair(runs, links)
        left_funding, right_funding = _endpoint_pair(funding_rounds, links)
        left_count, right_count = _endpoint_pair(sessions["eligible_round_count"], links)
        no_rounds = left_count.eq(0) | right_count.eq(0)
        wrong_funding = left_funding.eq(0) | right_funding.eq(0)
        support = left_runs.ge(minimum_runs) & right_runs.ge(minimum_runs)
        supporting = {"origin_scoreable_runs": left_runs, "destination_scoreable_runs": right_runs}
        source = (
            f"transitions.abs_change__{col}; transition_coverage.availability__{col}; "
            f"linked state_coverage.{runcol}"
        )
        formula = (
            "Subtract the origin statistic from the destination statistic under the same frozen "
            f"definition. Each endpoint: {descriptor_math} The published abs_change prefix refers "
            "to units of the original descriptor. Signed differences are retained."
        )
        values = _finite(data["transition"][f"abs_change__{col}"]).where(support & available & ~no_rounds & ~wrong_funding)
        bounds = (0.25, 0.50) if direction == "upper" else (-0.25, -0.50)
        related_concept = "STAKE_VARIABILITY_SHIFT"
    null = values.isna()
    definition = _definition(
        variant, scope, concept, funding, source=source, formula=formula, direction=direction, units=units,
        opportunity=opportunity if state else f"An eligible adjacent common link with an opportunity at both endpoints. {opportunity}",
        minimum_evidence=minimum_evidence,
        positive_rule=f"{expressed} satisfies the selected threshold comparison.",
        negative_rule=f"{expressed} is available and fails the selected threshold comparison.",
        null_conditions="No eligible rounds, funding absent, too few scoreable runs, or a nonfinite or unavailable descriptor.",
        limitations=limits + " Results describe only scoreable recorded runs on the eligible round index.",
        owner_decision="Choose a provisional threshold band and contributing-run minimum, or defer calibration with sparse funding.",
        suffix=f"min{minimum_runs}runs", fixed=_fixed(bounds, direction), calibrate=True,
        related_concept_id=related_concept,
        alternatives="Other retained segmentation and weighted-median variants, plus a contributing-run support sensitivity.",
        **({"conditioning": "positive" if direction == "upper" else "negative"} if not state else {}),
        null_reasons={
            "no_structural_opportunity": null & no_rounds,
            "incompatible_funding": null & ~no_rounds & wrong_funding,
            "insufficient_scoreable_runs": null & ~wrong_funding & ~support,
            "missing_required_inputs": null & ~wrong_funding & support,
        },
        support_evidence=supporting,
        characteristic_references=list(_F2_SOURCES),
    )
    return definition, values


def _f2(inputs):
    for variant in F2_VARIANTS:
        for funding in FUNDINGS:
            for descriptor in _F2_DESCRIPTORS:
                candidate = _f2_hypothesis(inputs, variant, descriptor, funding, "state")
                yield candidate
                if variant == "F2-A2" and funding == "REAL":
                    yield _f2_hypothesis(inputs, variant, descriptor, funding, "state", minimum_runs=2)
                    if descriptor == _PNN:
                        from audit.marker_phase_a_stats import personal_candidates

                        yield from personal_candidates(*candidate, inputs["common"]["sessions"])
            for direction in ("upper", "lower"):
                yield _f2_hypothesis(inputs, variant, _RESIDUAL, funding, "transition", direction=direction)
                if variant == "F2-A2" and funding == "REAL":
                    yield _f2_hypothesis(
                        inputs, variant, _RESIDUAL, funding, "transition", direction=direction, minimum_runs=2,
                    )


_MOTIF_SIGNATURES = (
    ("TWO_BONUS_LOSSES", ("ROUND_LOSS_BONUS", "ROUND_LOSS_BONUS"), None, None, "BONUS", "LOSS_STREAK"),
    ("TWO_REAL_LOSSES", ("ROUND_LOSS_REAL", "ROUND_LOSS_REAL"), None, None, "REAL", "LOSS_STREAK"),
    ("REAL_LOSS_THEN_DEPOSIT", ("ROUND_LOSS_REAL", "DEPOSIT"), None, None, "REAL", "DEPOSIT_AFTER_LOSS"),
    ("DEPOSIT_THEN_BONUS_CREDIT", ("DEPOSIT", "BONUS_CREDIT"), None, None, "FINANCE", None),
    ("BONUS_LOSS_THEN_TENFOLD_WIN", ("ROUND_LOSS_BONUS", "ROUND_WIN_BONUS"),
     1, "WIN_SIGNIFICANT", "BONUS", "BIG_WIN"),
    ("TWO_BONUS_LOSSES_WITH_FASTER_PACE", ("ROUND_LOSS_BONUS", "ROUND_LOSS_BONUS"),
     1, "PACE_FASTER", "BONUS", "PACE_INCREASE"),
    ("TWO_BONUS_LOSSES_WITH_SLOWER_PACE", ("ROUND_LOSS_BONUS", "ROUND_LOSS_BONUS"),
     1, "PACE_SLOWER", "BONUS", "PACE_DECREASE"),
)
_MOTIF_FORMULAS = {
    "presence": (
        "1 if a structural start has any confirmed path matching the frozen motif.",
        "0 if structural starts exist and all are resolved nonmatches.",
    ),
    "appearance": (
        "1 if origin presence = 0 and destination presence = 1.",
        "0 if both endpoint presences are available and the appearance condition is false.",
    ),
    "disappearance": (
        "1 if origin presence = 1 and destination presence = 0.",
        "0 if both endpoint presences are available and the disappearance condition is false.",
    ),
}
_F3_UNSUPPORTED = {
    "BIG_WIN": "No unary significant-win motif is available. A binary motif with a significant-win modifier needs its other tokens too.",
    "SAME_GAME_STAKE_INCREASE": "A stand-alone same-game increase is absent. The stake modifier can also mark a qualifying cross-game increase.",
    "SAME_GAME_STAKE_DECREASE": "A stand-alone same-game decrease is absent. The stake modifier can also mark a qualifying cross-game decrease.",
    "CROSS_GAME_STAKE_INCREASE": "No frozen motif establishes both a game switch and a qualifying stake increase on the same comparison.",
    "CROSS_GAME_STAKE_DECREASE": "No frozen motif establishes both a game switch and a qualifying stake decrease on the same comparison.",
    "GAME_SWITCH": "No retained frozen motif has the GAME_SWITCH modifier.",
    "PACE_INCREASE": "Faster pace is available to some frozen motifs in context. No motif is a generic pace-increase marker.",
    "PACE_DECREASE": "Slower pace is available to some frozen motifs in context. No motif is a generic pace-decrease marker.",
}


def _f3_motif(inputs, variant, motif, name, funding, related_concept, metric, *, minimum_starts=1):
    data = inputs[variant]
    manifest = data["manifest"]
    cfg = manifest["configuration"]
    label = motif["id"]
    vocabulary = manifest["artifacts_sha256"]["vocabulary.json"]
    state = metric == "presence"
    scope = "state" if state else "transition"
    concept = {
        "presence": "MOTIF_PRESENT", "appearance": "MOTIF_APPEARANCE",
        "disappearance": "MOTIF_DISAPPEARANCE",
    }[metric]
    predictor = f"{label}_{metric}"
    coverage = data["state_coverage"]
    count = coverage[f"{label}_structural_starts"]
    unresolved = coverage[f"{label}_unresolved_starts"]
    presence = _finite(data["state"][f"{label}_presence"])
    count_is_lower_bound = coverage[f"{label}_count_is_lower_bound"]
    admissible = count.gt(0) & (presence.eq(1) | unresolved.eq(0))
    if (not np.array_equal(presence.notna(), admissible)
            or (presence.notna() & ~presence.isin([0, 1])).any()):
        raise ValueError(f"{variant} {label} presence disagrees with structural opportunities")

    if state:
        no_opportunity = count.eq(0)
        insufficient = count.lt(minimum_starts) & count.gt(0)
        unresolved_opportunity = unresolved.gt(0)
        lower_bound = count_is_lower_bound
        same_vocab = presence
        support_counts = {"structural_starts": count, "unresolved_starts": unresolved}
        supporting_columns = (
            f"state_coverage.{label}_structural_starts; state_coverage.{label}_evaluable_starts; "
            f"state_coverage.{label}_unresolved_starts; state_coverage.{label}_count_is_lower_bound"
        )
    else:
        links = _common_links(inputs)
        if not data["transition"].index.equals(links.index):
            raise ValueError("F3 transition keys differ from the eligible common links")
        left, right = _endpoint_pair(count, links)
        no_opportunity = left.eq(0) | right.eq(0)
        insufficient = (left.lt(minimum_starts) | right.lt(minimum_starts)) & ~no_opportunity
        diagnostics = data["transition_coverage"]
        origin, destination = _endpoint_pair(presence, links)
        endpoint_bits = origin.notna().astype("int8") + 2 * destination.notna().astype("int8")
        both_available = endpoint_bits.eq(3)
        expected_change = (
            origin.eq(0) & destination.eq(1) if metric == "appearance" else
            origin.eq(1) & destination.eq(0)
        )
        same_vocab = _finite(data["transition"][predictor])
        if (not np.array_equal(diagnostics[f"{label}_presence_endpoints"], endpoint_bits)
                or not np.array_equal(same_vocab.notna(), both_available)
                or not np.array_equal(same_vocab[both_available], expected_change[both_available])):
            raise ValueError(f"{variant} {label} transition disagrees with endpoint availability")
        unresolved_opportunity = (
            (origin.isna() & diagnostics[f"{label}_origin_unresolved_starts"].gt(0))
            | (destination.isna() & diagnostics[f"{label}_destination_unresolved_starts"].gt(0))
        )
        lower_bound = diagnostics[f"{label}_count_lower_bound_endpoints"].ne(0)
        support_counts = {"origin_structural_starts": left, "destination_structural_starts": right,
                          "origin_unresolved_starts": diagnostics[f"{label}_origin_unresolved_starts"],
                          "destination_unresolved_starts": diagnostics[f"{label}_destination_unresolved_starts"]}
        supporting_columns = (
            f"transition_coverage.{label}_presence_endpoints and endpoint unresolved-start and "
            f"lower-bound diagnostics; linked state_coverage.{label}_structural_starts"
        )
    values = same_vocab.where(~no_opportunity & ~insufficient)
    null = values.isna()
    positive, negative = _MOTIF_FORMULAS[metric]
    matching = (
        "Consecutive retained positions in one conservative fragment." if cfg["matching"] == "contiguous"
        else "At most two skipped retained positions and 1,800 seconds inclusively per hop within one conservative fragment."
    )
    modifier_effect = {
        "WIN_SIGNIFICANT": "Positive stake and gross payout at least 10 times that stake.",
        "PACE_FASTER": "Positive current and preceding compatible gaps, with current gap at most one half of its predecessor.",
        "PACE_SLOWER": "Positive current and preceding compatible gaps, with current gap at least twice its predecessor.",
    }.get(motif["modifier"])
    descriptor = f"Ordered frozen tokens {motif['tokens']}, modifier {motif['modifier']} at position {motif['modifier_position']}."
    if modifier_effect:
        descriptor += f" Modifier rule: {modifier_effect}"
    if motif["modifier"] in ("PACE_FASTER", "PACE_SLOWER"):
        descriptor += (
            " Pace follows successive eligible rounds across funding changes within the same "
            "session and conservative fragment. A gaming gap greater than 60 minutes resets the prerequisites."
        )
    match_description = f"{descriptor} {matching}"
    if state:
        scope_condition = f"At least {minimum_starts} structural start(s) in the admitted session fragment set."
        case_rule = positive + " " + negative
        limitation = "Presence establishes a motif in the admitted scope and can coexist with unresolved starts."
    else:
        scope_condition = (
            f"At least {minimum_starts} structural start(s) at each endpoint of the same eligible common link and "
            "both endpoint presences available under the same vocabulary and opportunity rules."
        )
        case_rule = positive + " " + negative
        limitation = "Both endpoints use the same frozen motif and evaluation policy. A lower-bound endpoint count is separate evidence from confirmed presence."
    alias_variant = F3_SENSITIVITY.get(variant)
    suffix = f"{label}.min{minimum_starts}starts"
    if name == "REAL_LOSS_THEN_DEPOSIT":
        limitation += " An ordered retained-token path supplies a different relation from an F1 loss-prefix and reset analysis."
    if name == "DEPOSIT_THEN_BONUS_CREDIT":
        limitation += " Both tokens are financial; the enclosing session may also contain gaming."
    return _definition(
        variant, scope, concept, funding, source=f"{'states' if state else 'transitions'}.{predictor}; {supporting_columns}",
        formula=f"{match_description} {case_rule}", direction="binary", units="indicator",
        opportunity=(
            "Legal paths of the motif length among retained tokens in the conservative fragments."
            if state else "Both endpoints of the eligible common link have legal paths in their own conservative fragments."
        ),
        minimum_evidence=scope_condition, positive_rule=f"{scope_condition} {positive}",
        negative_rule=f"{scope_condition} {negative}",
        null_conditions="The declared structural support is unavailable, modifier evidence leaves presence unresolved, or an endpoint presence is unavailable.",
        limitations=limitation,
        owner_decision="Retain this named frozen motif and matching policy for marker comparison, or defer if support or transfer is sparse.",
        suffix=suffix, disposition="Redundant" if alias_variant else "Ready for owner approval",
        motif_name=name, motif=motif, motif_threshold_rule=modifier_effect,
        matching_policy=cfg["matching"], token_policy=cfg["token_policy"],
        vocabulary_selection=cfg["vocabulary_selection"], vocabulary_sha256=vocabulary,
        frozen_vocabulary_set_sha256=manifest["fitted_artifact_dependencies"]["frozen_vocabularies"],
        equivalent_in_pilot_to=(
            f"{alias_variant}.{scope}.{concept}.{funding.lower()}.{suffix}" if alias_variant else None
        ),
        related_concept_id=related_concept,
        alternatives="Other frozen variants are separate definitions. A higher structural-start minimum is exploratory.",
        null_reasons={
            "no_structural_opportunity": null & no_opportunity,
            "insufficient_observations": null & insufficient,
            "unresolved_modifier_evidence": null & ~no_opportunity & ~insufficient & unresolved_opportunity,
            "missing_required_inputs": null & ~no_opportunity & ~insufficient & ~unresolved_opportunity,
        },
        support_evidence=support_counts | {"motif_count_lower_bound": lower_bound},
    ), values


def _f3(inputs):
    for variant in (*F3_VARIANTS, *F3_SENSITIVITY):
        published = inputs[variant]["documents"]["vocabulary.json"]
        motifs = {
            (tuple(motif["tokens"]), motif["modifier_position"], motif["modifier"]): motif for motif in published
        }
        if len(motifs) != len(published):
            raise ValueError(f"{variant} vocabulary has repeated motif identities")
        if variant in F3_SENSITIVITY:
            primary = inputs[F3_SENSITIVITY[variant]]
            if published != primary["documents"]["vocabulary.json"]:
                raise ValueError(f"{variant} no longer matches the accepted sensitivity equivalence")
        for name, tokens, position, modifier, funding, related_concept in _MOTIF_SIGNATURES:
            motif = motifs.get((tokens, position, modifier))
            if motif is None:
                continue
            if name.endswith("_PACE") and variant.removesuffix("-S") not in ("F3-B1", "F3-B3"):
                continue
            for metric in ("presence", "appearance", "disappearance"):
                yield _f3_motif(inputs, variant, motif, name, funding, related_concept, metric)
            if variant == "F3-B1" and name == "BONUS_LOSS_THEN_TENFOLD_WIN":
                yield _f3_motif(inputs, variant, motif, name, funding, related_concept, "presence", minimum_starts=5)
    for concept, reason in _F3_UNSUPPORTED.items():
        yield _definition(
            "F3", "state", concept, "NA", source="Authenticated frozen F3 vocabularies",
            formula="Unavailable in the published frozen motifs for this general definition.",
            direction="binary", units="indicator", opportunity="The proposed stand-alone concept needs equivalent evidence.",
            minimum_evidence="A frozen predictor exactly identifying the concept and its opportunities.",
            positive_rule="Unsupported.", negative_rule="Unsupported.", null_conditions=reason,
            limitations=reason, disposition="Semantically unsupported",
            owner_decision="Use a supported named motif in its own scope or defer this generic F3 concept.",
        ), None


_F4_PUBLISHED_FUNDING = "PUBLISHED_CROSS_FUNDING_AGGREGATE"


def _model_identity(data):
    model = data["documents"]["frozen_models.json"]
    expected = data["manifest"]["fitted_artifact_dependencies"]["frozen_model"]
    if frozen_digest(model) != expected or model["selected_states"] != 2:
        raise ValueError("F4 frozen model is not the authenticated two-state model")
    for scope in ("state", "transition"):
        if not data[f"{scope}_coverage"]["frozen_model_sha256"].eq(expected).all():
            raise ValueError("F4 coverage does not share the authenticated frozen model identity")
    return expected, model


def _f4_hypothesis(inputs, variant, identity, scope, *, state_number=None, direction="upper",
                   minimum_rounds=MIN_MODELED_ROUNDS, half_coverage=False, funding=_F4_PUBLISHED_FUNDING):
    data = inputs[variant]
    model_sha, model = identity
    occupancy = state_number is not None
    suffix = f"state{state_number}." if occupancy else ""
    suffix += f"min{minimum_rounds}rounds" + (".halfcoverage" if half_coverage else "")
    col = f"f4__state_{state_number}_occupancy" if occupancy else "f4__switch_rate"
    state = scope == "state"
    unit = "fraction" if state else "fraction difference (0.01 equals 1 percentage point)"
    state_definition = (
        f"Mean posterior probability of model state {state_number} over the session's modeled rounds."
        if occupancy else "Count of Viterbi state changes divided by decoded edges within modeled fragments."
    )
    state_cov = data["state_coverage"]
    eligible_rounds = state_cov["eligible_rounds"]
    eligible_funding = {kind: state_cov[f"{kind.lower()}_eligible_rounds"] for kind in FUNDINGS}
    modeled_funding = {kind: state_cov[f"{kind.lower()}_modeled_rounds"] for kind in FUNDINGS}
    modeled_categories = sum(part.gt(0).astype("int8") for part in modeled_funding.values())
    coverage = data[f"{scope}_coverage"]
    flags = {}
    if state:
        concept = "STATE_OCCUPANCY_HIGH" if occupancy else "HIGH_STATE_SWITCHING"
        values = _finite(data["state"][col])
        no_opportunity = eligible_rounds.eq(0)
        wrong_funding = (
            eligible_funding[funding].ne(eligible_rounds) if funding in FUNDINGS
            else pd.Series(False, index=values.index)
        )
        support = coverage["scoreable"] & coverage["modeled_rounds"].ge(minimum_rounds)
        if not occupancy:
            support &= coverage["within_fragment_edges"].ge(MIN_MODELED_ROUNDS - 1)
        if half_coverage:
            support &= coverage["modeled_rounds"].mul(2).ge(eligible_rounds)
        endpoint_available = coverage["scoreable"]
        source = f"states.{col}; modeled rounds, decoded edges, eligible rounds and funding counts in state_coverage"
        formula = state_definition
        bounds = (0.75, 0.90) if occupancy else (0.05, 0.10, 0.20)
        flags = {
            f"modeled_{kind.lower()}_rounds_present": modeled_funding[kind].gt(0) for kind in FUNDINGS
        } | {"multiple_modeled_funding_categories": modeled_categories.gt(1)}
    else:
        direction_name = "INCREASE" if direction == "upper" else "DECREASE"
        concept = f"STATE_{'OCCUPANCY' if occupancy else 'SWITCHING'}_{direction_name}"
        values = _finite(data["transition"][f"{col}_change"])
        links = _common_links(inputs)
        if not values.index.equals(links.index):
            raise ValueError("F4 transition keys differ from the eligible common links")
        left, right = _endpoint_pair(eligible_rounds, links)
        no_opportunity = left.eq(0) | right.eq(0)
        if funding in FUNDINGS:
            left_fund, right_fund = _endpoint_pair(eligible_funding[funding], links)
            wrong_funding = left_fund.ne(left) | right_fund.ne(right)
        else:
            wrong_funding = pd.Series(False, index=values.index)
        support = coverage["scoreable"] & coverage["origin_modeled_rounds"].ge(minimum_rounds) & (
            coverage["destination_modeled_rounds"].ge(minimum_rounds)
        )
        if not occupancy:
            support &= coverage["origin_within_fragment_edges"].ge(MIN_MODELED_ROUNDS - 1) & (
                coverage["destination_within_fragment_edges"].ge(MIN_MODELED_ROUNDS - 1)
            )
        if half_coverage:
            support &= coverage["origin_modeled_rounds"].mul(2).ge(left) & (
                coverage["destination_modeled_rounds"].mul(2).ge(right)
            )
        endpoint_available = coverage[f"{col}_endpoints"].eq(3)
        source = (
            f"transitions.{col}_change; transition_coverage.{col}_endpoints and endpoint modeled rounds "
            "and decoded edges; linked state_coverage eligible rounds and funding counts"
        )
        formula = f"Destination minus origin under the same frozen model. Each endpoint: {state_definition}"
        bounds = (0.05, 0.10) if direction == "upper" else (-0.05, -0.10)
        for kind in FUNDINGS:
            left_modeled, right_modeled = _endpoint_pair(modeled_funding[kind], links)
            flags[f"origin_modeled_{kind.lower()}_rounds_present"] = left_modeled.gt(0)
            flags[f"destination_modeled_{kind.lower()}_rounds_present"] = right_modeled.gt(0)
        left_modeled_categories, right_modeled_categories = _endpoint_pair(modeled_categories, links)
        flags["either_endpoint_multiple_modeled_funding_categories"] = (
            left_modeled_categories.gt(1) | right_modeled_categories.gt(1)
        )

    if state:
        modeled = coverage["modeled_rounds"]
        flags.update(modeled_rounds=modeled, eligible_rounds=eligible_rounds,
                     modeled_round_fraction=modeled.div(eligible_rounds.where(eligible_rounds.gt(0))),
                     within_fragment_edges=coverage["within_fragment_edges"])
    else:
        for side, eligible in (("origin", left), ("destination", right)):
            modeled = coverage[f"{side}_modeled_rounds"]
            flags[f"{side}_modeled_rounds"] = modeled
            flags[f"{side}_modeled_round_fraction"] = modeled.div(eligible.where(eligible.gt(0)))
            flags[f"{side}_within_fragment_edges"] = coverage[f"{side}_within_fragment_edges"]

    support_text = f"At least {minimum_rounds} modeled rounds"
    if not occupancy:
        support_text += f" and {MIN_MODELED_ROUNDS - 1} within-fragment decoded edges"
    if half_coverage:
        support_text += " and at least half of eligible rounds modeled"
    support_text += " in the session." if state else " at each endpoint."
    pure = funding in FUNDINGS
    if pure:
        support_text += f" All eligible rounds must be {funding}."
    values = values.where(~no_opportunity & ~wrong_funding & support & endpoint_available)
    null = values.isna()
    fixed = _fixed(bounds, direction)
    if half_coverage or minimum_rounds > MIN_MODELED_ROUNDS:
        fixed = [candidate | {"class": "hybrid"} for candidate in fixed]
    return _definition(
        variant, scope, concept, funding, source=source, formula=formula, direction=direction, units=unit,
        opportunity="Eligible play in the session." if state else "Eligible play at both endpoints of an eligible common link.",
        minimum_evidence=support_text,
        positive_rule="The finite supported statistic satisfies the selected inclusive or strict comparison.",
        negative_rule="The finite supported statistic fails that comparison.",
        null_conditions=(
            "No eligible play, incompatible funding in a funding-pure candidate, insufficient modeled rounds "
            "or decoded edges, inadequate modeled coverage for the half-coverage candidate, or an unavailable descriptor."
        ),
        limitations=(
            "An existing frozen publication aggregate over modeled REAL, BONUS and MIXED fragments. Within-fragment "
            "edges respect funding boundaries. Composition can differ across sessions; funding-round flags describe "
            "that coverage. " if not pure else
            f"Only sessions with all eligible rounds in {funding} qualify. The original frozen-model parameters are retained. "
        ) + "Statistical state labels belong to this exact model. They describe recorded play and carry no clinical interpretation.",
        owner_decision="Choose provisional occupancy or switching bands and modeled support, including whether to require funding purity.",
        suffix=suffix, calibrate=True, fixed=fixed, frozen_model_sha256=model_sha,
        frozen_model_state=state_number, state_order=model["state_order"],
        robust_scaled_emission_means=model["hmm"]["means"][state_number - 1] if occupancy else None,
        minimum_modeled_rounds=minimum_rounds, minimum_eligible_round_fraction=0.5 if half_coverage else None,
        alternatives="Compare structural minimum, stronger modeled support, and funding-pure rows within one frozen descriptor.",
        related_concept_id="STATE_SWITCHING_SHIFT" if not state and not occupancy else None,
        **({"conditioning": "positive" if direction == "upper" else "negative"} if not state else {}),
        null_reasons={
            "no_structural_opportunity": null & no_opportunity,
            "incompatible_funding": null & ~no_opportunity & wrong_funding,
            "insufficient_model_coverage": null & ~no_opportunity & ~wrong_funding & ~support,
            "missing_required_inputs": null & ~no_opportunity & ~wrong_funding & support,
        },
        support_evidence=flags,
    ), values


def _f4(inputs):
    for variant in F4_VARIANTS:
        identity = _model_identity(inputs[variant])
        for state_number in (1, 2, None):
            yield _f4_hypothesis(inputs, variant, identity, "state", state_number=state_number)
            for direction in ("upper", "lower"):
                yield _f4_hypothesis(
                    inputs, variant, identity, "transition", state_number=state_number, direction=direction,
                )
        if variant == "F4-A2":
            for state_number in (2, None):
                yield _f4_hypothesis(
                    inputs, variant, identity, "state", state_number=state_number, minimum_rounds=20,
                )
                yield _f4_hypothesis(
                    inputs, variant, identity, "state", state_number=state_number,
                    minimum_rounds=50, half_coverage=True,
                )
                for direction in ("upper", "lower"):
                    yield _f4_hypothesis(
                        inputs, variant, identity, "transition", state_number=state_number, direction=direction,
                        minimum_rounds=20, half_coverage=True,
                    )
                for funding in ("REAL", "BONUS"):
                    candidate = _f4_hypothesis(
                        inputs, variant, identity, "state", state_number=state_number, funding=funding,
                    )
                    yield candidate
                    for direction in ("upper", "lower"):
                        yield _f4_hypothesis(
                            inputs, variant, identity, "transition", state_number=state_number,
                            funding=funding, direction=direction,
                        )
                    if funding == "REAL":
                        from audit.marker_phase_a_stats import personal_candidates

                        personal_definition = candidate[0].copy()
                        personal_definition.pop("support_evidence")
                        yield from personal_candidates(
                            personal_definition, candidate[1], inputs["common"]["sessions"],
                        )
    yield _definition(
        "F4-B1", "state", "FROZEN_LATENT_STATE_DESCRIPTORS", "NA",
        source="F4-B1 matched-GMM diagnostics",
        formula="No successful frozen HMM and matched GMM publication.", direction="binary", units="indicator",
        opportunity="A successful frozen model would need to be available.",
        minimum_evidence="Verified frozen model and scoreable coverage bound to observations.",
        positive_rule="Unavailable.", negative_rule="Unavailable.",
        null_conditions="The verified matched GMM stability gate was inconclusive.",
        limitations="Diagnostic-only session F4 experiment.",
        disposition="Insufficient support",
        owner_decision="Retain F4-B1 as diagnostic evidence.",
    ), None


def build(inputs):
    """Yield independent definitions and their temporary descriptors on accepted keys."""
    yield from _f2(inputs)
    yield from _f3(inputs)
    yield from _f4(inputs)
