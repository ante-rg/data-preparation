"""Loss runs and bounded responses within the admitted common gaming blocks."""

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import (
    Context, Decimal, DecimalException, Inexact, MAX_EMAX, MIN_EMIN, ROUND_HALF_EVEN, Underflow,
    localcontext,
)
from heapq import merge
from math import fsum, isfinite
from operator import attrgetter

from .f1_inputs import FUNDINGS, SECOND_NS, LossEvidence, PlayResult, Round, TerminalLoss


_ZERO = Decimal(0)
_KINDS = ("loss", "win")
_RATIO_CONTEXT = Context(prec=80, rounding=ROUND_HALF_EVEN, Emin=MIN_EMIN, Emax=MAX_EMAX)
_RATIO_CONTEXT.traps[Underflow] = True
_POSITION = attrgetter("position")
_BLOCK = "Within one admitted activity session and the same accepted gaming block."
_TRIGGERS = {
    "loss": "Eligible rounds whose exact gross payout is less than their stake.",
    "win": "Eligible positive-stake rounds meeting the configured gross payout multiple.",
}
_INVALID = "Null if the required mean or ratio is not representable as finite Float64."


def _count(definition, *, unit="count", comparable=True, observation_rules=_BLOCK):
    return {"type": "int64", "nullable": False, "unit": unit, "definition": definition,
            "formula": definition, "denominator": "None (count or observed maximum).",
            "observation_rules": observation_rules, "null_rule": "Always counted in the admitted scope.",
            "zero_rule": "No qualifying result observed in this measured scope.", "comparable": comparable}


def _descriptor(unit, definition, denominator, null_rule, zero_rule):
    return {"type": "float64", "nullable": True, "unit": unit, "definition": definition,
            "formula": definition, "denominator": denominator, "observation_rules": _BLOCK,
            "null_rule": f"{null_rule} {_INVALID}", "zero_rule": zero_rule, "comparable": True}


def _response_fields(kind):
    return {
        f"{kind}_triggers": _count(_TRIGGERS[kind], comparable=kind != "loss"),
        f"{kind}_complete": _count("Triggers with the configured number of following eligible rounds."),
        f"{kind}_truncated": _count("Triggers with fewer than the configured number of following rounds, including zero."),
        f"{kind}_zero_followup": _count("Triggers with zero following eligible rounds."),
        f"{kind}_truncated_observed": _count("Triggers with a positive but incomplete following round window."),
        f"{kind}_prepost_pairs": _count("Complete responses with an equal preceding round window and positive pre-stake total."),
        f"{kind}_intensity_pairs": _count("Complete responses with an equal preceding round window and positive elapsed time on both sides."),
        f"{kind}_deposit_in_complete_response": _count(
            "Complete responses containing a first observed positive deposit after the trigger and before the last following round in source order."),
        f"{kind}_mean_stake_change_complete": _descriptor(
            "fraction", "Mean of (following mean stake − trigger stake) / trigger stake over complete responses.",
            "Complete responses. Each uses positive trigger stake.", "Null without an evaluable complete response.",
            "The mean signed change over complete responses is zero."),
        f"{kind}_mean_stake_change_truncated": _descriptor(
            "fraction", "Mean of (observed following mean stake − trigger stake) / trigger stake over truncated responses with follow-up.",
            "Truncated responses with positive observed follow-up. Each uses positive trigger stake.",
            "Null without a truncated response with follow-up.", "The mean signed change over measured truncated responses is zero."),
        f"{kind}_mean_prepost_stake_change": _descriptor(
            "fraction", "Mean of (post-stake total − pre-stake total) / pre-stake total over equal-size pairs.",
            "Complete equal-size pre/post pairs with a positive pre-stake total.", "Null without an evaluable pair.",
            "The mean signed stake change over measured pairs is zero."),
        f"{kind}_mean_prepost_intensity_change": _descriptor(
            "fraction", "Mean of (pre-elapsed − post-elapsed) / post-elapsed from the outer rounds to or from the trigger.",
            "Complete equal-size pre/post pairs with both elapsed durations positive.", "Null without an evaluable pair.",
            "The mean signed intensity change over measured pairs is zero."),
        f"{kind}_mean_seconds_to_deposit_complete": _descriptor(
            "seconds", "Mean elapsed seconds to the first positive deposit in each eligible complete response.",
            "Complete responses containing a positive deposit before their last following round in source order.",
            "Null without a positive deposit in an eligible complete response.", "Measured deposits share the trigger timestamp."),
    }


