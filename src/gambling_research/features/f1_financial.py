"""Within-session associations with observed loss prefixes and financial events."""

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from decimal import Context, Decimal, Inexact, MAX_EMAX, MIN_EMIN, Overflow
from fractions import Fraction
from math import isfinite

from .f1_inputs import FUNDINGS, SECOND_NS, LossEvidence, Round, SourceEvent


_NAMES = {
    "deposit": ("deposit_after_loss", "loss_deposit_links", "loss_deposit_links_beyond_gap",
                "mean_loss_to_deposit_seconds", "deposit"),
    "bonus_credit": ("bonus_credit_after_loss", "bonus_credit_after_loss_count",
                     "bonus_credit_after_loss_beyond_gap_count", "mean_loss_to_bonus_credit_seconds", "credit"),
}
_SUBJECT = {"deposit": "positive DepositWithdraw", "bonus_credit": "observed positive bonus-balance credit"}
_MEAN_NULL = "Null when the required observations are absent or the value is not representable."
_COUNT_ZERO = "Zero when no records satisfy this count in the measured session and funding scope."
_SOURCE_CLASSES = {
    "BonusAwarded": "bonus_awarded_unverified_record_count",
    "FreeRound": "free_round_payout_record_count",
    "FreeRoundChanged": "free_round_status_record_count",
    "FreeBetAwarded": "free_bet_award_record_count",
    "GameAction:fbbet": "free_bet_action_record_count",
    "GameAction:fbwin": "free_bet_action_record_count",
}


def _feature(kind, unit, definition, denominator, zero_rule, *, null_rule=None):
    spec = {
        "type": kind, "unit": unit, "definition": definition, "denominator": denominator,
        "nullable": null_rule is not None,
        "null_rule": null_rule or "Always measured for an admitted session and funding scope.",
        "zero_rule": zero_rule,
    }
    if kind == "decimal128_38_2":
        spec["rounding"] = "ordinary"
    return spec


def _count(definition):
    return _feature("int64", "count", definition, "None (count of records)", _COUNT_ZERO)


def _mean(unit, definition, denominator, zero_rule):
    return _feature("float64", unit, definition, denominator, zero_rule, null_rule=_MEAN_NULL)


def _money(definition):
    return _feature(
        "decimal128_38_2", "EUR", definition, "Associated financial events in this group",
        "Qualified magnitudes are positive. Final cent rounding can produce a published zero.",
        null_rule="Null without an associated event or an available frozen FX conversion.",
    )


def _relation_fields(kind):
    prefix, count, beyond_gap, mean_delay, amount_name = _NAMES[kind]
    subject = _SUBJECT[kind]
    return {
        count: _count(f"Distinct in-session {subject} records with active observed loss evidence."),
        beyond_gap: _count(f"Associated {subject} records strictly beyond the gaming gap from the final loss."),
        mean_delay: _mean("seconds", f"Mean elapsed time from the final losing round to its associated {subject}.",
                          "Associated events", "Zero if all associated events tie their final loss in UTC time."),
        f"{prefix}_compatible_followup_count": _count(
            "Associations with a first subsequent eligible round in the same conservative segment and activity session."),
        f"{prefix}_same_block_followup_count": _count(
            "Associations whose first subsequent compatible round is in the original common gaming block."),
        f"{prefix}_mean_loss_run_length": _mean(
            "rounds", "Mean observed loss-prefix length at the time of the associated event.",
            "Associated events", "A measured prefix contains at least one observed losing round."),
        f"{prefix}_mean_observed_loss_eur": _money(
            "Mean positive native loss-prefix magnitude, converted using the frozen EUR snapshot."),
        f"{prefix}_mean_{amount_name}_eur": _money(f"Mean associated positive {subject} amount in frozen EUR."),
        f"{prefix}_mean_{amount_name}_to_round_seconds": _mean(
            "seconds", "Mean elapsed time from the financial event to the first subsequent compatible eligible round.",
            "Associations with compatible follow-up", "Zero if all matched round timestamps tie their event."),
    }


