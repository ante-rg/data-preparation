"""Provisional Phase A rules for the two accepted session F1 publications and F0."""

import numpy as np
import pandas as pd


FUNDINGS = ("REAL", "BONUS", "MIXED")
REPRESENTATIONS = {
    "F0": "F0/session-aggregates-v1",
    "F1": "F1/session-behavior-v1",
    "F1-GAME": "F1/session-behavior-game-aware-v1",
}
OBSERVED = "Observed admitted records describe the retrospective scope. Source availability at a prospective cutoff is unverified."
SCOPE_TIMES = {
    "state": "Requires the observed session and supporting admitted evidence through its last relevant record.",
    "transition": "Requires the exact eligible common link and relevant destination evidence through the end of measurement.",
    "history": "The reference freezes immediately before the current destination in source order.",
}


def _fixed(values, op, threshold_class):
    return [{"threshold": value, "operator": op, "class": threshold_class} for value in values]


def _label(positive, excluded):
    """Confirmed presence takes precedence over unresolved or excluded opportunities."""
    result = pd.Series(np.nan, index=positive.index)
    result.loc[excluded.fillna(False)] = 0.0
    result.loc[positive.fillna(False)] = 1.0
    return result


def _marker(rep, scope, concept, funding, value, *, source, formula, opportunity, minimum,
            units="binary", direction="binary", fixed=(), calibrate=False, conditioning=None,
            suffix=None, positive=None, negative=None, reasons=None, limitations=OBSERVED,
            decision=None, alternatives=None, rule_thresholds=None, support=None,
            historical=None, key_columns=None, comparison_scope=None, label=None, disposition=None, availability=None):
    ident = ".".join(filter(None, (rep, scope, concept, funding, suffix)))
    if value is None and disposition is None:
        disposition = "Semantically unsupported"
    if disposition is None:
        disposition = "Multiple viable candidates" if calibrate or len(fixed) > 1 else "Ready for owner approval"
    if fixed:
        fixed = list(fixed)
    elif direction == "binary" and value is not None:
        fixed = _fixed((1,), "==", "fixed")
    if reasons is None:
        reasons = {}
    spec = {
        "marker_id": ident, "concept_id": concept, "family": rep.split("-")[0],
        "representation": REPRESENTATIONS[rep], "scope": scope, "funding": funding,
        "source": source, "formula": formula, "direction": direction, "units": units,
        "opportunity": opportunity, "minimum_evidence": minimum,
        "positive_rule": positive or "The evaluable statistic satisfies the registered comparison.",
        "negative_rule": negative or "The evaluable statistic fails the registered comparison.",
        "null_conditions": list(reasons) or ["Unavailable or inapplicable required evidence"],
        "historical_dependency": historical,
        "availability": availability or SCOPE_TIMES[scope],
        "limitations": limitations,
        "disposition": disposition,
        "owner_decision": decision or "Choose the proposed threshold and minimum coverage, or defer.",
        "alternatives": alternatives or [],
        "calibrate": calibrate,
    }
    if fixed:
        spec["fixed"] = fixed
    if conditioning:
        spec["conditioning"] = conditioning
    if reasons:
        spec["null_reasons"] = reasons
    if rule_thresholds:
        spec["rule_thresholds"] = rule_thresholds
    if support:
        spec["support_evidence"] = support
    if key_columns:
        spec["key_columns"] = key_columns
    if comparison_scope:
        spec["comparison_scope"] = comparison_scope
    if label:
        spec["label"] = label
    return spec, value


def _endpoint(series, links, side):
    keys = pd.MultiIndex.from_arrays(
        [links.index.get_level_values("player_id"), links[f"{side}_session_id"]],
        names=series.index.names,
    )
    result = series.reindex(keys)
    result.index = links.index
    return result


def _directions():
    return (
        ("INCREASE", "upper", "positive", ">=", ">", 1),
        ("DECREASE", "lower", "negative", "<=", "<", -1),
    )


def _number(series):
    return series.astype(float)


def _f0_state(state):
    descriptor = "session_duration_seconds"
    yield _marker(
        "F0", "state", "LONG_SESSION", "all", state[descriptor], source=[descriptor],
        formula="Elapsed first to last qualifying activity in the common activity envelope.",
        opportunity="Every activity session, including financial-only sessions.",
        minimum="A common activity session with finite nonnegative elapsed seconds.",
        units="seconds", direction="upper", calibrate=True, fixed=_fixed((900, 1800, 3600), ">=", "fixed"),
        alternatives=["Elapsed activity duration can include gaps. Active gaming duration is a different estimand."],
    )
    for funding in FUNDINGS:
        rounds = state[f"{funding}_rounds"]
        for minimum in (1, 5):
            suffix = None if minimum == 1 else f"min{minimum}"
            rate = f"{funding}_rounds_per_minute"
            values = state[rate].where(rounds >= minimum)
            yield _marker(
                "F0", "state", "HIGH_PLAY_INTENSITY", funding, values, suffix=suffix,
                source=[rate, f"{funding}_rounds", descriptor],
                formula="Eligible funding round count divided by elapsed activity envelope in minutes.",
                opportunity="A session with observed funding-specific play.",
                minimum=f"{minimum} eligible funding rounds and positive activity duration.",
                units="rounds/minute", direction="upper", calibrate=True,
                fixed=_fixed((6, 12, 30), ">=", "fixed"),
                reasons={"No structural opportunity": rounds.eq(0),
                         "Insufficient observations": rounds.between(1, minimum - 1),
                         "Unavailable denominator": state[descriptor].le(0)},
                support={"eligible rounds": rounds},
                limitations="Elapsed activity includes nongaming intervals and can include financial activity. " + OBSERVED,
                alternatives=["Within-block mean inter-round gap measures recorded cadence on a different clock."],
            )
            for aggregate in ("median", "mean") if minimum == 1 else ("median",):
                stake = f"{funding}_{aggregate}_stake_eur"
                yield _marker(
                    "F0", "state", "HIGH_STAKE", funding, _number(state[stake]).where(rounds >= minimum),
                    suffix=".".join(filter(None, (aggregate, suffix))),
                    source=[stake, f"{funding}_rounds"],
                    formula=f"{aggregate.capitalize()} eligible funding stake in nominal EUR using the frozen scale and published cent precision.",
                    opportunity="A session with observed funding-specific play.",
                    minimum=f"{minimum} eligible funding rounds and finite frozen-EUR value.",
                    units="nominal EUR", direction="upper", calibrate=True,
                    fixed=_fixed((1, 5, 10), ">=", "fixed"),
                    reasons={"No structural opportunity": rounds.eq(0),
                             "Insufficient observations": rounds.between(1, minimum - 1),
                             "Missing required inputs": rounds.ge(minimum) & state[stake].isna()},
                    support={"eligible rounds": rounds},
                    limitations="Typical individual stake differs from total wagered or total exposure. " + OBSERVED,
                    alternatives=["Population tail of the mean or median.", "A separately scoped strictly prior personal reference."],
                )


