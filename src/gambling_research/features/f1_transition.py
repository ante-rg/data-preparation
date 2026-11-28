"""F1 endpoint changes and direct financial associations on common adjacent links."""

from collections import Counter
from decimal import Context, Decimal, DecimalException, Inexact, MAX_EMAX, MAX_PREC, MIN_EMIN
from fractions import Fraction
from math import isfinite
from numbers import Integral, Real

from .f1_inputs import FUNDINGS, SECOND_NS


_DELTA_EXCLUSIONS = {f"{funding}_{name}" for funding in FUNDINGS
                     for name in ("losing_rounds", "loss_triggers", "loss_run_rounds")}
_TERMINAL_KNOWN_NEGATIVE = ("last_round_nonloss", "origin_deposit_reset")
_TERMINAL_STATUSES = ("eligible", "no_rounds", *_TERMINAL_KNOWN_NEGATIVE, "origin_continuity_break")
_SEARCH_STATUSES = ("not_searched", "first_destination_round", "deposit_reset", "destination_end",
                    "continuity_barrier")
_FOLLOWUP_STATUSES = ("not_applicable", "observed_compatible_round", "continuity_barrier", "destination_end")
_LINK_FIELDS = {"player_id", "transition_id", "from_session_id", "to_session_id", "structurally_eligible"}
_BONUS_CLASSES = {
    "balance_credit": "bonus_credit", "balance_debit": "bonus_debit",
    "balance_update_zero": "bonus_zero", "balance_update_unknown": "bonus_missing",
    "free_round_payout_record": "free_round_payout", "free_round_status_record": "free_round_status",
    "free_bet_award_record": "free_bet_award", "free_bet_action": "free_bet_action",
}


def _field(kind, unit, definition, *, nullable=False, allowed=None):
    spec = {"type": kind, "unit": unit, "definition": definition, "nullable": nullable}
    if allowed is not None:
        spec["allowed"] = list(allowed)
    return spec


TRANSITION_COVERAGE = {
    "terminal_status": _field("string", "status", "Witnessed origin loss condition.", allowed=_TERMINAL_STATUSES),
    "terminal_funding": _field("string", "funding", "Funding of the diagnosed final origin round.",
                               nullable=True, allowed=FUNDINGS),
    "relation_search_status": _field("string", "status", "Recorded stop of the compatible financial prefix.",
                                     allowed=_SEARCH_STATUSES),
    "relation_followup_status": _field("string", "status", "Compatible destination follow-up for linked events.",
                                       allowed=_FOLLOWUP_STATUSES),
    "unavailable_origin_features": _field("list_string", "feature name", "Comparable fields lacking an origin value."),
    "unavailable_destination_features": _field("list_string", "feature name",
                                              "Comparable fields lacking a destination value."),
    "invalid_numeric_features": _field("list_string", "feature name", "Nonrepresentable optional Float64 results."),
    "deposit_stake_change_pairs": _field("int64", "events", "Linked deposits with a comparable first-round stake."),
    "bonus_credit_stake_change_pairs": _field("int64", "events", "Linked credits with a comparable first-round stake."),
    "destination_deposits_after_first_round": _field("int64", "events",
                                                    "Destination deposits excluded by the first-round boundary."),
    "bonus_credits_after_deposit_reset": _field("int64", "events",
                                               "Compatible prefix credits excluded after the first deposit resets evidence."),
    **{f"prefix_{kind}_count": _field("int64", "events", f"Observed {kind} records before a reset or barrier.")
       for kind in (*_BONUS_CLASSES.values(), "ambiguous_award_status")},
}


