"""Versioned activity sessions for admitted, full retrospective histories."""

from bisect import bisect_right
from dataclasses import dataclass
from itertools import chain, groupby, pairwise
from math import isfinite
from typing import Literal

from ..eda.coverage import ContinuityBreak, PlayerView
from ..eda.sessions import _elapsed_nanoseconds
from .sequences import prepare_sequences


VERSION = "activity-v1"
ACTIVITY_GAP_MINUTES = 60
_ACTIVITY_GAP_NS = ACTIVITY_GAP_MINUTES * 60 * 1_000_000_000
_OUTCOME = "selfexclusevOn"
Boundary = Literal["extract_edge", "inactivity", "source_order_gap"]


@dataclass(frozen=True, slots=True)
class ActivitySession:
    session_id: int
    history_segment_id: int
    activity_positions: tuple[int, ...]
    context_positions: tuple[int, ...]
    left_boundary: Boundary
    right_boundary: Boundary

    @property
    def first_position(self) -> int:
        return self.activity_positions[0]

    @property
    def last_position(self) -> int:
        return self.activity_positions[-1]


@dataclass(frozen=True, slots=True)
class GamingBlock:
    session_id: int
    continuity_id: int
    funding_source: str
    round_positions: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ContinuitySegment:
    """A conservative source span with its break reason at the start."""

    continuity_id: int
    event_slice: slice
    initial_break: ContinuityBreak


@dataclass(frozen=True, slots=True)
class SessionLink:
    """An adjacent pair and intervening context for later relation review."""

    from_session_id: int
    to_session_id: int
    context_positions: tuple[int, ...]
    continuity_clear: bool


@dataclass(frozen=True, slots=True)
class ActivityTopology:
    sessions: tuple[ActivitySession, ...]
    gaming_blocks: tuple[GamingBlock, ...]
    continuity_segments: tuple[ContinuitySegment, ...]
    links: tuple[SessionLink, ...]
    unassigned_context_positions: tuple[int, ...]
    outcome_positions: tuple[int, ...]
    gaming_gap_minutes: float
    version: str = VERSION
    activity_gap_minutes: int = ACTIVITY_GAP_MINUTES


def prepare_activity_topology(view: PlayerView, *, gaming_gap_minutes: float = 60) -> ActivityTopology:
    """Index one validated, normalized full history with retrospective assumptions.

    All positions address `view.events.iloc`. The activity endpoints are the
    first and last eligible round or nonzero DepositWithdraw in a session.
    Context excludes outcomes and makes no claim about feature eligibility.
    Continuity spans are source diagnostics, not feature payloads.
    """
    if view.observation_start is not None or view.observation_end is not None:
        raise ValueError("Activity topology requires a full supplied history")
    if not isfinite(gaming_gap_minutes * 60) or gaming_gap_minutes <= 0:
        raise ValueError("Gaming gap must be finite and positive")

    events = view.events
    times = events.timestamp.tolist()
    orders = events.event_order.tolist()
    if any(left > right for left, right in pairwise(times)) or any(
        left >= right for left, right in pairwise(orders)
    ):
        raise ValueError("Activity topology requires chronological source order")

    kinds = events.event_type.tolist()
    reasons = events["_continuity_reasons"].tolist()
    continuity_ids = events["_segment"].tolist()
    hard_breaks = [i for i, reason in enumerate(reasons) if reason & ContinuityBreak.ORDER_GAP.value]
    outcome_positions = {i for i, kind in enumerate(kinds) if kind == _OUTCOME}
    if any(reasons[i] & ~ContinuityBreak.ORDER_GAP.value for i in outcome_positions):
        raise ValueError("Self-exclusion must not be configured as a continuity barrier")

    sequences = prepare_sequences(view, gaming_gap_minutes)
    round_positions = set(sequences.round_event_positions)
    activity_positions = round_positions | {
        i for i, (kind, value) in enumerate(zip(kinds, events.amount, strict=True))
        if kind == "DepositWithdraw" and value is not None and value != 0
    }

    groups: list[list[int]] = []
    history_ids: list[int] = []
    for position in range(len(events)):
        if position not in activity_positions:
            continue
        history_id = bisect_right(hard_breaks, position)
        if (not groups or history_ids[-1] != history_id or
                _elapsed_nanoseconds(times[groups[-1][-1]], times[position]) > _ACTIVITY_GAP_NS):
            groups.append([])
            history_ids.append(history_id)
        groups[-1].append(position)

    sessions = []
    session_by_round = {}
    for i, (positions, history_id) in enumerate(zip(groups, history_ids, strict=True)):
        session_id = i + 1
        left: Boundary = "source_order_gap" if history_id else "extract_edge"
        right: Boundary = "source_order_gap" if history_id < len(hard_breaks) else "extract_edge"
        if i and history_ids[i - 1] == history_id:
            left = "inactivity"
        if i + 1 < len(groups) and history_ids[i + 1] == history_id:
            right = "inactivity"
        context = tuple(pos for pos in range(positions[0], positions[-1] + 1)
                        if pos not in activity_positions and pos not in outcome_positions)
        sessions.append(ActivitySession(session_id, history_id, tuple(positions), context, left, right))
        session_by_round.update((pos, session_id) for pos in positions if pos in round_positions)

    blocks = []
    for block in sequences.blocks:
        positions = sequences.round_event_positions[block.round_slice]
        for session_id, part in groupby(positions, session_by_round.__getitem__):
            blocks.append(GamingBlock(session_id, block.continuity_id, block.funding_source, tuple(part)))

    starts = [i for i, segment in enumerate(continuity_ids) if i == 0 or segment != continuity_ids[i - 1]]
    starts.append(len(events))
    segments = tuple(
        ContinuitySegment(continuity_ids[start], slice(start, stop), ContinuityBreak(reasons[start]))
        for start, stop in pairwise(starts)
    )
    links = tuple(
        SessionLink(left.session_id, right.session_id,
                    tuple(i for i in range(left.last_position + 1, right.first_position)
                          if i not in outcome_positions),
                    continuity_ids[left.last_position] == continuity_ids[right.first_position])
        for left, right in pairwise(sessions)
    )
    edge_positions = (chain(range(sessions[0].first_position), range(sessions[-1].last_position + 1, len(events)))
                      if sessions else range(len(events)))
    return ActivityTopology(tuple(sessions), tuple(blocks), segments, links,
                            tuple(i for i in edge_positions if i not in outcome_positions),
                            tuple(sorted(outcome_positions)), gaming_gap_minutes)