def _f0_transition(state, transition, coverage, links):
    duration = "session_duration_seconds"
    origin_duration = _endpoint(state[duration], links, "from")
    for name, direction, conditioning, inclusive, strict, sign in _directions():
        absolute, relative = f"abs_change__{duration}", f"rel_change__{duration}"
        for source, kind, units, cutoffs in (
            (absolute, "absolute", "seconds", (900, 1800)),
            (relative, "relative", "fraction", (0.25, 0.50)),
        ):
            yield _marker(
                "F0", "transition", "SESSION_DURATION_" + name, "all", transition[source], suffix=kind,
                source=[source], direction=direction, conditioning=conditioning,
                formula=("Destination elapsed activity duration minus origin duration" +
                         (", divided by positive origin duration." if kind == "relative" else ".")),
                opportunity="Structurally eligible common adjacent link.",
                minimum="Finite durations at both endpoints" + (" and strictly positive origin duration." if kind == "relative" else "."),
                units=units, calibrate=True, fixed=_fixed(tuple(sign * v for v in cutoffs), inclusive, kind if kind == "relative" else "fixed"),
                reasons={"Unavailable denominator": origin_duration.eq(0)} if kind == "relative" else None,
            )
        for seconds, fraction in ((900, 0.25), (1800, 0.50)):
            delta, ratio = transition[absolute], transition[relative]
            evaluable = delta.notna() & ratio.notna()
            passed = (delta * sign >= seconds) & (ratio * sign >= fraction)
            yield _marker(
                "F0", "transition", "SESSION_DURATION_" + name, "all", _label(evaluable & passed, evaluable & ~passed),
                suffix=f"hybrid{seconds}", source=[absolute, relative],
                formula="The same signed duration change passes both an absolute-second and a relative-fraction threshold.",
                opportunity="Structurally eligible common adjacent link.",
                minimum="Finite common durations at both endpoints and a strictly positive origin duration.",
                fixed=_fixed((1,), "==", "hybrid"),
                rule_thresholds=[{"value": sign * seconds, "units": "seconds", "operator": inclusive},
                                 {"value": sign * fraction, "units": "fraction", "operator": inclusive}],
                reasons={"Unavailable denominator": origin_duration.eq(0)},
            )
        for funding in FUNDINGS:
            counts = state[f"{funding}_rounds"]
            origin, destination = _endpoint(counts, links, "from"), _endpoint(counts, links, "to")
            supported = origin.gt(0) & destination.gt(0)
            for stem, measure, note in (
                ("BET", "mean_stake_eur", "Mean eligible round stake in frozen EUR."),
                ("PACE", "rounds_per_minute", "Funding rounds per minute of observed activity-envelope time."),
            ):
                concept = f"{stem}_{name}_FROM_PREVIOUS"
                base = f"{funding}_{measure}"
                for variant in ("absolute", "relative"):
                    change = f"{'abs' if variant == 'absolute' else 'rel'}_change__{base}"
                    values = _number(transition[change]).where(supported)
                    reasons = {"No structural opportunity": ~supported, "Missing required inputs": values.isna() & supported}
                    if variant == "relative":
                        zeros = coverage["zero_origin_relative_features"].map(lambda names: base in names)
                        reasons["Unavailable denominator"] = supported & zeros
                        reasons["Missing required inputs"] &= ~zeros
                    units = "fraction" if variant == "relative" else ("nominal EUR" if stem == "BET" else "rounds/minute")
                    yield _marker(
                        "F0", "transition", concept, funding, values, suffix=variant, source=[change, f"{funding}_rounds"],
                        formula="Destination minus origin using the identical endpoint definition. " + note +
                        (" Divide by the positive unrounded origin value." if variant == "relative" else ""),
                        opportunity="An eligible adjacent link with observed funding-specific play at both endpoints.",
                        minimum="At least one eligible funding round per endpoint and both compatible finite endpoint measurements." +
                        (" Positive origin baseline." if variant == "relative" else ""),
                        units=units, direction=direction, conditioning=conditioning, calibrate=True,
                        fixed=_fixed((sign * 0.10, sign * 0.25, sign * 0.50), inclusive, "relative") if variant == "relative" else (),
                        reasons=reasons, support={"origin eligible rounds": origin, "destination eligible rounds": destination},
                        limitations="Mean stake changes can reflect game composition. Activity intensity can reflect financial or inactive time in the envelope. " + OBSERVED,
                        alternatives=["Game-controlled F1 link change.", "F1 trigger-conditioned paired intensity change."],
                    )