def _relation_specs(relation):
    subject = "first compatible destination deposit" if relation == "deposit" else "distinct compatible bonus-balance credit"
    evaluated = "Null for unrelated funding, an unresolved terminal condition, or an obstructed unmatched prefix."
    requires_event = "Null when no corresponding observed association is available."
    specs = {
        "count": ("int64", "events", f"Number of recorded {subject} associations after the terminal loss run.",
                  evaluated, "No corresponding event in the evaluated prefix, or a witnessed origin reset.",
                  "Evaluated terminal condition and compatible pre-round, pre-reset context."),
        "origin_loss_run_length": ("int64", "rounds", "Observed length of the linked origin terminal loss run.",
                                   requires_event, "Linked observed runs contain at least one losing round.", "One linked run."),
        "origin_loss_amount_eur": ("decimal128_38_2", "EUR", "Positive observed terminal loss magnitude, converted to EUR.",
                                   requires_event + " An available fixed FX conversion is required.",
                                   "An observed positive magnitude can round to zero in cents.", "One linked run."),
        "total_amount_eur": ("decimal128_38_2", "EUR", f"Total magnitude of linked {subject} events, converted to EUR.",
                             requires_event + " An available fixed FX conversion is required.",
                             "A positive observed magnitude can round to zero in cents.", "All linked financial events."),
        "mean_loss_to_event_seconds": ("float64", "seconds", "Mean delay from the final origin losing round to each linked event.",
                                       requires_event, "A recorded UTC tie contributes zero delay.", "All linked financial events."),
        "followup_count": ("int64", "events", "Linked events followed by a compatible eligible round in the destination.",
                           requires_event, "No eligible compatible continuation in the recorded destination scope.",
                           "All linked financial events."),
        "mean_event_to_round_seconds": ("float64", "seconds", "Mean delay from each linked event to its first compatible destination round.",
                                        "Null without a compatible observed destination round.",
                                        "A recorded UTC tie contributes zero delay.", "Linked events with a compatible first round."),
        "mean_first_stake_change": ("float64", "fraction", "Mean first-round stake / final origin losing stake minus one.",
                                    "Null without a compatible first round in the origin funding and positive origin stake.",
                                    "Equal comparable stakes produce zero change.",
                                    "Linked events with a comparable first round and positive origin stake."),
        **{
            f"followup_{funding.lower()}_count": (
                "int64", "events", f"Linked events followed by a compatible first destination round funded as {funding}.",
                requires_event, f"No compatible first destination round in {funding} for any linked event.",
                "All linked financial events.",
            ) for funding in FUNDINGS
        },
    }
    return {
        name: {
            **_field(kind, unit, definition, nullable=True),
            "null_rule": null_rule,
            "zero_rule": zero_rule,
            "denominator": denominator,
            **({"rounding": "ordinary"} if kind == "decimal128_38_2" else {}),
        }
        for name, (kind, unit, definition, null_rule, zero_rule, denominator) in specs.items()
    }


_DIRECT_FEATURES = {
    f"{funding}_cross_{relation}_after_loss_{suffix}": {
        **spec,
        "funding": funding,
        "relation": relation,
        "group": "direct_association",
        "observation_rule": "One structurally eligible common adjacent link and its diagnosed origin funding.",
    }
    for funding in FUNDINGS
    for relation in ("deposit", "bonus_credit")
    for suffix, spec in _relation_specs(relation).items()
}


def transition_features(state_fields):
    """Return descriptive endpoint changes and direct observed relation fields."""
    changes = {}
    for name, field in state_fields.items():
        if name in _DELTA_EXCLUSIONS:
            continue
        money = field["type"] == "decimal128_38_2"
        zero = "Matching available endpoint values give zero change."
        if money:
            zero += " A signed sub-cent difference can round to zero at export."
        changes[f"abs_change__{name}"] = {
            **_field(field["type"], field["unit"], f"Unrounded destination {name} minus unrounded origin {name}.",
                     nullable=True),
            "source_feature": name,
            "funding": field.get("funding"),
            "group": "endpoint_change",
            "operator": "destination - origin",
            "endpoint_comparability": "Matching account, feature definition, funding and response horizon across adjacent sessions.",
            "denominator": "Both endpoint measurements are available under the same state definition.",
            "null_rule": "Null when either endpoint is unavailable or an optional change is nonrepresentable as Float64.",
            "zero_rule": zero,
            **({"rounding": "ordinary"} if money else {}),
        }
    return changes | _DIRECT_FEATURES