_FINANCIAL_FIELDS = {
    **_relation_fields("deposit"), **_relation_fields("bonus_credit"),
    "mean_first_stake_change_after_deposit": _mean(
        "fraction", "Mean of first subsequent compatible stake divided by final losing stake minus one.",
        "Deposits with a first compatible round in the original gaming block and positive final losing stake",
        "Zero when the mean fractional stake change equals zero.",
    ),
}
FINANCIAL_FEATURES = {
    f"{funding}_{name}": spec | {"funding": funding}
    for funding in FUNDINGS for name, spec in _FINANCIAL_FIELDS.items()
}


def _diagnostic(definition, *, kind="int64", unit="count"):
    return {"type": kind, "unit": unit, "definition": definition, "nullable": False}


_SOURCE_DIAGNOSTICS = {
    "deposit_candidate_count": _diagnostic("Valid observed positive DepositWithdraw records inside the session."),
    "deposit_without_eligible_loss_prefix_count": _diagnostic("Candidate deposits without an eligible observed loss prefix."),
    "withdrawal_record_count": _diagnostic("Observed negative DepositWithdraw records inside the session."),
    "bonus_balance_credit_record_count": _diagnostic("Positive UpdateBonusBalance records classified as observed credits."),
    "bonus_credit_without_eligible_loss_prefix_count": _diagnostic("Observed bonus credits without an eligible loss prefix."),
    "bonus_balance_debit_record_count": _diagnostic("Negative UpdateBonusBalance records classified as observed debits."),
    "bonus_balance_zero_record_count": _diagnostic("UpdateBonusBalance records with an observed zero amount and matching classification."),
    "bonus_balance_missing_amount_count": _diagnostic("UpdateBonusBalance records with missing or invalid signed amount."),
    "bonus_balance_ambiguous_classification_count": _diagnostic("UpdateBonusBalance records whose finite signed amount and common class disagree or whose class is absent."),
    "bonus_awarded_unverified_record_count": _diagnostic("Raw BonusAwarded records with unverified new-award semantics."),
    "free_round_payout_record_count": _diagnostic("Observed FreeRound payout records, including series-level payouts."),
    "free_round_status_record_count": _diagnostic("Observed FreeRoundChanged status records."),
    "free_bet_award_record_count": _diagnostic("Observed FreeBetAwarded source records, kept separate from balance credits."),
    "free_bet_action_record_count": _diagnostic("Observed GameAction:fbbet and GameAction:fbwin source records."),
    "confirmed_bonus_award_available": _diagnostic("Independent confirmation of new awards is unavailable for this provider contract.", kind="bool", unit="flag"),
    "financial_fx_available": _diagnostic("Frozen FX snapshot supports the account currency for financial association magnitudes.", kind="bool", unit="flag"),
    "invalid_financial_numeric_features": _diagnostic("Feature names with calculable inputs but unrepresentable binary64 results.", kind="list_string", unit="feature names"),
}
_FOLLOWUP_DIAGNOSTICS = {
    f"{prefix}_{suffix}": spec
    for prefix, *_ in _NAMES.values()
    for suffix, spec in {
        "followup_no_later_round_count": _diagnostic("Associations with no later eligible round observed before the session edge and no preceding continuity stop."),
        "followup_continuity_break_count": _diagnostic("Associations whose subsequent round search ends at a conservative continuity break."),
        **{f"followup_{funding}_count": _diagnostic(f"Associations whose first compatible subsequent round uses {funding} funding.")
           for funding in FUNDINGS},
    }.items()
}
_FOLLOWUP_DIAGNOSTICS["deposit_after_loss_stake_change_pair_count"] = _diagnostic(
    "Associations with first subsequent compatible round in the original block and positive losing stake."
)
FINANCIAL_COVERAGE = _SOURCE_DIAGNOSTICS | {
    f"{funding}_{name}": spec | {"funding": funding}
    for funding in FUNDINGS for name, spec in _FOLLOWUP_DIAGNOSTICS.items()
}