_PREDICTORS = {
    "losing_rounds": _count(_TRIGGERS["loss"], comparable=False),
    "loss_runs": _count("Observed consecutive loss runs split by witnessed gaming or financial resets.", unit="runs"),
    "loss_run_rounds": _count("Total eligible losing rounds contributing to observed loss runs.", comparable=False),
    "max_observed_loss_run": _count("Maximum observed count of consecutive losing rounds in one run.", unit="rounds"),
    "mean_observed_loss_run_length": _descriptor(
        "rounds", "Total observed losing rounds in runs divided by observed loss runs.", "Observed loss runs.",
        "Null when no run was observed.", "Observed runs always contain at least one loss."),
    "observed_run_losses_eur": {
        "type": "decimal128_38_2", "nullable": True, "unit": "EUR", "rounding": "ordinary",
        "definition": "Positive sum of exact stake less gross payout over eligible losing rounds, converted with frozen FX.",
        "formula": "Fixed FX coefficient times the sum of (stake − gross payout) over the observed losing rounds.",
        "denominator": "None (sum).", "observation_rules": _BLOCK,
        "null_rule": "Null when the account's frozen FX conversion is unavailable.",
        "zero_rule": "Zero when no loss was observed with available FX, or the positive amount rounds to zero.",
        "comparable": True,
    },
    **{name: spec for kind in _KINDS for name, spec in _response_fields(kind).items()},
    "max_gross_payout_to_stake_multiple": _descriptor(
        "multiple", "Maximum exact gross payout divided by stake over eligible positive-stake rounds.",
        "Positive stake for every candidate multiple.", "Null without a positive-stake round.",
        "Every observed positive-stake round had zero gross payout."),
}


def _diagnostic_count(definition):
    return {"type": "int64", "nullable": False, "unit": "count", "definition": definition}


_COVERAGE = {
    "eligible_rounds": _diagnostic_count("Eligible source rounds in the funding scope."),
    "gaming_blocks": _diagnostic_count("Accepted same-funding gaming blocks in the activity session."),
    "short_response_blocks": _diagnostic_count("Gaming blocks with at most the configured horizon in eligible rounds, unable to supply a full following window to any trigger."),
    "positive_stake_rounds": _diagnostic_count("Eligible complete rounds with positive unrounded stake."),
    "zero_stake_rounds": _diagnostic_count("Eligible complete rounds with exact zero stake."),
    "left_censored_loss_runs": _diagnostic_count("Observed qualifying runs lacking a witnessed preceding reset within the session or explicit source-order boundary."),
    "right_censored_loss_runs": _diagnostic_count("Observed runs reaching the end of the activity-session scope without a witnessed reset."),
    "loss_runs_reset_by_nonloss": _diagnostic_count("Observed runs ended by a non-losing eligible round."),
    "loss_runs_reset_by_deposit": _diagnostic_count("Observed runs ended by a positive DepositWithdraw."),
    "loss_runs_reset_by_gaming_block": _diagnostic_count("Observed runs ended by entry to a different gaming block in the same conservative segment."),
    "loss_runs_reset_by_continuity": _diagnostic_count("Observed runs ended by an observed conservative segment change."),
    **{f"{kind}_{suffix}": _diagnostic_count(definition) for kind in _KINDS for suffix, definition in {
        "complete_insufficient_pre": "Complete responses without the required preceding round window in the same block.",
        "paired_zero_pre_stake": "Complete equal-size pre/post windows with zero pre-stake total.",
        "paired_nonpositive_elapsed": "Complete equal-size pre/post windows with at least one nonpositive elapsed duration.",
    }.items()},
}

PLAY_FEATURES = {
    f"{funding}_{name}": spec | {"funding": funding}
    for funding in FUNDINGS for name, spec in _PREDICTORS.items()
}
PLAY_COVERAGE = {
    **{f"{funding}_{name}": spec | {"funding": funding}
       for funding in FUNDINGS for name, spec in _COVERAGE.items()},
    "play_invalid_numeric_features": {"type": "list_string", "nullable": False, "unit": "feature names",
                                      "definition": "Play descriptors unavailable because the required numeric value exceeds finite Float64 representation."},
}


@dataclass(slots=True)
class _FundingTotals:
    counts: Counter = field(default_factory=Counter)
    observations: defaultdict = field(default_factory=lambda: defaultdict(list))
    invalid: set = field(default_factory=set)
    loss_total: Decimal = _ZERO
    maximum_multiple_round: Round | None = None

    def ratio(self, name, numerator, denominator):
        try:
            quotient = _RATIO_CONTEXT.divide(Decimal(numerator), Decimal(denominator))
            number = float(quotient)
            if isfinite(number) and (number or not quotient):
                self.observations[name].append(number)
                return
        except (DecimalException, OverflowError):
            pass
        self.invalid.add(name)


@dataclass(slots=True)
class _Run:
    last_round: Round
    left_censored: bool
    length: int = 0
    loss: Decimal = _ZERO

    def snapshot(self):
        return LossEvidence(self.last_round, self.length, self.loss)