def _exact_sum(values):
    nonzero = [value for value in values if value]
    if not nonzero:
        return Decimal(0)
    if len(nonzero) == 1:
        return nonzero[0]
    least = min(value.as_tuple().exponent for value in nonzero)
    greatest = max(value.adjusted() for value in nonzero)
    precision = greatest - least + 1 + len(str(len(nonzero)))
    if precision > MAX_PREC:
        raise OverflowError("F1 exact monetary calculation exceeds Decimal precision")
    context = Context(prec=precision, Emin=MIN_EMIN, Emax=MAX_EMAX)
    context.traps[Inexact] = True
    try:
        result = nonzero[0]
        for value in nonzero[1:]:
            result = context.add(result, value)
    except DecimalException as exc:
        raise OverflowError("F1 exact monetary calculation exceeds Decimal range") from exc
    return result


def _float_value(value, name, invalid):
    try:
        result = float(value)
    except OverflowError:
        result = None
    if result is None or not isfinite(result) or (result == 0 and value != 0):
        invalid.append(name)
        return None
    return result


def _eur(amount, fx, currency):
    converted = fx.convert(amount, currency)
    if converted.status in {"invalid_amount", "unrepresentable_amount"}:
        raise OverflowError(f"F1 amount cannot be converted to EUR ({converted.status})")
    return converted.eur_amount


def _blank_diagnostics():
    coverage = {name: 0 for name, spec in TRANSITION_COVERAGE.items() if spec["type"] == "int64"}
    coverage.update(relation_search_status="not_searched", relation_followup_status="not_applicable",
                    invalid_numeric_features=[])
    return coverage


def _prefix_events(origin, destination, events):
    # The common context is link-local. Check its source range before using
    # any record, including zero-value and excluded source classes.
    if any(not origin.last_position < event.position < destination.first_position for event in events):
        raise ValueError("F1 intersession context is outside the adjacent common link")
    first_round = next(iter(destination.rounds), None)
    if first_round is None:
        prefix = tuple(destination.events)
    else:
        prefix = tuple(event for event in destination.events if event.position < first_round.position)
    combined = tuple(events) + prefix
    positions = [event.position for event in combined]
    if any(left >= right for left, right in zip(positions, positions[1:])):
        raise ValueError("F1 link context must be unique and ordered by source position")
    return first_round, combined


def _scan_prefix(origin, destination, terminal, events, coverage):
    first_round, prefix = _prefix_events(origin, destination, events)
    if first_round is not None:
        coverage["destination_deposits_after_first_round"] = sum(
            event.is_deposit and event.position > first_round.position for event in destination.events
        )
    if terminal.status != "eligible":
        return {}, False, None

    last_loss = terminal.evidence.last_round
    deposits, credits = [], []
    source_counts = Counter()
    for index, event in enumerate(prefix):
        if event.segment != last_loss.segment:
            stop = "continuity_barrier"
            break
        if event.is_deposit:
            if event.position < destination.first_position:
                raise ValueError("An observed positive deposit must belong to an activity session")
            deposits.append(event)
            stop = "deposit_reset"
            for subsequent in prefix[index + 1:]:
                if subsequent.segment != last_loss.segment:
                    break
                coverage["bonus_credits_after_deposit_reset"] += int(subsequent.is_bonus_credit)
            break
        classification = _BONUS_CLASSES.get(event.bonus_classification)
        if classification is not None:
            source_counts[classification] += 1
        elif event.kind == "BonusAwarded":
            source_counts["ambiguous_award_status"] += 1
        if event.is_bonus_credit:
            credits.append(event)
    else:
        end_segment = first_round.segment if first_round is not None else destination.end_segment
        if end_segment != last_loss.segment:
            stop = "continuity_barrier"
        else:
            stop = "first_destination_round" if first_round is not None else "destination_end"

    for kind, count in source_counts.items():
        coverage[f"prefix_{kind}_count"] = count
    coverage["relation_search_status"] = stop
    following = None
    if deposits or credits:
        if first_round is not None and first_round.segment == last_loss.segment:
            following = first_round
            status = "observed_compatible_round"
        elif destination.end_segment != last_loss.segment:
            status = "continuity_barrier"
        else:
            status = "destination_end"
        coverage["relation_followup_status"] = status
    return {"deposit": deposits, "bonus_credit": credits}, stop != "continuity_barrier", following