@dataclass(frozen=True, slots=True)
class _Association:
    event: SourceEvent
    prefix: LossEvidence
    following: Round | None
    blocked: bool

    @property
    def delay(self):
        return self.event.timestamp_ns - self.prefix.last_round.timestamp_ns

    @property
    def followup_delay(self):
        if self.following is None:
            return None
        return self.following.timestamp_ns - self.event.timestamp_ns


def _classify(event, coverage):
    """Count source evidence and return the eligible financial-event kind."""
    amount = event.amount
    valid = amount is not None and amount.is_finite()
    if event.kind == "DepositWithdraw" and valid:
        if event.is_deposit:
            coverage["deposit_candidate_count"] += 1
            return "deposit"
        if amount < 0:
            coverage["withdrawal_record_count"] += 1
    elif event.kind == "UpdateBonusBalance":
        if not valid:
            coverage["bonus_balance_missing_amount_count"] += 1
        elif event.is_bonus_credit:
            coverage["bonus_balance_credit_record_count"] += 1
            return "bonus_credit"
        elif amount < 0 and event.bonus_classification == "balance_debit":
            coverage["bonus_balance_debit_record_count"] += 1
        elif amount == 0 and event.bonus_classification == "balance_update_zero":
            coverage["bonus_balance_zero_record_count"] += 1
        else:
            coverage["bonus_balance_ambiguous_classification_count"] += 1
    elif event.kind in _SOURCE_CLASSES:
        coverage[_SOURCE_CLASSES[event.kind]] += 1
    return None


def _mean_eur(values, fx, currency):
    if not values:
        return None
    low = min(value.as_tuple().exponent for value in values)
    highest = max(value.adjusted() for value in values)
    precision = highest - low + 1 + len(str(len(values)))
    exact = Context(prec=precision, Emin=MIN_EMIN, Emax=MAX_EMAX, traps=[Inexact, Overflow])
    total = Decimal(0)
    for value in values:
        total = exact.add(total, value)
    conversion = fx.convert(total, currency)
    if conversion.status in {"invalid_amount", "unrepresentable_amount"}:
        raise OverflowError("F1 financial association subtotal cannot be represented in EUR")
    euros = conversion.eur_amount
    if euros is None:
        return None
    # Form the exact converted subtotal first. A repeating native mean can
    # otherwise shift a mathematically exact EUR half-cent before export.
    mean_context = Context(prec=max(80, len(euros.as_tuple().digits) + 2), Emin=MIN_EMIN, Emax=MAX_EMAX)
    return mean_context.divide(euros, len(values))


def _mean_numeric(values, unit, feature, invalid):
    if not values:
        return None
    exact = Fraction(sum(values), len(values) * unit)
    try:
        result = float(exact)
    except OverflowError:
        invalid.append(feature)
        return None
    if not isfinite(result) or (result == 0 and exact):
        invalid.append(feature)
        return None
    return result