def _within_financial(state, coverage, funding):
    runs = state[f"{funding}_loss_runs"]
    max_run = state[f"{funding}_max_observed_loss_run"]
    for kind, feature, concept, event in (
        ("deposit", "loss_deposit_links", "DEPOSIT_AFTER_LOSS", "positive DepositWithdraw"),
        ("bonus_credit", "bonus_credit_after_loss_count", "BONUS_CREDIT_AFTER_LOSS", "observed positive bonus-balance credit"),
    ):
        count = state[f"{funding}_{feature}"]
        mean_source = f"{funding}_{kind}_after_loss_mean_loss_run_length"
        mean = state[mean_source]
        ambiguous = pd.Series(False, index=state.index)
        sources = [f"{funding}_{feature}", f"{funding}_loss_runs"]
        if kind == "bonus_credit":
            diagnostics = ["bonus_balance_missing_amount_count", "bonus_balance_ambiguous_classification_count"]
            ambiguous = coverage[diagnostics].sum(axis=1, skipna=False).ne(0)
            sources += diagnostics
        for length in (1, 2, 5):
            if length == 1:
                positive = count.gt(0)
                excluded = runs.gt(0) & count.eq(0) & ~ambiguous
                additional = []
            else:
                # Prefix lengths are integers. A mean exceeding k-1 guarantees at least one prefix reaching k.
                # A lower mean cannot usually exclude a longer individual prefix. A single association can.
                positive = count.gt(0) & mean.gt(length - 1)
                bound = max_run.lt(length) | (count.eq(1) & mean.le(length - 1))
                excluded = runs.gt(0) & ~ambiguous & (count.eq(0) | bound)
                additional = [mean_source, f"{funding}_max_observed_loss_run"]
            yield _marker(
                "F1", "state", concept, funding, _label(positive, excluded),
                suffix=None if length == 1 else f"prefix{length}", source=sources + additional,
                formula=f"At least one valid {event} follows an active observed losing prefix of at least {length} round(s).",
                opportunity="An observed losing run in the funding scope of the session.",
                minimum="An admitted matched association for a positive. A zero requires observed losing evidence and sufficient eligible financial inputs for the claimed absence.",
                positive="Observed count above zero." if length == 1 else "Positive association count and its mean integer prefix length exceeds minimum minus one, which proves at least one qualifying prefix.",
                negative="Observed losing run, no confirmed association, and no unresolved relevant bonus classification." if length == 1 else
                         "Observed losing run and resolved relevant financial inputs, with no association, a session maximum below the required prefix, or a single association with known shorter prefix.",
                reasons={"No structural opportunity": runs.eq(0),
                         "Missing required inputs": ambiguous,
                         "Insufficient observations": ~positive & ~excluded & runs.gt(0) & ~ambiguous} if length > 1 else
                        {"No structural opportunity": runs.eq(0), "Missing required inputs": ambiguous},
                rule_thresholds=[{"value": length, "operator": ">=", "units": "observed losing rounds"}],
                support={"observed loss runs": runs, "observed associations": count, "mean associated prefix length": mean},
                limitations=f"{OBSERVED} Deposit resets consume the prefix. Bonus credits can recur before a reset. Temporal association supplies no causal attribution.",
                alternatives=["Require only one observed loss.", "Collect exact per-association prefix lengths to resolve the bounded longer-run candidate."] if length > 1 else
                             ["More restrictive two- and five-round observed prefix candidates."],
                decision="Choose whether one, two or five observed preceding losses should qualify. Keep the accepted extractor unchanged.",
            )


def _cross_financial(transition, coverage, funding):
    eligible = coverage["terminal_funding"].eq(funding)
    search = coverage["relation_search_status"]
    status = coverage["terminal_status"]
    for kind, concept, event in (
        ("deposit", "CROSS_SESSION_DEPOSIT_AFTER_LOSS", "positive destination DepositWithdraw"),
        ("bonus_credit", "CROSS_SESSION_BONUS_CREDIT_AFTER_LOSS", "observed positive link-prefix bonus balance credit"),
    ):
        source = f"{funding}_cross_{kind}_after_loss_count"
        length_source = f"{funding}_cross_{kind}_after_loss_origin_loss_run_length"
        count, length = transition[source], transition[length_source]
        unresolved = coverage["prefix_bonus_missing_count"].gt(0) if kind == "bonus_credit" else pd.Series(False, index=count.index)
        for minimum in (1, 2, 5):
            positive = count.gt(0) if minimum == 1 else count.gt(0) & length.ge(minimum)
            excluded = count.eq(0) & ~unresolved
            if minimum > 1:
                # All matched link events use one common terminal prefix. Short known length
                # alone is insufficient for a negative if a matching event was never admitted.
                excluded |= count.gt(0) & length.lt(minimum)
            yield _marker(
                "F1", "transition", concept, funding, _label(eligible & positive, eligible & excluded),
                suffix=None if minimum == 1 else f"prefix{minimum}",
                source=[source, length_source, "terminal_funding", "terminal_status", "relation_search_status", "prefix_bonus_missing_count"],
                formula=f"An admitted {event} matches the origin's terminal observed losing prefix of at least {minimum} round(s).",
                opportunity="A structurally eligible common link with compatible diagnosed origin funding and terminal evidence or a resolved terminal refutation.",
                minimum="Use the accepted destination-prefix to first round, destination-end or deposit-reset stop and its own link context where applicable. Respect continuity.",
                positive="At least one confirmed qualifying association despite a later search stop.",
                negative="A resolved accepted zero with sufficient financial evidence, or a matched association whose shared observed terminal prefix is shorter than this rule.",
                reasons={"No structural opportunity": status.eq("no_rounds"),
                         "Incompatible funding": coverage["terminal_funding"].notna() & ~eligible,
                         "Unresolved continuity": status.eq("origin_continuity_break") | search.eq("continuity_barrier"),
                         "Missing required inputs": unresolved},
                rule_thresholds=[{"value": minimum, "operator": ">=", "units": "observed origin losing rounds"}],
                support={"origin terminal status": status, "prefix search status": search,
                         "observed associations": count, "associated origin loss-prefix length": length},
                limitations=f"{OBSERVED} An observed prefix can be left-censored. Within the link, the first positive deposit resets the prefix. " +
                            ("Link-local intersession context can contain bonus credit events. " if kind == "bonus_credit" else "") +
                            "The chronology does not establish causation.",
                decision="Choose the minimum observed terminal prefix and treatment of ambiguity for this direct link relation.",
            )


