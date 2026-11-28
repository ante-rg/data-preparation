"""Descriptive contiguous event patterns from the shared round-session topology."""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from itertools import groupby
from math import ceil
from operator import attrgetter

from ..eda.coverage import PlayerView
from .sequences import SequenceView, prepare_sequences


TokenSequence = tuple[str, ...]
Segments = tuple[TokenSequence, ...]

_FINANCIAL_TOKENS = {
    "DepositWithdraw": ("DEPOSIT", "WITHDRAWAL"),
    "UpdateBonusBalance": ("BONUS_CREDIT", "BONUS_DEBIT"),
    "FreeRound": ("FREE_SPIN_PAYOUT", None),
}
_ROUND_TOKENS = {
    (outcome, funding): f"ROUND_{outcome}_{funding}"
    for outcome in ("LOSS", "BREAKEVEN", "WIN")
    for funding in ("REAL", "BONUS", "MIXED")
}


@dataclass(frozen=True)
class Pattern:
    tokens: TokenSequence
    support: int


@dataclass(frozen=True)
class Vocabulary:
    eligible_accounts: int
    patterns: tuple[Pattern, ...]


def _session_envelopes(sequence: SequenceView) -> dict[int, list[slice]]:
    """Recover round-session spans, including events at a funding transition."""
    envelopes = defaultdict(list)
    for _, blocks in groupby(sequence.blocks, key=attrgetter("session_id")):
        first = next(blocks)
        stop = first.event_slice.stop
        for block in blocks:
            stop = block.event_slice.stop
        envelopes[first.continuity_id].append(slice(first.event_slice.start, stop))
    return envelopes


def _count_tokens(tokens: list[str | None], start: int, stop: int) -> int:
    return sum(token is not None for token in tokens[start:stop])


def tokenize(view: PlayerView, gap_minutes: float) -> tuple[Segments, dict[str, int]]:
    """Encode one token sequence per round session along the original event timeline."""
    sequence = prepare_sequences(view, gap_minutes)
    events = sequence.events
    tokens = [None] * len(events)
    missing_finance = 0
    zero_finance = 0
    for position, (kind, amount, payout) in enumerate(zip(events.event_type, events.amount, events.win_amount)):
        options = _FINANCIAL_TOKENS.get(kind)
        if options is None:
            continue
        value = payout if kind == "FreeRound" else amount
        if value is None:
            missing_finance += 1
        elif value == 0:
            zero_finance += 1
        else:
            tokens[position] = options[0] if value > 0 else options[1]

    rounds = sequence.rounds
    for position, stake, payout, funding in zip(
        sequence.round_event_positions, rounds.bet_amount, rounds.win_amount, rounds.funding_source, strict=True,
    ):
        if payout > stake:
            outcome = "WIN"
        elif payout < stake:
            outcome = "LOSS"
        else:
            outcome = "BREAKEVEN"
        tokens[position] = _ROUND_TOKENS[outcome, funding]

    envelopes = _session_envelopes(sequence)
    segments = []
    continuity_count = leading = between = trailing = financial_only = 0
    segment_start = 0
    for continuity_id, source_segment in sequence.event_segments():
        continuity_count += 1
        segment_stop = segment_start + len(source_segment)
        sessions = envelopes.get(continuity_id)
        if sessions:
            leading += _count_tokens(tokens, segment_start, sessions[0].start)
            for left, right in zip(sessions, sessions[1:]):
                between += _count_tokens(tokens, left.stop, right.start)
            trailing += _count_tokens(tokens, sessions[-1].stop, segment_stop)
            segments.extend(tuple(token for token in tokens[span] if token is not None) for span in sessions)
        else:
            financial_only += _count_tokens(tokens, segment_start, segment_stop)
        segment_start = segment_stop

    retained = sum(map(len, segments))
    coverage = {
        "eligible_rounds": len(rounds),
        "round_sessions": len(segments),
        "continuity_segments": continuity_count,
        "retained_tokens": retained,
        "retained_financial_events": retained - len(rounds),
        "leading_financial_events": leading,
        "between_session_financial_events": between,
        "trailing_financial_events": trailing,
        "financial_only_segment_events": financial_only,
        "financial_events_missing_amount": missing_finance,
        "financial_events_zero_amount": zero_finance,
        "max_segment_tokens": max(map(len, segments), default=0),
    }
    return tuple(segments), coverage


def _contiguous_patterns(segments: Segments, lengths: Iterable[int]) -> set[TokenSequence]:
    return {
        segment[start:start + length]
        for segment in segments
        for length in lengths
        for start in range(len(segment) - length + 1)
    }


def discover(
    accounts: Iterable[Segments], *, min_length: int = 2, max_length: int = 4,
    min_fraction: float = 0.05, min_accounts: int = 10, limit: int = 100,
) -> Vocabulary:
    """Fit on one entry per distinct discovery account for a single gap setting."""
    if not 1 <= min_length <= max_length or min_accounts < 1 or limit < 1:
        raise ValueError("Invalid pattern lengths, support count, or vocabulary limit")
    if not 0 <= min_fraction <= 1:
        raise ValueError("Pattern support fraction must lie in [0, 1]")

    counts = Counter()
    eligible = 0
    lengths = range(min_length, max_length + 1)
    for segments in accounts:
        present = _contiguous_patterns(segments, lengths)
        if present:
            eligible += 1
            counts.update(present)
    threshold = max(min_accounts, ceil(Decimal(str(min_fraction)) * eligible))
    ranked = sorted(
        ((tokens, support) for tokens, support in counts.items() if support >= threshold),
        key=lambda item: (-item[1], item[0]),
    )
    return Vocabulary(eligible, tuple(Pattern(tokens, support) for tokens, support in ranked[:limit]))


def score(segments: Segments, vocabulary: Vocabulary) -> tuple[int | None, ...]:
    """Apply frozen patterns as presence, preserving unavailable lengths as None."""
    longest = max(map(len, segments), default=0)
    lengths = {len(pattern.tokens) for pattern in vocabulary.patterns if len(pattern.tokens) <= longest}
    present = _contiguous_patterns(segments, lengths)
    return tuple(
        int(pattern.tokens in present) if len(pattern.tokens) <= longest else None
        for pattern in vocabulary.patterns
    )