def _set_relations(output, coverage, terminal, associations, searched, following, fx, currency):
    funding = terminal.funding
    if funding is None:
        return
    for relation in ("deposit", "bonus_credit"):
        prefix = f"{funding}_cross_{relation}_after_loss_"
        events = associations.get(relation, ())
        if not events:
            if searched or terminal.status in _TERMINAL_KNOWN_NEGATIVE:
                output[prefix + "count"] = 0
            continue

        evidence = terminal.evidence
        last = evidence.last_round
        size = len(events)
        invalid = coverage["invalid_numeric_features"]
        delay = Fraction(sum(event.timestamp_ns - last.timestamp_ns for event in events), size * SECOND_NS)
        output.update({
            prefix + "count": size,
            prefix + "origin_loss_run_length": evidence.length,
            prefix + "origin_loss_amount_eur": _eur(evidence.loss, fx, currency),
            prefix + "total_amount_eur": _eur(_exact_sum(event.amount for event in events), fx, currency),
            prefix + "mean_loss_to_event_seconds": _float_value(delay, prefix + "mean_loss_to_event_seconds", invalid),
            prefix + "followup_count": size if following is not None else 0,
            **{prefix + f"followup_{kind.lower()}_count": (
                size if following is not None and following.funding == kind else 0
            ) for kind in FUNDINGS},
        })
        if following is not None:
            delay = Fraction(sum(following.timestamp_ns - event.timestamp_ns for event in events), size * SECOND_NS)
            name = prefix + "mean_event_to_round_seconds"
            output[name] = _float_value(delay, name, invalid)
            if following.funding == funding:
                change = Fraction(following.stake) / Fraction(last.stake) - 1
                name = prefix + "mean_first_stake_change"
                coverage[f"{relation}_stake_change_pairs"] = size
                output[name] = _float_value(change, name, invalid)


def _difference(left, right, spec, name, invalid):
    kind = spec["type"]
    if kind == "decimal128_38_2":
        if not all(isinstance(value, Decimal) and value.is_finite() for value in (left, right)):
            raise ValueError("F1 monetary endpoints must be finite Decimal values")
        return _exact_sum((right, left.copy_negate()))
    if kind == "int64":
        if not all(isinstance(value, Integral) and not isinstance(value, bool) for value in (left, right)):
            raise ValueError("F1 count endpoints must be integers")
        result = int(right) - int(left)
        if not -(2**63) <= result < 2**63:
            raise OverflowError("F1 count change exceeds int64")
        return result
    if kind == "float64":
        if not all(isinstance(value, Real) and not isinstance(value, bool) and isfinite(value) for value in (left, right)):
            raise ValueError("F1 continuous endpoints must be finite numbers")
        return _float_value(float(right) - float(left), name, invalid)
    raise ValueError(f"Unsupported F1 change type {kind!r}")


def _state_index(sessions, state_rows, state_fields):
    expected = {"player_id", "session_id", *state_fields}
    states = {}
    adjacent = {}
    previous = None
    for ordinal, (session, row) in enumerate(zip(sessions, state_rows, strict=True), start=1):
        key = session.session_id
        if (set(row) != expected or key in states or row["session_id"] != key
                or row["player_id"] != session.player_id):
            raise ValueError("F1 state rows must match the complete ordered common session index")
        if previous is not None:
            if previous.player_id != session.player_id or previous.last_position >= session.first_position:
                raise ValueError("F1 scope requires ordered sessions from one account")
            adjacent[previous.session_id] = session.session_id
        states[key] = (session, row, ordinal)
        previous = session
    return states, adjacent