def _f1_control(state, coverage, transition, transition_coverage, links):
    for funding in FUNDINGS:
        rounds = coverage[f"{funding}_eligible_rounds"]
        observed_run = f"{funding}_max_observed_loss_run"
        yield _marker(
            "F1", "state", "LOSS_STREAK", funding, state[observed_run].where(rounds.gt(0)),
            source=[observed_run, f"{funding}_eligible_rounds", f"{funding}_right_censored_loss_runs"],
            formula="Maximum observed consecutive losing run under common block, loss, deposit and continuity reset rules.",
            opportunity="At least one observed eligible funding round.", minimum="At least one eligible funding round.",
            units="observed losing rounds", direction="upper", calibrate=True,
            fixed=_fixed((3, 5, 10), ">=", "fixed"),
            positive="An observed run reaches the candidate, even if its continuation is censored.",
            negative="No observed run reaches the candidate within the admitted session and funding scope.",
            reasons={"No structural opportunity": rounds.eq(0)},
            support={"eligible rounds": rounds, "right-censored loss runs": coverage[f"{funding}_right_censored_loss_runs"]},
            limitations="The observed maximum can be a lower bound on a censored run. " + OBSERVED,
        )
        wins, positive_stakes = f"{funding}_win_triggers", f"{funding}_positive_stake_rounds"
        eligible_stakes = coverage[positive_stakes].gt(0)
        count = state[wins]
        yield _marker(
            "F1", "state", "BIG_WIN", funding, _label(count.gt(0), eligible_stakes & count.eq(0)),
            source=[wins, positive_stakes, f"{funding}_max_gross_payout_to_stake_multiple"],
            formula="At least one eligible funding round with positive stake and exact gross payout ≥ 10 × stake.",
            opportunity="An admitted eligible funding round with positive stake.",
            minimum="At least one valid positive-stake eligible funding round.",
            positive="The exact accepted F1 trigger count is positive.",
            negative="Eligible positive-stake round coverage and the exact accepted trigger count is zero.",
            reasons={"No structural opportunity": rounds.eq(0),
                     "Unavailable denominator": rounds.gt(0) & ~eligible_stakes},
            rule_thresholds=[{"value": 10, "operator": ">=", "units": "gross payout/stake multiple"}],
            support={"positive-stake rounds": coverage[positive_stakes], "zero-stake rounds": coverage[f"{funding}_zero_stake_rounds"]},
            limitations="The fixed 10× gross-payout rule is descriptive. The Float64 maximum multiple is supporting evidence only. Zero-stake payouts belong to a separate scope. " + OBSERVED,
            decision="Choose whether to carry the existing 10× descriptive trigger into Phase B.",
        )
        yield from _within_financial(state, coverage, funding)
        yield from _cross_financial(transition, transition_coverage, funding)
        for kind in ("loss", "win"):
            prefix = f"{funding}_{kind}_"
            response = prefix + "mean_stake_change_complete"
            complete, triggers = state[prefix + "complete"], state[prefix + "triggers"]
            concept = f"POST_{kind.upper()}_ESCALATION"
            yield from _trigger_mean("F1", concept, funding, state[response], complete, triggers,
                                     response, prefix + "complete", prefix + "triggers",
                                     "unrestricted", "Mean of each complete ten-round following mean divided by its positive trigger stake, minus one.")
            pace = prefix + "mean_prepost_intensity_change"
            pairs = state[prefix + "intensity_pairs"]
            for name, direction, condition, inclusive, strict, sign in _directions():
                for scope in ("state", "transition"):
                    if scope == "state":
                        values = state[pace].where(pairs.gt(0))
                        source = pace
                        measured = pairs
                        extras = {"Insufficient observations": triggers.gt(0) & pairs.eq(0),
                                  "No structural opportunity": triggers.eq(0)}
                        minimum = "At least one complete 10-before, 10-after paired response with positive elapsed time on each side."
                    else:
                        source = f"abs_change__{pace}"
                        left, right = _endpoint(pairs, links, "from"), _endpoint(pairs, links, "to")
                        measured = left.combine(right, min)
                        values = transition[source].where(measured.gt(0))
                        extras = {"Insufficient observations": measured.eq(0)}
                        minimum = "At least one comparable response pair at each common link endpoint, with compatible funding and trigger."
                    yield _marker(
                        "F1", scope, f"PACE_{name}" + ("_FROM_PREVIOUS" if scope == "transition" else ""),
                        funding, values, suffix=kind, source=[source, prefix + "intensity_pairs"],
                        label=f"{kind.capitalize()}-triggered paired intensity {name.lower()}" + (" from previous session" if scope == "transition" else ""),
                        formula=("Mean pre-side elapsed divided by post-side elapsed, minus one, across accepted paired responses." if scope == "state" else
                                 "Destination mean paired-response intensity change minus the same origin statistic."),
                        opportunity=f"The accepted paired {kind} response within common gaming blocks.", minimum=minimum,
                        units="fraction" if scope == "state" else "difference in fractions", direction=direction,
                        calibrate=True, conditioning=condition,
                        fixed=_fixed((0,), strict, "relative") + _fixed(tuple(sign * t for t in (0.10, 0.25)), inclusive, "relative"),
                        reasons=extras, support={"minimum comparable intensity pair count": measured},
                        limitations="This measures change around a particular trigger. F0 funding rounds per minute is a different clock and population. " + OBSERVED,
                    )