def _native_context(rounds, win_multiple):
    # Set enough significant digits for exact native sums, differences and the
    # products used for trigger / maximum ordering. Relative division is separate.
    amounts = (value for round_ in rounds for value in (round_.stake, round_.payout) if value)
    lowest_exponent = 0
    highest_adjusted = 0
    most_digits = 1
    for value in amounts:
        if not value.is_finite() or value < 0:
            raise ValueError("F1 gaming blocks require finite nonnegative admitted monetary inputs")
        decimal = value.as_tuple()
        lowest_exponent = min(lowest_exponent, decimal.exponent)
        highest_adjusted = max(highest_adjusted, value.adjusted())
        most_digits = max(most_digits, len(decimal.digits))
    precision = max(highest_adjusted - lowest_exponent + len(str(len(rounds))) + len(str(len(rounds) + 1)) + 2,
                    2 * most_digits, most_digits + len(win_multiple.as_tuple().digits))
    try:
        exact = Context(prec=precision, Emin=MIN_EMIN, Emax=MAX_EMAX, rounding=ROUND_HALF_EVEN)
    except ValueError as exc:
        raise OverflowError("F1 native Decimal calculation requires unsupported precision") from exc
    exact.traps[Inexact] = True
    return exact


def _record_run(totals, run, reason):
    summary = totals[run.last_round.funding]
    summary.counts["loss_runs"] += 1
    summary.counts["loss_run_rounds"] += run.length
    summary.counts["max_observed_loss_run"] = max(summary.counts["max_observed_loss_run"], run.length)
    summary.counts["left_censored_loss_runs"] += int(run.left_censored)
    if reason == "scope_end":
        summary.counts["right_censored_loss_runs"] += 1
    else:
        summary.counts[f"loss_runs_reset_by_{reason}"] += 1
    summary.loss_total += run.loss


def _observe_loss_runs(session, rounds, totals):
    financial = {}
    active = last = None
    terminal_reset = None
    segment = session.start_segment
    reset_witnessed = session.left_boundary == "source_order_gap"
    for source in merge(rounds, session.events, key=_POSITION):
        if source.segment != segment:
            if active is not None:
                _record_run(totals, active, "continuity")
                active = None
                terminal_reset = "origin_continuity_break"
            reset_witnessed = True
            segment = source.segment

        if isinstance(source, Round):
            terminal_reset = None
            if last is not None and source.block_id != last.block_id:
                if active is not None:
                    _record_run(totals, active, "gaming_block")
                    active = None
                reset_witnessed = True
            last = source
            if source.payout < source.stake:
                if active is None:
                    active = _Run(source, not reset_witnessed)
                active.last_round = source
                active.length += 1
                active.loss += source.stake - (source.payout or _ZERO)
                totals[source.funding].counts["losing_rounds"] += 1
            else:
                if active is not None:
                    _record_run(totals, active, "nonloss")
                    active = None
                reset_witnessed = True
        elif source.is_deposit:
            if active is not None:
                financial[source.position] = active.snapshot()
                _record_run(totals, active, "deposit")
                active = None
                terminal_reset = "origin_deposit_reset"
            reset_witnessed = True
        elif source.is_bonus_credit and active is not None:
            financial[source.position] = active.snapshot()

    if last is None:
        return financial, TerminalLoss("no_rounds")
    if last.payout >= last.stake:
        return financial, TerminalLoss("last_round_nonloss", last.funding)
    if active is None:
        if terminal_reset is None:
            raise ValueError("A terminal losing round requires a witnessed reset or active loss evidence")
        return financial, TerminalLoss(terminal_reset, last.funding)
    if active.last_round.segment != session.end_segment:
        _record_run(totals, active, "continuity")
        return financial, TerminalLoss("origin_continuity_break", last.funding)
    _record_run(totals, active, "scope_end")
    return financial, TerminalLoss("eligible", last.funding, active.snapshot())


def _measure_complete(block, index, horizon, prefix, deposits, deposit_positions, target, kind, post):
    trigger = block[index]
    last = block[index + horizon]
    next_deposit = bisect_right(deposit_positions, trigger.position)
    if next_deposit < len(deposits) and deposits[next_deposit].position < last.position:
        target.counts[f"{kind}_deposit_in_complete_response"] += 1
        target.ratio(f"{kind}_mean_seconds_to_deposit_complete",
                     deposits[next_deposit].timestamp_ns - trigger.timestamp_ns, SECOND_NS)
    if index < horizon:
        target.counts[f"{kind}_complete_insufficient_pre"] += 1
        return

    pre = prefix[index] - prefix[index - horizon]
    if pre > 0:
        target.counts[f"{kind}_prepost_pairs"] += 1
        target.ratio(f"{kind}_mean_prepost_stake_change", post - pre, pre)
    else:
        target.counts[f"{kind}_paired_zero_pre_stake"] += 1

    pre_elapsed = trigger.timestamp_ns - block[index - horizon].timestamp_ns
    post_elapsed = last.timestamp_ns - trigger.timestamp_ns
    if pre_elapsed > 0 and post_elapsed > 0:
        target.counts[f"{kind}_intensity_pairs"] += 1
        target.ratio(f"{kind}_mean_prepost_intensity_change", pre_elapsed - post_elapsed, post_elapsed)
    else:
        target.counts[f"{kind}_paired_nonpositive_elapsed"] += 1


