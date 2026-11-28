"""Encode F3 v2 itemsets and finance around the shared round-session topology."""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, localcontext

from ..eda.coverage import PlayerView
from ..eda.sessions import _elapsed_nanoseconds
from .sequences import prepare_sequences
from .sequential_patterns import _FINANCIAL_TOKENS, _ROUND_TOKENS, _session_envelopes


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_NS_PER_SECOND = 1_000_000_000
BRIDGE_LIMIT_SECONDS = 24 * 60 * 60
STABLE_STAKE_PERCENT = 5
SIGNIFICANT_WIN_MULTIPLE = 10
_FINANCE_TYPES = tuple(sorted(
    token for options in _FINANCIAL_TOKENS.values() for token in options if token is not None
))


@dataclass(frozen=True, slots=True)
class Token:
    """One retained source event and its available and unresolved modifier items."""

    base: str
    timestamp_ns: int
    source_position: int
    items: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()


def _round_items(
    stake: Decimal, payout: Decimal, preceding_stake: Decimal | None,
    gap: int | None, preceding_gap: int | None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    items, unknown = [], []
    # The thresholds are integer ratios. Give each product enough precision to
    # classify exact boundaries even when the caller uses a narrow context.
    has_positive_preceding_stake = preceding_stake is not None and preceding_stake > 0
    with localcontext() as numeric:
        digits = len(stake.as_tuple().digits)
        if has_positive_preceding_stake:
            digits = max(digits, len(preceding_stake.as_tuple().digits))
        numeric.prec = digits + 3
        if has_positive_preceding_stake:
            scaled = stake * 100
            if scaled < preceding_stake * (100 - STABLE_STAKE_PERCENT):
                items.append("STAKE_DECREASE")
            elif scaled > preceding_stake * (100 + STABLE_STAKE_PERCENT):
                items.append("STAKE_INCREASE")
            else:
                items.append("STAKE_STABLE")
        else:
            unknown.append("STAKE")

        if stake == 0:
            unknown.append("WIN")
        elif payout >= stake * SIGNIFICANT_WIN_MULTIPLE:
            items.append("WIN_SIGNIFICANT")

    if gap == 0:
        items.append("PACE_TIE")
    elif gap is None or preceding_gap is None or preceding_gap == 0:
        unknown.append("PACE")
    elif 2 * gap <= preceding_gap:
        items.append("PACE_FASTER")
    elif gap >= 2 * preceding_gap:
        items.append("PACE_SLOWER")
    else:
        items.append("PACE_STEADY")
    return tuple(items), tuple(unknown)


def _session_tokens(
    span: slice, rounds: dict, finance: dict[int, Token], timestamps: list[int],
    source_positions: list[int], diagnostics: dict[str, int],
) -> tuple[Token, ...]:
    tokens = []
    preceding_stake = preceding_funding = preceding_time = preceding_gap = None
    for position in range(span.start, span.stop):
        round_values = rounds.get(position)
        if round_values is None:
            if financial := finance.get(position):
                tokens.append(financial)
            continue
        stake, payout, funding = round_values
        at = timestamps[position]
        gap = at - preceding_time if preceding_time is not None else None
        items, unknown = _round_items(
            stake, payout, preceding_stake if funding == preceding_funding else None, gap, preceding_gap,
        )
        if payout > stake:
            outcome = "WIN"
        elif payout < stake:
            outcome = "LOSS"
        else:
            outcome = "BREAKEVEN"
        tokens.append(Token(_ROUND_TOKENS[outcome, funding], at, source_positions[position], items, unknown))
        for family in unknown:
            diagnostics[f"{family.lower()}_modifier_unavailable_rounds"] += 1
        preceding_stake, preceding_funding, preceding_time, preceding_gap = stake, funding, at, gap
    return tuple(tokens)


def _bridge_summary() -> dict[str, int]:
    return {
        "paired_session_gaps": 0,
        "paired_session_gaps_with_finance": 0,
        "paired_elapsed_ns": 0,
        "paired_financial_events": 0,
        **{f"paired_{token.lower()}_events": 0 for token in _FINANCE_TYPES},
        "paired_finance_delay_after_previous_ns": 0,
        "paired_finance_delay_before_next_ns": 0,
        "long_session_gaps": 0,
        "long_gap_financial_events": 0,
        "barrier_session_gaps": 0,
        "leading_anchored_financial_events": 0,
        "leading_unanchored_financial_events": 0,
        "leading_finance_delay_before_next_ns": 0,
        "trailing_anchored_financial_events": 0,
        "trailing_unanchored_financial_events": 0,
        "trailing_finance_delay_after_previous_ns": 0,
        "financial_only_segments_with_finance": 0,
        "financial_events_without_anchor": 0,
    }


def _record(kind: str, previous: Token | None, following: Token | None, financial: list[Token]) -> dict:
    previous_time = previous.timestamp_ns if previous is not None else None
    next_time = following.timestamp_ns if following is not None else None
    return {
        "kind": kind,
        "previous_round_position": previous.source_position if previous is not None else None,
        "next_round_position": following.source_position if following is not None else None,
        "elapsed_ns": next_time - previous_time if previous_time is not None and next_time is not None else None,
        "financial_events": tuple(
            {
                "source_position": token.source_position,
                "token": token.base,
                "delay_after_previous_ns": token.timestamp_ns - previous_time if previous_time is not None else None,
                "delay_before_next_ns": next_time - token.timestamp_ns if next_time is not None else None,
            }
            for token in financial
        ),
    }


def _paired_bridge(
    previous: Token, following: Token, financial: list[Token], limit: int,
    summary: dict[str, int], records: list[dict],
) -> None:
    elapsed = following.timestamp_ns - previous.timestamp_ns
    if elapsed > limit:
        summary["long_session_gaps"] += 1
        summary["long_gap_financial_events"] += len(financial)
        return
    summary["paired_session_gaps"] += 1
    summary["paired_session_gaps_with_finance"] += bool(financial)
    summary["paired_elapsed_ns"] += elapsed
    summary["paired_financial_events"] += len(financial)
    for token in financial:
        summary[f"paired_{token.base.lower()}_events"] += 1
        summary["paired_finance_delay_after_previous_ns"] += token.timestamp_ns - previous.timestamp_ns
        summary["paired_finance_delay_before_next_ns"] += following.timestamp_ns - token.timestamp_ns
    records.append(_record("paired", previous, following, financial))


def _one_sided_bridge(
    name: str, anchor: Token, financial: list[Token], limit: int,
    summary: dict[str, int], records: list[dict],
) -> None:
    anchored = [token for token in financial if abs(anchor.timestamp_ns - token.timestamp_ns) <= limit]
    summary[f"{name}_anchored_financial_events"] += len(anchored)
    summary[f"{name}_unanchored_financial_events"] += len(financial) - len(anchored)
    if not anchored:
        return
    if name == "leading":
        summary["leading_finance_delay_before_next_ns"] += sum(anchor.timestamp_ns - item.timestamp_ns for item in anchored)
        records.append(_record("leading_censored", None, anchor, anchored))
    else:
        summary["trailing_finance_delay_after_previous_ns"] += sum(item.timestamp_ns - anchor.timestamp_ns for item in anchored)
        records.append(_record("trailing_censored", anchor, None, anchored))


def tokenize_v2(
    view: PlayerView, gap_minutes: float = 30, *, bridge_limit_seconds: int = BRIDGE_LIMIT_SECONDS,
) -> tuple[tuple[tuple[Token, ...], ...], dict[str, int], dict]:
    """Return session itemsets, F3 coverage and independent finance bridge records."""
    if bridge_limit_seconds <= 0:
        raise ValueError("A financial bridge limit must be positive")
    bridge_limit = bridge_limit_seconds * _NS_PER_SECOND
    sequence = prepare_sequences(view, gap_minutes)
    events = sequence.events
    if not events.empty and "_source_record" not in events:
        raise ValueError("F3 v2 needs the original source record positions")
    source_positions = events["_source_record"].tolist() if not events.empty else []
    timestamps = [_elapsed_nanoseconds(_EPOCH, value) for value in events.timestamp]
    finance: dict[int, Token] = {}
    missing_finance = zero_finance = 0
    for position, (kind, amount, payout) in enumerate(zip(events.event_type, events.amount, events.win_amount)):
        options = _FINANCIAL_TOKENS.get(kind)
        if options is None:
            continue
        value = payout if kind == "FreeRound" else amount
        if value is None:
            missing_finance += 1
        elif value == 0:
            zero_finance += 1
        elif base := (options[0] if value > 0 else options[1]):
            finance[position] = Token(base, timestamps[position], source_positions[position])

    finance_positions = tuple(finance)

    def finance_in(start: int, stop: int) -> list[Token]:
        left = bisect_left(finance_positions, start)
        right = bisect_left(finance_positions, stop)
        return [finance[position] for position in finance_positions[left:right]]

    rounds = dict(zip(
        sequence.round_event_positions,
        zip(sequence.rounds.bet_amount, sequence.rounds.win_amount, sequence.rounds.funding_source, strict=True),
        strict=True,
    ))
    envelopes = _session_envelopes(sequence)
    diagnostics = {
        "eligible_rounds": len(rounds),
        "round_sessions": 0,
        "continuity_segments": 0,
        "retained_tokens": 0,
        "retained_financial_events": 0,
        "leading_financial_events": 0,
        "between_session_financial_events": 0,
        "trailing_financial_events": 0,
        "financial_only_segment_events": 0,
        "financial_events_missing_amount": missing_finance,
        "financial_events_zero_amount": zero_finance,
        "max_segment_tokens": 0,
        "stake_modifier_unavailable_rounds": 0,
        "win_modifier_unavailable_rounds": 0,
        "pace_modifier_unavailable_rounds": 0,
    }
    sessions: list[tuple[Token, ...]] = []
    summary = _bridge_summary()
    records: list[dict] = []
    segment_start = 0
    for segment, frame in sequence.event_segments():
        segment_stop = segment_start + len(frame)
        diagnostics["continuity_segments"] += 1
        spans = envelopes.get(segment)
        if spans:
            local = [
                _session_tokens(span, rounds, finance, timestamps, source_positions, diagnostics) for span in spans
            ]
            if sessions:
                summary["barrier_session_gaps"] += 1
            leading = finance_in(segment_start, spans[0].start)
            diagnostics["leading_financial_events"] += len(leading)
            _one_sided_bridge("leading", local[0][0], leading, bridge_limit, summary, records)
            for i, (left, right) in enumerate(zip(spans, spans[1:])):
                intervening = finance_in(left.stop, right.start)
                diagnostics["between_session_financial_events"] += len(intervening)
                _paired_bridge(local[i][-1], local[i + 1][0], intervening, bridge_limit, summary, records)
            trailing = finance_in(spans[-1].stop, segment_stop)
            diagnostics["trailing_financial_events"] += len(trailing)
            _one_sided_bridge("trailing", local[-1][-1], trailing, bridge_limit, summary, records)
            sessions.extend(local)
        else:
            unavailable = finance_in(segment_start, segment_stop)
            diagnostics["financial_only_segment_events"] += len(unavailable)
            summary["financial_only_segments_with_finance"] += bool(unavailable)
            summary["financial_events_without_anchor"] += len(unavailable)
        segment_start = segment_stop

    retained = sum(map(len, sessions))
    diagnostics.update(
        round_sessions=len(sessions),
        retained_tokens=retained,
        retained_financial_events=retained - len(rounds),
        max_segment_tokens=max(map(len, sessions), default=0),
    )
    return tuple(sessions), diagnostics, {**summary, "bridge_records": tuple(records)}