def _trigger_mean(rep, concept, funding, values, usable, triggers, source, usable_col, trigger_col, mode, formula,
                  *, denominator_missing=None, candidates=(1, 3)):
    for minimum in candidates:
        reasons = {"No structural opportunity": triggers.eq(0),
                   "Truncated response": triggers.gt(0) & usable.eq(0),
                   "Insufficient observations": usable.between(1, minimum - 1),
                   "Missing required inputs": usable.ge(minimum) & values.isna()}
        if denominator_missing is not None:
            reasons["Unavailable denominator"] = denominator_missing
        yield _marker(
            rep, "state", concept, funding, _number(values).where(usable.ge(minimum)),
            suffix=f"{mode}.min{minimum}", source=[source, usable_col, trigger_col],
            label=f"{concept.removeprefix('POST_').removesuffix('_ESCALATION').capitalize()}-triggered {mode.replace('_', ' ')} mean stake change",
            formula=formula,
            opportunity="An eligible accepted trigger with a complete response window under this measurement.",
            minimum=f"{minimum} complete comparable response(s) and valid positive reference stake for each included response.",
            units="fraction", direction="upper", calibrate=True, conditioning="positive",
            fixed=_fixed((0,), ">", "relative") + _fixed((0.10, 0.25, 0.50), ">=", "relative"),
            reasons=reasons, support={"eligible triggers": triggers, "usable complete windows": usable},
            limitations="This threshold applies to the aggregate mean over the measured complete subset. Truncated and ineligible responses remain outside that subset. " + OBSERVED,
            alternatives=["One confirmed positive individual response.", "Strict, unrestricted and composition-controlled comparison."],
            decision="Choose an estimand, minimum complete support and relative threshold, or defer. The ten-round horizon remains fixed.",
        )


def _adjacent_game(coverage, funding):
    prefix = f"{funding}_game_adjacent_"
    same = coverage[prefix + "same_game_pairs"]
    cross = coverage[prefix + "cross_game_pairs"]
    missing = coverage[prefix + "same_game_stake_unavailable"] + coverage[prefix + "cross_game_stake_unavailable"]
    total = same + cross
    yield _marker(
        "F1-GAME", "state", "GAME_SWITCH", funding, _label(cross.gt(0), total.gt(0) & cross.eq(0)),
        source=[prefix + "same_game_pairs", prefix + "cross_game_pairs"],
        formula="At least one successive round pair in an accepted common gaming block has different exact observed game IDs.",
        opportunity="At least one successor pair within a common same-funding gaming block.",
        minimum="One comparable observed game pair to establish presence, or complete game identity evidence over all eligible pairs for absence.",
        positive="One or more observed cross-game pairs.", negative="At least one measured within-block pair and all such pairs have the same game.",
        reasons={"No structural opportunity": total.eq(0)},
        support={"same-game pairs": same, "cross-game pairs": cross},
        limitations="Differences in game IDs describe observed switches within an accepted block. " + OBSERVED,
        decision="Choose whether to retain recorded game switch as an independent descriptor.",
    )
    total_movements = sum(coverage[prefix + game + "_game_" + move]
                          for game in ("same", "cross") for move in ("increases", "decreases"))
    yield _marker(
        "F1-GAME", "state", "OBSERVED_STAKE_MOVEMENT", funding,
        _label(total_movements.gt(0), total.gt(0) & total_movements.eq(0) & missing.eq(0)),
        source=[prefix + kind + "_game_" + field for kind in ("same", "cross")
                for field in ("increases", "decreases", "pairs", "stake_unavailable")],
        formula="Any nonzero exact native stake change among same- or cross-game compatible adjacent round pairs.",
        opportunity="At least one adjacent pair within the same accepted gaming block.",
        minimum="Observed stakes at both endpoints for at least one positive pair or at all scoped pairs for a negative.",
        positive="An exact native arithmetic difference is nonzero.",
        negative="All eligible compatible pairs have observed exactly equal native stakes.",
        reasons={"No structural opportunity": total.eq(0), "Missing required inputs": missing.gt(0)},
        limitations="A sign or nonzero native stake difference does not require FX. This count retains below-threshold movements. " + OBSERVED,
    )
    for direction in ("increases", "decreases"):
        label = direction.removesuffix("s").upper()
        same_prefix = prefix + "same_game_"
        missing_same = coverage[same_prefix + "stake_unavailable"]
        same_count = coverage[same_prefix + direction]
        same_candidate = _marker(
            "F1-GAME", "state", f"SAME_GAME_STAKE_{label}", funding,
            _label(same_count.gt(0), same.gt(0) & same_count.eq(0) & missing_same.eq(0)),
            source=[same_prefix + field for field in ("pairs", direction, "stake_unavailable")],
            formula=f"Any consecutive accepted same-game, same-funding, within-block pair exhibits exact native stake {direction}.",
            opportunity="A same-game adjacent compatible pair in the session.",
            minimum="Known native endpoints at a positive pair, or at every scoped same-game pair for a negative.",
            positive=f"Accepted count of same-game {direction} is positive.",
            negative="There is structural opportunity, the directional count is zero, and stakes are observed at all scoped pairs.",
            reasons={"No structural opportunity": same.eq(0), "Missing required inputs": missing_same.gt(0)},
            rule_thresholds=[{"value": 0, "operator": ">" if direction == "increases" else "<", "units": "native stake change"}],
            support={"same-game pairs": same, "comparable same-game pairs": same - missing_same},
            limitations="Adjacent signs do not quantify the size of any particular same-game change. " + OBSERVED,
            alternatives=["Retain exact nonzero signed movement.", "Event-level relative bands require pair-specific magnitudes."],
        )
        yield same_candidate
        if funding in {"REAL", "BONUS"}:
            yield _pair_support_sensitivity(same_candidate, same - missing_same)
        for policy, eur, ratio in (("primary", 1, 0.50), ("sensitivity", 0.20, 0.25)):
            cross_prefix = prefix + "cross_game_"
            rule = cross_prefix + policy + "_"
            count = coverage[rule + "both_" + direction]
            unavailable_direction = coverage[rule + "unavailable_" + direction]
            stake_missing = coverage[cross_prefix + "stake_unavailable"]
            signed = 1 if direction == "increases" else -1
            op = ">=" if signed == 1 else "<="
            cross_candidate = _marker(
                "F1-GAME", "state", f"CROSS_GAME_STAKE_{label}", funding,
                _label(count.gt(0), cross.gt(0) & count.eq(0) & unavailable_direction.eq(0) & stake_missing.eq(0)),
                suffix=policy, source=[cross_prefix + "pairs", cross_prefix + "stake_unavailable",
                                      rule + "both_" + direction, rule + "unavailable_" + direction,
                                      rule + "absolute_only", rule + "relative_only", rule + "neither"],
                formula=f"At least one accepted cross-game pair exhibits exact native stake {direction} and passes both signed inclusive axes.",
                opportunity="An identified cross-game adjacent pair within the same compatible block.",
                minimum="Both exact monetary and relative axes, including positive origin stake, at a candidate positive pair. A negative excludes all pairs that might qualify in the requested direction.",
                positive="The directional both-axes count is positive.",
                negative="No confirmed directional pair, at least one cross-game opportunity, and no unavailable stakes or axes that could conceal that direction.",
                fixed=_fixed((1,), "==", "hybrid"),
                rule_thresholds=[{"value": signed * eur, "units": "nominal EUR change", "operator": op},
                                 {"value": signed * ratio, "units": "relative fraction", "operator": op}],
                reasons={"No structural opportunity": cross.eq(0), "Missing required inputs": stake_missing.gt(0),
                         "Unavailable denominator or EUR axis": unavailable_direction.gt(0)},
                support={"cross-game pairs": cross, "jointly available cross-game pairs": cross - coverage[rule + "unavailable"],
                         **{status: coverage[rule + status] for status in
                                                        ("both", "absolute_only", "relative_only", "neither", "unavailable")}},
                limitations="An incomplete joint comparison can leave directionally relevant pairs unresolved. A resolved single-axis pass does not satisfy this joint condition. " + OBSERVED,
                alternatives=["Primary conjunctive band.", "Sensitivity conjunctive band.", "Native sign without a materiality band."],
                decision="Choose which already defined inclusive conjunctive candidate to carry forward.",
            )
            yield cross_candidate
            if funding in {"REAL", "BONUS"} and policy == "primary":
                yield _pair_support_sensitivity(cross_candidate, cross - coverage[rule + "unavailable"])