def _checked_terminal(terminal, origin):
    if terminal.status not in _TERMINAL_STATUSES or terminal.funding not in (*FUNDINGS, None):
        raise ValueError("Invalid F1 terminal evidence status or funding")
    if terminal.status in _TERMINAL_KNOWN_NEGATIVE and terminal.funding is None:
        raise ValueError("A resolved terminal refutation requires diagnosed origin funding")
    if terminal.status != "eligible":
        return
    evidence = terminal.evidence
    if (evidence is None or evidence.length < 1 or evidence.loss <= 0
            or evidence.last_round != origin.rounds[-1] or evidence.last_round.funding != terminal.funding
            or evidence.last_round.payout >= evidence.last_round.stake
            or evidence.last_round.segment != origin.end_segment):
        raise ValueError("Eligible terminal loss evidence must describe the origin's final compatible losing round")


def extract_transitions(sessions, state_rows, terminal_by_session, links, intersession, *, fx, currency, state_fields,
                        observe_relation=None):
    """Return values and coverage in the supplied eligible common link order."""
    states, adjacent = _state_index(sessions, state_rows, state_fields)
    feature_specs = transition_features(state_fields)
    changes = {column: spec for column, spec in feature_specs.items() if spec["group"] == "endpoint_change"}
    rows, diagnostics = [], []
    seen_links, seen_origins = set(), set()
    for link in links:
        if not _LINK_FIELDS <= link.keys() or type(link["structurally_eligible"]) is not bool:
            raise ValueError("F1 requires valid common link keys and eligibility")
        origin_key, destination_key = link["from_session_id"], link["to_session_id"]
        transition_key = link["transition_id"]
        if (transition_key in seen_links or origin_key in seen_origins or adjacent.get(origin_key) != destination_key
                or origin_key not in states or destination_key not in states):
            raise ValueError("F1 common links must be unique and connect consecutive same-account sessions")
        origin, origin_row, ordinal = states[origin_key]
        destination, destination_row, _ = states[destination_key]
        if (link["player_id"] != origin.player_id or link.get("transition_ordinal", ordinal) != ordinal
                or link.get("from_event_position", origin.last_position) != origin.last_position
                or link.get("to_event_position", destination.first_position) != destination.first_position):
            raise ValueError("F1 common link endpoint references do not match its sessions")
        seen_links.add(transition_key)
        seen_origins.add(origin_key)
        if not link["structurally_eligible"]:
            continue

        key = {"player_id": link["player_id"], "transition_id": transition_key}
        output = key | dict.fromkeys(feature_specs)
        coverage = key | _blank_diagnostics()
        unavailable_origin, unavailable_destination = [], []
        for column, spec in changes.items():
            source = spec["source_feature"]
            left, right = origin_row[source], destination_row[source]
            if left is None:
                unavailable_origin.append(source)
            if right is None:
                unavailable_destination.append(source)
            if left is not None and right is not None:
                output[column] = _difference(left, right, spec, column, coverage["invalid_numeric_features"])
        terminal = terminal_by_session[origin_key]
        _checked_terminal(terminal, origin)
        coverage.update(terminal_status=terminal.status, terminal_funding=terminal.funding,
                        unavailable_origin_features=unavailable_origin,
                        unavailable_destination_features=unavailable_destination)
        associations, searched, following = _scan_prefix(origin, destination, terminal,
                                                           intersession.get(transition_key, ()), coverage)
        _set_relations(output, coverage, terminal, associations, searched, following, fx, currency)
        if observe_relation is not None and terminal.evidence is not None:
            last = terminal.evidence.last_round
            for kind, events in associations.items():
                for event in events:
                    observe_relation(transition_key, last.funding, kind, event.timestamp_ns - last.timestamp_ns,
                                     following.timestamp_ns - event.timestamp_ns if following is not None else None)
        rows.append(output)
        diagnostics.append(coverage)
    return rows, diagnostics