def _summarize_group(associations, funding, kind, gaming_gap_ns, fx, currency, invalid):
    prefix, count, beyond_gap, mean_delay, amount_name = _NAMES[kind]
    followed = [association for association in associations if association.following is not None]
    same_block = [association for association in followed
                  if association.following.block_id == association.prefix.last_round.block_id]
    timing_name = f"{prefix}_mean_{amount_name}_to_round_seconds"
    length_name = f"{prefix}_mean_loss_run_length"
    features = {
        count: len(associations),
        beyond_gap: sum(association.delay > gaming_gap_ns for association in associations),
        mean_delay: _mean_numeric([association.delay for association in associations], SECOND_NS,
                                  f"{funding}_{mean_delay}", invalid),
        f"{prefix}_compatible_followup_count": len(followed),
        f"{prefix}_same_block_followup_count": len(same_block),
        length_name: _mean_numeric([association.prefix.length for association in associations], 1,
                                   f"{funding}_{length_name}", invalid),
        f"{prefix}_mean_observed_loss_eur": _mean_eur([association.prefix.loss for association in associations], fx, currency),
        f"{prefix}_mean_{amount_name}_eur": _mean_eur([association.event.amount for association in associations], fx, currency),
        timing_name: _mean_numeric([association.followup_delay for association in followed], SECOND_NS,
                                   f"{funding}_{timing_name}", invalid),
    }
    diagnostics = {
        f"{prefix}_followup_no_later_round_count": sum(association.following is None and not association.blocked
                                                       for association in associations),
        f"{prefix}_followup_continuity_break_count": sum(association.blocked for association in associations),
        **{f"{prefix}_followup_{destination}_count": sum(association.following.funding == destination
                                                         for association in followed)
           for destination in FUNDINGS},
    }
    if kind == "deposit":
        pairs = [association for association in same_block if association.prefix.last_round.stake > 0]
        changes = [Fraction(association.following.stake) / Fraction(association.prefix.last_round.stake) - 1
                   for association in pairs]
        name = "mean_first_stake_change_after_deposit"
        features[name] = _mean_numeric(changes, 1, f"{funding}_{name}", invalid)
        diagnostics["deposit_after_loss_stake_change_pair_count"] = len(pairs)
    return ({f"{funding}_{name}": value for name, value in features.items()},
            {f"{funding}_{name}": value for name, value in diagnostics.items()})


def summarize_financial(session, financial_evidence, *, fx, currency, observe_relation=None):
    """Summarize admitted in-session events using the play scanner's frozen prefixes."""
    coverage = dict.fromkeys(_SOURCE_DIAGNOSTICS, 0)
    invalid = []
    coverage.update(confirmed_bonus_award_available=False,
                    financial_fx_available=fx.convert(Decimal(0), currency).status == "converted",
                    invalid_financial_numeric_features=invalid)
    pending = set(financial_evidence)
    rounds = session.rounds if pending else ()
    round_positions = [round_.position for round_ in rounds]
    grouped = defaultdict(list)
    last_deposit_position = -1
    for event in session.events:
        kind = _classify(event, coverage)
        if kind is None:
            continue
        prefix = financial_evidence.get(event.position)
        if prefix is None:
            exclusion = "deposit" if kind == "deposit" else "bonus_credit"
            coverage[f"{exclusion}_without_eligible_loss_prefix_count"] += 1
        else:
            round_index = bisect_right(round_positions, event.position)
            last_round = prefix.last_round
            if (event.position not in pending or not round_index or rounds[round_index - 1] != last_round
                    or not last_deposit_position < last_round.position < event.position
                    or last_round.segment != event.segment or last_round.timestamp_ns > event.timestamp_ns
                    or last_round.payout >= last_round.stake or prefix.length < 1 or prefix.loss <= 0):
                raise ValueError("F1 financial evidence does not match an active within-session loss prefix")
            pending.remove(event.position)
            following = rounds[round_index] if round_index < len(rounds) else None
            final_segment = following.segment if following is not None else session.end_segment
            blocked = final_segment != event.segment
            association = _Association(event, prefix, None if blocked else following, blocked)
            grouped[last_round.funding, kind].append(association)
            if observe_relation is not None:
                observe_relation(session.session_id, last_round.funding, kind, association.delay,
                                 association.followup_delay)
        if kind == "deposit":
            last_deposit_position = event.position
    if pending:
        raise ValueError("F1 financial evidence refers to an event outside the eligible in-session financial scope")

    features = {}
    for funding in FUNDINGS:
        for kind in _NAMES:
            values, diagnostics = _summarize_group(grouped[funding, kind], funding, kind, session.gaming_gap_ns,
                                                   fx, currency, invalid)
            features.update(values)
            coverage.update(diagnostics)
    return features, coverage