def _pair_support_sensitivity(candidate, comparable):
    definition, values = candidate
    enough = comparable.ge(5)
    return definition | {
        "marker_id": definition["marker_id"] + ".min5pairs",
        "minimum_evidence": definition["minimum_evidence"] + " Explore a minimum of five comparable pairs.",
        "positive_rule": "At least five comparable pairs. " + definition["positive_rule"],
        "negative_rule": "At least five comparable pairs. " + definition["negative_rule"],
        "null_conditions": definition["null_conditions"] + ["Fewer than five comparable pairs"],
        "null_reasons": definition["null_reasons"] | {"Fewer than five comparable pairs": ~enough},
        "owner_decision": "Choose the structural minimum or the exploratory five-pair minimum.",
        "disposition": "Multiple viable candidates",
    }, values.where(enough)


def _game_responses(state, coverage, funding):
    for kind in ("loss", "win"):
        prefix = f"{funding}_game_{kind}_"
        trigger = prefix + "triggers"
        triggers = coverage[trigger]
        concept = f"POST_{kind.upper()}_ESCALATION"
        for mode, feature, formula in (
            ("unrestricted_complete", None, "Compare each original complete following mean with its positive trigger stake."),
            ("strict_complete", prefix + "strict_complete_relative_mean",
             "Compare each complete uninterrupted same-game following mean with its positive trigger stake."),
            ("matched_prepost", prefix + "matched_prepost_relative_mean",
             "Compare complete pre/post window means over shared games, weighted on both sides by each shared game's pre-window round share, and divide by the positive weighted pre-window mean."),
        ):
            pair_count = prefix + mode + "_relative_count"
            usable = coverage[pair_count]
            increase = prefix + mode + "_relative_increase"
            observed = coverage[increase]
            missing_denominator = None
            if mode == "matched_prepost":
                missing_denominator = coverage[prefix + "matched_prepost_windows"].gt(
                    coverage[prefix + "matched_prepost_positive_denominator"]
                )
            if feature is not None:
                yield from _trigger_mean(
                    "F1-GAME", concept, funding, state[feature], usable, triggers, feature, pair_count, trigger,
                    mode, "Mean of signed relative responses. " + formula, denominator_missing=missing_denominator,
                )
            yield _marker(
                "F1-GAME", "state", concept, funding,
                _label(observed.gt(0), triggers.gt(0) & usable.eq(triggers) & observed.eq(0)),
                suffix=mode + ".any_positive", source=[increase, pair_count, trigger],
                label=f"Any complete individual {kind} response with higher {mode.replace('_', ' ')} stake",
                formula=f"At least one complete comparable response has positive exact relative change greater than zero. {formula}",
                opportunity="At least one accepted observed loss or significant-win trigger, as named.",
                minimum="One complete comparable positive response establishes presence. Evaluated absence requires every accepted trigger to supply its comparable complete response.",
                positive="At least one published exact positive-direction count.",
                negative="Every trigger supplies one valid complete comparison and the count of positive directions is zero.",
                reasons={"No structural opportunity": triggers.eq(0),
                         "Truncated response": triggers.gt(usable) & triggers.gt(0),
                         **({"Unavailable denominator": missing_denominator} if missing_denominator is not None else {})},
                rule_thresholds=[{"value": 0, "operator": ">", "units": "exact relative change fraction"}],
                support={"observed triggers": triggers, "usable complete windows": usable, "positive complete windows": observed},
                limitations="Unresolved triggers may coexist with confirmed positives. Larger event-level response bands require individual magnitudes absent from these counts. " + OBSERVED,
                alternatives=["Threshold the aggregate mean over complete responses.", "Defer event-level magnitude until individual responses are available."],
                decision="Choose whether to carry the existential exact-sign definition forward alongside the separate response means.",
            )
        yield _marker(
            "F1-GAME", "state", concept, funding, None, suffix="any_above_magnitude",
            source=[prefix + "unrestricted_complete_relative_increase"],
            label=f"Any individual {kind} response exceeding a positive magnitude",
            formula="At least one individual complete response exceeds a specified positive relative magnitude.",
            opportunity="A trigger with individually observed comparable complete response.",
            minimum="Exact individual response magnitudes or threshold-specific counts.",
            limitations="Published directions and means cannot resolve an existential positive-magnitude threshold. " + OBSERVED,
            decision="Defer unless individual response magnitudes are obtained under the unchanged ten-round windows.",
        )