def _observe_responses(session, totals, horizon, win_multiple):
    deposits = [event for event in session.events if event.is_deposit]
    deposit_positions = [event.position for event in deposits]
    for block in session.blocks:
        target = totals[block[0].funding]
        target.counts["gaming_blocks"] += 1
        target.counts["short_response_blocks"] += int(len(block) <= horizon)
        target.counts["eligible_rounds"] += len(block)
        prefix = [_ZERO]
        for round_ in block:
            prefix.append(prefix[-1] + (round_.stake or _ZERO))

        for index, round_ in enumerate(block):
            stake = round_.stake
            if not stake:
                target.counts["zero_stake_rounds"] += 1
                continue
            target.counts["positive_stake_rounds"] += 1
            payout = round_.payout or _ZERO
            maximum = target.maximum_multiple_round
            if maximum is None or payout * maximum.stake > (maximum.payout or _ZERO) * stake:
                target.maximum_multiple_round = round_
            if payout < stake:
                kind = "loss"
            elif payout >= win_multiple * stake:
                kind = "win"
            else:
                continue

            count = min(horizon, len(block) - index - 1)
            complete = count == horizon
            response = "complete" if complete else "truncated"
            target.counts[f"{kind}_triggers"] += 1
            target.counts[f"{kind}_{response}"] += 1
            if not count:
                target.counts[f"{kind}_zero_followup"] += 1
                continue

            post = prefix[index + count + 1] - prefix[index + 1]
            denominator = stake * count
            target.ratio(f"{kind}_mean_stake_change_{response}", post - denominator, denominator)
            if complete:
                _measure_complete(block, index, horizon, prefix, deposits, deposit_positions, target, kind, post)
            else:
                target.counts[f"{kind}_truncated_observed"] += 1


def _mean(samples):
    if not samples:
        return None
    try:
        return fsum(samples) / len(samples)
    except OverflowError:
        return fsum(value / len(samples) for value in samples)


def summarize_play(session, *, fx, currency, horizon, win_multiple):
    """Compute unrounded state values and origin/financial evidence for one session."""
    if type(horizon) is not int or horizon < 1:
        raise ValueError("F1 response horizon must be a positive integer round count")
    if not isinstance(win_multiple, Decimal) or not win_multiple.is_finite() or win_multiple <= 0:
        raise ValueError("F1 significant-win threshold must be a positive finite Decimal")

    rounds = session.rounds
    totals = {funding: _FundingTotals() for funding in FUNDINGS}
    try:
        with localcontext(_native_context(rounds, win_multiple)):
            financial, terminal = _observe_loss_runs(session, rounds, totals)
            _observe_responses(session, totals, horizon, win_multiple)
    except DecimalException as exc:
        raise OverflowError("F1 native loss or stake calculation exceeds exact Decimal representation") from exc

    features, coverage = {}, {}
    invalid = []
    for funding, summary in totals.items():
        if summary.maximum_multiple_round is not None:
            row = summary.maximum_multiple_round
            summary.ratio("max_gross_payout_to_stake_multiple", row.payout, row.stake)
        summary.ratio("mean_observed_loss_run_length", summary.counts["loss_run_rounds"],
                      summary.counts["loss_runs"]) if summary.counts["loss_runs"] else None
        conversion = fx.convert(summary.loss_total, currency)
        if conversion.status in {"unrepresentable_amount", "invalid_amount"}:
            raise OverflowError("F1 observed loss exceeds exact EUR conversion precision")

        for name, spec in _PREDICTORS.items():
            key = f"{funding}_{name}"
            if spec["type"] == "int64":
                value = summary.counts[name]
            elif name == "observed_run_losses_eur":
                value = conversion.eur_amount
            else:
                value = None if name in summary.invalid else _mean(summary.observations[name])
                if name in summary.invalid or (value is not None and not isfinite(value)):
                    invalid.append(key)
                    value = None
            features[key] = value
        coverage.update({f"{funding}_{name}": summary.counts[name] for name in _COVERAGE})
    coverage["play_invalid_numeric_features"] = invalid
    return PlayResult(features, coverage, financial, terminal)
