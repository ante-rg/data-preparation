"""Unrounded F0 aggregates from an admitted history and its common session index."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import (
    Context, Decimal, DecimalException, Inexact, MAX_EMAX, MIN_EMIN, ROUND_HALF_EVEN, Underflow, localcontext,
)
from itertools import pairwise
from math import isfinite
from statistics import stdev

from ..eda.coverage import PlayerView
from ..eda.sessions import _elapsed_nanoseconds
from .fixed_fx import FixedFXSnapshot


FUNDINGS = ("REAL", "BONUS", "MIXED")
ZERO = Decimal(0)
SECOND_NS = 1_000_000_000
STATISTIC_PRECISION = 80
_MONEY = "decimal128_38_2"
_INT = "int64"
_FLOAT = "float64"
_MISSING_FX = "Null when the source currency or frozen EUR conversion is unavailable."
_MISSING_STAKE = "Null when no eligible stake or frozen EUR conversion is available."
_NO_TOTAL = "Zero under available FX when the category is absent or its total is zero."
_NO_COUNT = "Zero when no qualifying records occur."
_BAD_FLOAT = "A nonrepresentable Float64 result is null and flagged in coverage."


def _field(kind, unit, definition, *, nullable=False, rounding=None):
    spec = {"type": kind, "unit": unit, "definition": definition, "nullable": nullable}
    if rounding is not None:
        spec["rounding"] = rounding
    return spec


def _feature(kind, unit, definition, zero, *, null=None, rounding=None, relative=True):
    return _field(kind, unit, definition, nullable=null is not None, rounding=rounding) | {
        "null_rule": null or "Always evaluable for an admitted session.",
        "zero_rule": zero,
        "relative_change": relative,
    }


def _count(definition):
    return _feature(_INT, "count", definition, _NO_COUNT)


def _money(definition, *, null=_MISSING_FX, zero=_NO_TOTAL, rounding="ordinary", relative=True):
    if rounding != "total_stake":
        zero += " The declared cent rounding can also map nonzero values to zero."
    return _feature(_MONEY, "EUR", definition, zero, null=null, rounding=rounding, relative=relative)


def _stake(definition, zero, *, null=_MISSING_STAKE):
    return _money(definition, null=null, zero=zero)


def _ratio(definition, null, zero):
    return _feature(_FLOAT, "fraction", definition, zero, null=f"{null} {_BAD_FLOAT}", relative=False)


_ACCOUNT_FEATURES = {
    "deposit_count": _count("Observed valid positive DepositWithdraw records within the activity session."),
    "deposit_amount_eur": _money("Sum of observed positive DepositWithdraw amounts in the session.",
                                 rounding="total_deposits"),
    "withdrawal_count": _count("Observed valid negative DepositWithdraw records within the activity session."),
    "withdrawal_amount_eur": _money("Magnitude of observed negative DepositWithdraw amounts in the session. Settled withdrawals require independent evidence.",
                                    rounding="total_withdrawals"),
    "mean_deposit_gap_seconds": _feature(
        _FLOAT, "seconds", "Mean elapsed time between consecutive positive deposits in the same common continuity segment.",
        "Zero when every eligible pair is timestamp-tied.", null="Null without an eligible deposit pair.",
    ),
    "bonus_credit_eur": _money(
        "Sum of positive UpdateBonusBalance amounts assigned to in-session context.",
        null=f"Null with any missing unclassified in-session UpdateBonusBalance amount. {_MISSING_FX}",
    ),
    "bonus_debit_eur": _money(
        "Magnitude of negative UpdateBonusBalance amounts assigned to in-session context.",
        null=f"Null with any missing unclassified in-session UpdateBonusBalance amount. {_MISSING_FX}",
    ),
    "free_round_payout_eur": _money(
        "Sum of gross win amounts on FreeRound payouts assigned to in-session context.",
        null=f"Null with any missing or invalid in-session FreeRound payout amount. {_MISSING_FX}",
    ),
    "session_duration_seconds": _feature(
        _FLOAT, "seconds", "First-to-last qualifying activity duration from the common session.",
        "Zero when the first and last activity share a timestamp, including single-event sessions.",
    ),
}

_FUNDING_FEATURES = {
    "rounds": _count("Eligible complete rounds in the funding category."),
    "total_wagered_eur": _money("Sum of eligible round stakes in the funding category.", rounding="total_stake"),
    "total_winnings_eur": _money("Sum of gross payouts on eligible rounds in the funding category.",
                                 rounding="total_gross_payout"),
    "net_gambling_result_eur": _money("Gross payout sum minus stake sum, using the unrounded native totals.",
                                     zero="Zero under available FX when aggregate stake equals gross payout, including an empty category.",
                                     rounding="net_result", relative=False),
    "mean_stake_eur": _stake("Arithmetic mean of eligible stakes in the funding category.",
                             "An evaluable unrounded mean is zero when all stakes are zero."),
    "min_stake_eur": _stake("Minimum eligible stake in the funding category.",
                            "An evaluable unrounded minimum is zero when any stake is zero."),
    "max_stake_eur": _stake("Maximum eligible stake in the funding category.",
                            "An evaluable unrounded maximum is zero when all stakes are zero."),
    "median_stake_eur": _stake("Median eligible stake, averaging the middle pair for an even count.",
                               "An evaluable unrounded median is zero when the middle value or both middle values are zero."),
    "std_stake_sample_eur": _stake(
        "Sample standard deviation of eligible stakes (ddof=1).",
        "An evaluable unrounded standard deviation is zero when all stakes are equal.",
        null="Null with fewer than two eligible stakes or unavailable frozen EUR conversion.",
    ),
    "observed_games": _count("Distinct game IDs among eligible rounds in the funding category."),
    "losing_rounds": _count("Eligible rounds with exact gross payout below exact stake."),
    "winning_rounds": _count("Eligible rounds with exact gross payout above exact stake."),
    "break_even_rounds": _count("Eligible rounds with exact gross payout equal to exact stake."),
    "rounds_per_minute": _feature(
        _FLOAT, "rounds per minute", "Funding round count divided by the total observed activity-session duration in minutes.",
        "Zero for an empty funding category in a positive-duration session.", null="Null when session duration is zero.",
    ),
    "mean_round_gap_seconds": _feature(
        _FLOAT, "seconds", "Pair-weighted mean elapsed time between consecutive rounds within each common gaming block.",
        "Zero when every eligible pair is timestamp-tied.", null="Null without an eligible within-block round pair.",
    ),
    "stake_cv": _ratio("Sample stake standard deviation divided by the positive arithmetic mean stake.",
                      "Null with fewer than two stakes or without a positive mean.",
                      "Zero when the eligible stakes are constant and the mean stake is positive."),
    "loss_round_ratio": _ratio("Losing rounds divided by eligible rounds in the funding category.",
                               "Null without an eligible round.", "Zero when eligible rounds include no loss."),
    "payout_to_stake_ratio": _ratio("Gross payout sum divided by the positive stake sum in the funding category.",
                                    "Null when aggregate stake is zero.", "Zero when the stake sum is positive and no payout occurs."),
    "unique_games_ratio": _ratio("Distinct observed game IDs divided by eligible rounds in the funding category.",
                                 "Null without an eligible round.", "A complete eligible round includes a game ID, so an evaluable ratio is positive."),
}

STATE_FEATURES = {
    **{name: spec | {"funding": None} for name, spec in _ACCOUNT_FEATURES.items()},
    **{f"{funding}_{name}": spec | {"funding": funding}
       for funding in FUNDINGS for name, spec in _FUNDING_FEATURES.items()},
}


def _coverage_count(definition):
    return _field(_INT, "count", definition)


def _coverage_money(definition):
    return _field(_MONEY, "EUR", definition, nullable=True, rounding="ordinary")


STATE_COVERAGE_FIELDS = {
    "financial_only": _field("bool", "flag", "The accepted activity session has no eligible rounds."),
    "fx_available": _field("bool", "flag", "The frozen snapshot can convert the normalized account currency."),
    "invalid_numeric_features": _field("list_string", "feature names", "Computed values unavailable in finite Float64."),
    "deposit_gap_pair_count": _coverage_count("Consecutive positive deposit pairs in the same continuity segment."),
    "zero_transaction_count": _coverage_count("Observed zero DepositWithdraw events assigned to in-session context."),
    "missing_bonus_amount_count": _coverage_count("In-session UpdateBonusBalance records with unavailable amounts."),
    "bonus_credit_observed_eur": _coverage_money("Subtotal of observed positive in-session bonus balance amounts."),
    "bonus_debit_observed_eur": _coverage_money("Subtotal of observed negative in-session bonus balance magnitudes."),
    "free_round_payout_record_count": _coverage_count("FreeRound payout records assigned to in-session context."),
    "missing_free_round_payout_count": _coverage_count("FreeRound records without a valid observed payout."),
    "withdrawal_reserved_count": _coverage_count("WithdrawalReserved records assigned to in-session context."),
    "withdrawal_reserved_amount_eur": _coverage_money("Magnitude of in-session reservation amounts, null with unavailable inputs."),
    "withdrawal_cancelled_count": _coverage_count("WithdrawalCancelled records assigned to in-session context."),
    "withdrawal_cancelled_amount_eur": _coverage_money("Sum of in-session cancellation amounts, null with unavailable inputs."),
    **{f"{funding}_{name}": _coverage_count(definition) for funding in FUNDINGS for name, definition in {
        "round_gap_pair_count": "Consecutive eligible round pairs within a common gaming block for this funding category.",
        "positive_stake_round_count": "Eligible rounds with an exact positive stake in this funding category.",
    }.items()},
}


@dataclass(frozen=True, slots=True)
class _Event:
    kind: str
    timestamp: datetime
    order: int
    segment: int
    amount: Decimal | None
    payout: Decimal | None


def _exact_sum(values):
    terms = [value for value in values if value]
    if not terms:
        return ZERO
    if len(terms) == 1:
        return terms[0]
    low = min(value.as_tuple().exponent for value in terms)
    high = max(value.adjusted() for value in terms)
    precision = high - low + 1 + len(str(len(terms)))
    try:
        context = Context(prec=precision, Emin=MIN_EMIN, Emax=MAX_EMAX)
        context.traps[Inexact] = True
        with localcontext(context):
            return sum(terms[1:], terms[0])
    except (ValueError, DecimalException) as exc:
        raise OverflowError("An exact native F0 monetary sum exceeds Decimal representation") from exc


def _statistics_context(*values):
    # Preserve the significant digits of finite native operands and specify
    # rounding independently of callers' Decimal context. Python's stdev
    # computes variance with exact rational intermediates before the square root.
    precision = max(STATISTIC_PRECISION, *(len(value.as_tuple().digits) + 2 for value in values))
    return Context(prec=precision, rounding=ROUND_HALF_EVEN, Emin=MIN_EMIN, Emax=MAX_EMAX)


def _median(stakes):
    ordered = sorted(stakes)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    middle_sum = _exact_sum((ordered[middle - 1], ordered[middle]))
    return _statistics_context(middle_sum).divide(middle_sum, Decimal(2))


def _amount_eur(amount, currency, fx):
    converted = fx.convert(amount, currency)
    if converted.status in {"unrepresentable_amount", "invalid_amount"}:
        raise OverflowError("An F0 EUR aggregate exceeds Decimal representation")
    return converted.eur_amount


def _as_finite_float(value, invalid_numeric, feature):
    result = float(value)
    if not isfinite(result) or (result == 0 and value != 0):
        invalid_numeric.append(feature)
        return None
    return result


def _division_float(numerator, denominator, invalid_numeric, feature):
    if not denominator:
        return None
    try:
        context = _statistics_context(numerator, denominator)
        context.traps[Underflow] = True
        result = context.divide(numerator, denominator)
    except DecimalException:
        invalid_numeric.append(feature)
        return None
    return _as_finite_float(result, invalid_numeric, feature)


def _valid_money(value):
    return isinstance(value, Decimal) and value.is_finite()


def _available_magnitudes(values, *, negative=False):
    if negative:
        return [amount.copy_abs() for amount in values if _valid_money(amount) and amount <= 0]
    return [amount for amount in values if _valid_money(amount) and amount >= 0]


def _complete_total(values, euros, *, negative=False):
    observed = _available_magnitudes(values, negative=negative)
    return euros(_exact_sum(observed)) if len(observed) == len(values) else None


def _financial_values(events, start, stop, context, euros):
    deposits, withdrawals = [], []
    for position in range(start, stop + 1):
        item = events[position]
        if item.kind == "DepositWithdraw" and _valid_money(item.amount):
            if item.amount > 0:
                deposits.append(item)
            elif item.amount < 0:
                withdrawals.append(item.amount.copy_abs())

    pairs = 0
    elapsed = 0
    for left, right in pairwise(deposits):
        if left.segment == right.segment:
            pairs += 1
            elapsed += _elapsed_nanoseconds(left.timestamp, right.timestamp)

    zero_transactions = 0
    bonuses, free_rounds, reserved, cancelled = [], [], [], []
    for position in context:
        item = events[position]
        if item.kind == "UpdateBonusBalance":
            bonuses.append(item.amount)
        elif item.kind == "FreeRound":
            free_rounds.append(item.payout)
        elif item.kind == "WithdrawalReserved":
            reserved.append(item.amount)
        elif item.kind == "WithdrawalCancelled":
            cancelled.append(item.amount)
        elif item.kind == "DepositWithdraw" and _valid_money(item.amount) and item.amount == 0:
            zero_transactions += 1

    missing_bonus = sum(not _valid_money(value) for value in bonuses)
    credits = euros(_exact_sum(value for value in bonuses if _valid_money(value) and value > 0))
    debits = euros(_exact_sum(value.copy_abs() for value in bonuses if _valid_money(value) and value < 0))
    values = {
        "deposit_count": len(deposits),
        "deposit_amount_eur": euros(_exact_sum(item.amount for item in deposits)),
        "withdrawal_count": len(withdrawals),
        "withdrawal_amount_eur": euros(_exact_sum(withdrawals)),
        "mean_deposit_gap_seconds": elapsed / (pairs * SECOND_NS) if pairs else None,
        "bonus_credit_eur": None if missing_bonus else credits,
        "bonus_debit_eur": None if missing_bonus else debits,
        "free_round_payout_eur": _complete_total(free_rounds, euros),
    }
    coverage = {
        "deposit_gap_pair_count": pairs,
        "zero_transaction_count": zero_transactions,
        "missing_bonus_amount_count": missing_bonus,
        "bonus_credit_observed_eur": credits,
        "bonus_debit_observed_eur": debits,
        "free_round_payout_record_count": len(free_rounds),
        "missing_free_round_payout_count": len(free_rounds) - len(_available_magnitudes(free_rounds)),
        "withdrawal_reserved_count": len(reserved),
        "withdrawal_reserved_amount_eur": _complete_total(reserved, euros, negative=True),
        "withdrawal_cancelled_count": len(cancelled),
        "withdrawal_cancelled_amount_eur": _complete_total(cancelled, euros),
    }
    return values, coverage


def _funding_values(funding, rounds, pair_count, elapsed_ns, duration_ns, euros, invalid_numeric):
    stakes, payouts, games = [], [], set()
    losses = wins = 0
    for actual_funding, game, stake, payout in rounds:
        if actual_funding != funding:
            raise ValueError("Common F0 block funding differs from the admitted round funding")
        stakes.append(stake)
        payouts.append(payout)
        games.add(game)
        losses += payout < stake
        wins += payout > stake

    count = len(stakes)
    wagered, won = _exact_sum(stakes), _exact_sum(payouts)
    result = _exact_sum((won, wagered.copy_negate()))
    with localcontext(_statistics_context(wagered)) as context:
        mean = context.divide(wagered, Decimal(count)) if count else None
        deviation = stdev(stakes) if count > 1 else None

    values = {
        "rounds": count,
        "total_wagered_eur": euros(wagered),
        "total_winnings_eur": euros(won),
        "net_gambling_result_eur": euros(result),
        "mean_stake_eur": euros(mean),
        "min_stake_eur": euros(min(stakes)) if count else None,
        "max_stake_eur": euros(max(stakes)) if count else None,
        "median_stake_eur": euros(_median(stakes)) if count else None,
        "std_stake_sample_eur": euros(deviation),
        "observed_games": len(games),
        "losing_rounds": losses,
        "winning_rounds": wins,
        "break_even_rounds": count - losses - wins,
        "rounds_per_minute": count * 60 * SECOND_NS / duration_ns if duration_ns else None,
        "mean_round_gap_seconds": elapsed_ns / (pair_count * SECOND_NS) if pair_count else None,
        "stake_cv": _division_float(deviation, mean, invalid_numeric, f"{funding}_stake_cv") if deviation is not None else None,
        "loss_round_ratio": losses / count if count else None,
        "payout_to_stake_ratio": _division_float(won, wagered, invalid_numeric, f"{funding}_payout_to_stake_ratio"),
        "unique_games_ratio": len(games) / count if count else None,
    }
    coverage = {
        "round_gap_pair_count": pair_count,
        "positive_stake_round_count": sum(stake > 0 for stake in stakes),
    }
    return ({f"{funding}_{name}": value for name, value in values.items()},
            {f"{funding}_{name}": value for name, value in coverage.items()})


def _check_sessions(sessions, events):
    session_index = {}
    previous_end = -1
    for ordinal, row in enumerate(sessions, start=1):
        key = row["player_id"], row["session_id"]
        start, stop = row["first_event_position"], row["last_event_position"]
        if (key in session_index or row["session_ordinal"] != ordinal
                or not previous_end < start <= stop < len(events)):
            raise ValueError("Common F0 sessions must be unique and in source order")
        left, right = events[start], events[stop]
        if (left.order != row["first_source_order"] or right.order != row["last_source_order"]
                or _elapsed_nanoseconds(left.timestamp, row["start_utc"]) != 0
                or _elapsed_nanoseconds(right.timestamp, row["last_activity_utc"]) != 0
                or _elapsed_nanoseconds(left.timestamp, right.timestamp) != row["duration_ns"]):
            raise ValueError("Common F0 session endpoints differ from the admitted history")
        previous_end = stop
        session_index[key] = row
    return session_index


def _resolve_blocks(gaming_blocks, session_index, round_positions, events):
    blocks_by_session = defaultdict(list)
    cursor = 0
    for block in gaming_blocks:
        key = block["player_id"], block["session_id"]
        session = session_index.get(key)
        first, last, count = block["first_round_position"], block["last_round_position"], block["round_count"]
        stop = cursor + count
        funding = block["funding_source"]
        if (session is None or funding not in FUNDINGS or count < 1 or stop > len(round_positions)
                or not session["first_event_position"] <= first <= last <= session["last_event_position"]
                or round_positions[cursor] != first or round_positions[stop - 1] != last
                or events[first].order != block["first_round_source_order"]
                or events[last].order != block["last_round_source_order"]):
            raise ValueError("Common F0 gaming blocks do not partition admitted rounds")
        elapsed = _elapsed_nanoseconds(events[first].timestamp, events[last].timestamp)
        blocks_by_session[key].append((funding, cursor, stop, elapsed))
        cursor = stop

    if cursor != len(round_positions):
        raise ValueError("Common F0 gaming blocks omit admitted rounds")
    return blocks_by_session


def _resolve_context(context, session_index, events):
    context_by_session = defaultdict(list)
    seen_positions = set()
    for row in context:
        if row["assignment"] != "in_session":
            continue
        key = row["player_id"], row["session_id"]
        session = session_index.get(key)
        position = row["source_position"]
        if (session is None or position in seen_positions
                or not session["first_event_position"] < position < session["last_event_position"]):
            raise ValueError("Common F0 context is outside its owning session or duplicated")
        event = events[position]
        if event.order != row["source_order"] or event.kind != row["event_type"]:
            raise ValueError("Common F0 context differs from its admitted source row")
        seen_positions.add(position)
        context_by_session[key].append(position)
    return context_by_session


def extract_account(view: PlayerView, sessions, gaming_blocks, context, fx: FixedFXSnapshot):
    """Resolve the published common positions once and return unrounded F0 rows."""
    if view.observation_start is not None or view.observation_end is not None:
        raise ValueError("F0 session aggregates require the full admitted history")
    if len({row["player_id"] for row in sessions}) > 1 or not view.events.player_id.eq(view.player_id).all():
        raise ValueError("F0 session aggregates require exactly one admitted account per call")
    event_columns = ["event_type", "timestamp", "event_order", "_segment", "amount", "win_amount"]
    events = [_Event(*values) for values in view.events[event_columns].itertuples(index=False, name=None)]
    round_columns = ["funding_source", "game_id", "bet_amount", "win_amount"]
    rounds = list(view.rounds[round_columns].itertuples(index=False, name=None))
    round_positions = view.events.index.get_indexer(view.rounds.index).tolist()
    session_index = _check_sessions(sessions, events)
    blocks_by_session = _resolve_blocks(gaming_blocks, session_index, round_positions, events)
    context_by_session = _resolve_context(context, session_index, events)
    fx_available = fx.convert(ZERO, view.currency).status == "converted"

    def euros(amount):
        return _amount_eur(amount, view.currency, fx) if fx_available and amount is not None else None

    state_rows, coverage_rows = [], []
    for key, session in session_index.items():
        player_id, session_id = key
        first, last = session["first_event_position"], session["last_event_position"]
        duration = session["duration_ns"]
        blocks = blocks_by_session[key]
        values, coverage = _financial_values(events, first, last, context_by_session[key], euros)
        if (values["deposit_count"] != session["deposit_count"] or values["withdrawal_count"] != session["withdrawal_count"]
                or len(blocks) != session["gaming_block_count"]):
            raise ValueError("F0 financial or block counts differ from the common session")
        values["session_duration_seconds"] = duration / SECOND_NS
        invalid_numeric = []
        coverage.update(financial_only=session["financial_only"], fx_available=fx_available,
                        invalid_numeric_features=invalid_numeric)
        funding_rounds, pairs, elapsed = defaultdict(list), defaultdict(int), defaultdict(int)
        for funding, start, stop, block_elapsed in blocks:
            funding_rounds[funding].extend(rounds[start:stop])
            pairs[funding] += stop - start - 1
            # Within each accepted block the consecutive elapsed gaps telescope.
            elapsed[funding] += block_elapsed

        round_count = sum(map(len, funding_rounds.values()))
        if (round_count != session["eligible_round_count"]
                or session["financial_only"] != (round_count == 0)
                or round_count + values["deposit_count"] + values["withdrawal_count"] != session["qualifying_event_count"]):
            raise ValueError("F0 activity counts differ from the common session")
        for funding in FUNDINGS:
            if len(funding_rounds[funding]) != session[f"{funding.lower()}_round_count"]:
                raise ValueError("F0 round counts differ from the corresponding common funding count")
            aggregates, diagnostics = _funding_values(funding, funding_rounds[funding], pairs[funding],
                                                       elapsed[funding], duration, euros, invalid_numeric)
            values.update(aggregates)
            coverage.update(diagnostics)
        identifiers = {"player_id": player_id, "session_id": session_id}
        state_rows.append(identifiers | values)
        coverage_rows.append(identifiers | coverage)
    return state_rows, coverage_rows