def _composition_conditions(coverage, prefix):
    origin, destination = coverage[prefix + "origin_rounds"], coverage[prefix + "destination_rounds"]
    shared = coverage[prefix + "shared_games"]
    both = origin.gt(0) & destination.gt(0)
    condition = pd.Series("both endpoints without eligible play", index=origin.index)
    condition.loc[origin.gt(0) & destination.eq(0)] = "destination without eligible play"
    condition.loc[origin.eq(0) & destination.gt(0)] = "origin without eligible play"
    condition.loc[both & shared.eq(0)] = "both observed, disjoint game sets"
    condition.loc[both & shared.gt(0)] = "both observed, shared game sets"
    return condition, both, shared


def _game_links(transition, coverage, funding):
    prefix = f"{funding}_game_link_"
    condition, both, shared = _composition_conditions(coverage, prefix)
    jaccard, relative = prefix + "jaccard", prefix + "controlled_relative_change"
    j_values = transition[jaccard].where(both)
    origin_coverage, destination_coverage = (coverage[prefix + side + "_shared_round_share"] for side in ("origin", "destination"))
    positive_origin = coverage[prefix + "controlled_positive_origin_mean"]
    common_sources = [prefix + "origin_rounds", prefix + "destination_rounds", prefix + "shared_games"]
    common_support = {"endpoint composition category": condition, "shared games": shared,
                      "origin shared-game round share": origin_coverage,
                      "destination shared-game round share": destination_coverage}
    yield _marker(
        "F1-GAME", "transition", "GAME_COMPOSITION_SHIFT", funding, j_values,
        source=[jaccard, *common_sources], direction="lower", units="game-set Jaccard fraction", calibrate=True,
        formula="Number of shared unique eligible games divided by union game count for the two observed funding-specific endpoints.",
        opportunity="Both common adjacent endpoints have observed funding-specific play.",
        minimum="At least one eligible round with game identity at each endpoint, and nonempty observed union.",
        fixed=_fixed((0, 0.25, 0.50), "<=", "fixed"),
        reasons={"No structural opportunity": ~both},
        support=common_support,
        limitations="Jaccard compares distinct observed games rather than proportions of rounds. A zero from only one observed endpoint is masked. " + OBSERVED,
        alternatives=["Any difference in observed game sets (Jaccard < 1).", "A separate composition-share analysis would require a different statistic."],
        decision="Choose an overlap candidate and retain the both-endpoints requirement.",
    )
    for name, direction, conditioning, inclusive, strict, sign in _directions():
        for share in (0, 0.50, 0.80):
            enough_shared = origin_coverage.ge(share) & destination_coverage.ge(share)
            use = both & shared.gt(0) & positive_origin & enough_shared
            yield _marker(
                "F1-GAME", "transition", f"GAME_CONTROLLED_STAKE_{name}", funding, transition[relative].where(use),
                suffix=None if share == 0 else f"share{int(share * 100)}",
                source=[relative, prefix + "controlled_positive_origin_mean", *common_sources,
                        prefix + "origin_shared_round_share", prefix + "destination_shared_round_share"],
                formula="Destination minus origin weighted nominal stake in shared games, divided by the weighted origin mean. Both weights are origin round shares within shared games.",
                opportunity="Observed funding-specific play and at least one shared exact game on an eligible common link.",
                minimum=f"Positive origin weighted stake and finite comparable relative change. Shared games cover at least {share:.0%} of rounds at each endpoint, and at least one shared game is always required.",
                direction=direction, conditioning=conditioning, units="fraction", calibrate=True,
                fixed=_fixed((0,), strict, "relative") + _fixed(tuple(sign * f for f in (0.10, 0.25, 0.50)), inclusive, "relative"),
                reasons={"No structural opportunity": ~both,
                         "No shared games": both & shared.eq(0),
                         "Unavailable denominator": both & shared.gt(0) & ~positive_origin,
                         "Insufficient observations": both & shared.gt(0) & ~enough_shared},
                support=common_support,
                limitations="Shared-game conditioning omits game composition changes outside the intersection. Weighting is tied to the observed origin. " + OBSERVED,
                alternatives=["Whole-mix F0 link mean change.", "Shared-game round coverage comparisons at 0%, 50% and 80% minima."],
                decision="Choose a relative directional band and minimum shared-game-round coverage at each endpoint.",
            )


HISTORY_SCOPE_KEYS = {
    "adjacent_switch": "session_id",
    "within_deposit": "session_id",
    "within_bonus_credit": "session_id",
    "cross_deposit": "transition_id",
    "cross_bonus_credit": "transition_id",
}


def _historical_destinations(history):
    for context, key in HISTORY_SCOPE_KEYS.items():
        complete = history.loc[history["scope"].eq(context)].rename(columns={"observation_id": key})
        key_columns = ["player_id", key, "comparison_ordinal"]
        # Each source context has its own opportunity index. Match across widths and funding
        # within that context, while keeping financial endpoints distinct from adjacent switches.
        observed = complete.set_index(key_columns)
        if not observed.index.is_unique:
            raise ValueError("Historical destination evidence has duplicate opportunity keys")
        for funding in FUNDINGS:
            same_funding = observed["funding"].eq(funding)
            reference = observed["prior_reference_available"]
            first = observed["first_observed_game_visit"]
            short_reference = same_funding & ~first & ~reference
            history_source = ["prior_count", "prior_reference_available", "first_observed_game_visit"]
            support = {
                "compatible prior stakes": observed["prior_count"].where(same_funding),
                "first observed destination game visit": first.where(same_funding),
                "history eligible (20 prior compatible stakes)": reference.where(same_funding),
                "prior median in nominal EUR": observed["prior_median_eur"].where(same_funding),
                "prior IQR in nominal EUR": (observed["prior_p75_eur"] - observed["prior_p25_eur"]).where(same_funding),
                "prior P95 in nominal EUR": observed["prior_p95_eur"].where(same_funding),
            }
            for width in (1, 5, 10):
                prefix = f"rounds_{width}_"
                window = observed[prefix + "complete"]
                amount = observed[prefix + "above_prior_p95"]
                usable = same_funding & reference & window
                for statistic, concept, field, units in (
                    ("p95", "DESTINATION_GAME_STAKE_ABOVE_PRIOR_P95", "above_prior_p95", "binary"),
                    ("absolute", "DESTINATION_GAME_STAKE_ABOVE_PRIOR_MEDIAN", "delta_from_prior_median_eur", "nominal EUR"),
                    ("relative", "DESTINATION_GAME_STAKE_ABOVE_PRIOR_MEDIAN", "relative_to_prior_median", "fraction"),
                ):
                    if width > 1 and statistic != "p95":
                        continue
                    reasons = {"Incompatible funding": ~same_funding,
                               "Missing historical reference (first observed game visit)": same_funding & first,
                               "Missing historical reference (fewer than 20 prior compatible stakes)": short_reference,
                               "Truncated response": same_funding & reference & ~window}
                    source = prefix + field
                    value = _number(observed[source].where(usable))
                    if statistic == "p95":
                        formula = f"Median stake over {width} round(s) beginning at the observed destination is strictly above the frozen prior destination-game P95."
                        fixed = _fixed((1,), "==", "personal")
                        direction = "binary"
                    elif statistic == "absolute":
                        formula = "Destination stake minus the frozen prior median in nominal EUR."
                        fixed = _fixed((0,), ">", "personal")
                        direction = "upper"
                        reasons["Missing required inputs"] = usable & value.isna()
                    else:
                        formula = "(Destination stake minus the frozen prior median) divided by the positive frozen prior median."
                        fixed = _fixed((0,), ">", "personal") + _fixed((0.25, 0.50), ">=", "personal")
                        direction = "upper"
                        reasons["Unavailable denominator"] = usable & value.isna()
                    yield _marker(
                        "F1-GAME", "history", concept, funding, value,
                        suffix=f"{context}.{statistic}.rounds{width}", source=[source, prefix + "complete", *history_source],
                        key_columns=key_columns, comparison_scope=context,
                        formula=formula,
                        opportunity=f"An accepted {context.replace('_', ' ')} cross-game destination in the restricted evidence ledger.",
                        minimum=f"At least 20 strictly preceding eligible stakes for the destination game and funding. The full {width}-round destination window must stay in one same-game run in one common block.",
                        units=units, direction=direction, fixed=fixed, reasons=reasons,
                        historical="Exact (player_id, destination game_id, funding_source) reference immediately before destination source position. Uses ordered observed stakes, with type-7 interpolated P25/P50/P75/P95. All future windows retain this same frozen reference.",
                        availability="At the destination round for width one. For a full-width descriptor, after the last compatible scored round with the reference frozen before the destination.",
                        limitations="Previous stakes are a descriptive baseline. First observed visit is account/game across funding while eligible reference history is funding-specific. These samples are selected observed cross-game destination opportunities. " + OBSERVED,
                        decision="Choose median deviation or prior P95 with a separate persistence width, or defer pending more reference coverage.",
                        alternatives=["One-round deviation versus complete five- and ten-round persistence.", "Median, interquartile range and prior P95 give separate descriptive context."],
                        support={**support, "window complete": window.where(same_funding),
                                 "inside prior IQR": observed[prefix + "inside_prior_iqr"].where(usable),
                                 "above prior P95": amount.where(usable)},
                    )


def build(inputs):
    """Yield isolated F0 and F1 definitions and their existing evidence descriptors."""
    from audit.marker_phase_a_stats import personal_candidates

    links = inputs["common"]["adjacent_links"]
    sessions = inputs["common"]["sessions"]
    f0, f1, game = (inputs[rep] for rep in ("F0", "F1", "F1-GAME"))
    for definition, values in _f0_state(f0["state"]):
        yield definition, values
        # Keep personal reference alternatives bounded to the duration, median/mean
        # per-round stake, and intensity descriptors with their principal coverage here.
        if not definition["marker_id"].endswith("min5"):
            yield from personal_candidates(definition, values, sessions)
    yield from _f0_transition(f0["state"], f0["transition"], f0["transition_coverage"], links)
    yield from _f1_control(f1["state"], f1["state_coverage"], f1["transition"], f1["transition_coverage"], links)
    for funding in FUNDINGS:
        yield from _adjacent_game(game["state_coverage"], funding)
        yield from _game_responses(game["state"], game["state_coverage"], funding)
        yield from _game_links(game["transition"], game["transition_coverage"], funding)
    yield from _historical_destinations(inputs["history"])
