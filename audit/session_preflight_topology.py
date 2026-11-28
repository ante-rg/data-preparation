"""Recorded activity sessions for the architecture preflight.

The input is one admitted, source-ordered history. Funding is populated only for
eligible complete rounds, and the financial indicator only for valid nonzero
DepositWithdraw records. No outcome or inferred wallet action extends a session.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

from gambling_research.eda.coverage import ContinuityBreak


GAP_NS = 60 * 60 * 1_000_000_000
ORDER_GAP = ContinuityBreak.ORDER_GAP.value
RESIDUAL_GAME_ACTION = ContinuityBreak.RESIDUAL_GAME_ACTION.value
UNKNOWN_EVENT_TYPE = ContinuityBreak.UNKNOWN_EVENT_TYPE.value
CONFIGURED_EVENT = ContinuityBreak.CONFIGURED_EVENT.value
INELIGIBLE_ROUND = ContinuityBreak.INELIGIBLE_ROUND.value


@dataclass(slots=True)
class Session:
    first: int
    last: int
    segment: int
    rounds: int = 0
    financial: int = 0
    round_sessions: list[int] = field(default_factory=list)
    blocks: list[int] = field(default_factory=list)
    left_boundary: str = "history_edge"
    right_boundary: str = "history_edge"
    left_witness: int | None = None
    right_witness: int | None = None
    left_barrier: int | None = None
    right_barrier: int | None = None


@dataclass(slots=True)
class RoundSession:
    first: int
    last: int
    session: int
    rounds: int = 0


@dataclass(slots=True)
class RoundBlock:
    round_indices: list[int]
    session: int
    round_session: int
    funding: str


@dataclass(slots=True)
class Topology:
    sessions: list[Session]
    round_sessions: list[RoundSession]
    blocks: list[RoundBlock]
    barrier_reasons: dict[int, int]


def build_topology(
    times_ns: Sequence[int],
    event_types: Sequence[str],
    orders: Sequence[int],
    funding_by_event: Sequence[str | None],
    active_finance_by_event: Sequence[bool],
    known_event_types: Collection[str],
    configured_break_types: Collection[str],
    *,
    gap_ns: int = GAP_NS,
) -> Topology:
    """Partition source positions, using zero-based activity, round and block IDs.

    A break belongs to the segment that starts at that source row, as in the
    shared PlayerView. A round-to-round gap can still split blocks inside one
    activity session. The comparator's blocks therefore preserve their original
    topology. Within a segment, a later non-outcome record strictly after the
    inactivity threshold witnesses a recorded end. Censoring flags describe the
    extract boundaries and give no assurance about actual observation coverage.
    """
    if gap_ns <= 0:
        raise ValueError("The inactivity gap must be positive")
    known_event_types = frozenset(known_event_types)
    configured_break_types = frozenset(configured_break_types)
    topology = Topology([], [], [], {})
    prior_time = prior_order = None
    last_activity_time = last_round_time = 0
    session = round_session = block = None
    segment = 0
    segment_barrier = segment_first_witness = None
    segment_first_witness_time = 0

    rows = zip(times_ns, event_types, orders, funding_by_event, active_finance_by_event, strict=True)
    for index, (time_ns, event_type, order, funding, active_finance) in enumerate(rows):
        time_ns, order = int(time_ns), int(order)
        if prior_time is not None and (time_ns < prior_time or order <= prior_order):
            raise ValueError(f"Source chronology reversed or order repeated at row position {index}")
        is_round = event_type == "ROUND" and funding is not None
        is_finance = event_type == "DepositWithdraw" and active_finance
        reasons = ORDER_GAP if prior_order is not None and order != prior_order + 1 else 0
        if event_type.startswith("GameAction:"):
            reasons |= RESIDUAL_GAME_ACTION
        elif event_type not in known_event_types:
            reasons |= UNKNOWN_EVENT_TYPE
        if event_type in configured_break_types:
            reasons |= CONFIGURED_EVENT
        if event_type == "ROUND" and not is_round:
            reasons |= INELIGIBLE_ROUND
        prior_time, prior_order = time_ns, order

        if reasons:
            topology.barrier_reasons[index] = reasons
            if session is not None and session.segment == segment:
                session.right_barrier = index
                if session.right_witness is None:
                    session.right_boundary = "continuity"
            segment += 1
            segment_barrier = index
            segment_first_witness = None

        # An order gap is before its row. Other barrier records carry no
        # reliable activity/coverage information, and outcomes stay separate.
        can_witness = reasons in (0, ORDER_GAP) and event_type != "selfexclusevOn"
        in_session_segment = session is not None and session.segment == segment
        activity_gap = time_ns - last_activity_time
        if can_witness:
            if segment_first_witness is None:
                segment_first_witness = index
                segment_first_witness_time = time_ns
            if in_session_segment and activity_gap > gap_ns and session.right_witness is None:
                session.right_boundary = "inactivity"
                session.right_witness = index

        if not (is_round or is_finance):
            continue
        if not in_session_segment or activity_gap > gap_ns:
            if in_session_segment:
                left_witness = session.last
            elif segment_first_witness is not None and time_ns - segment_first_witness_time > gap_ns:
                left_witness = segment_first_witness
            else:
                left_witness = None
            left_boundary = "inactivity" if left_witness is not None else "history_edge"
            left_barrier = None if in_session_segment else segment_barrier
            if left_witness is None and left_barrier is not None:
                left_boundary = "continuity"
            session = Session(index, index, segment, left_boundary=left_boundary,
                              left_witness=left_witness, left_barrier=left_barrier)
            topology.sessions.append(session)
        activity_id = len(topology.sessions) - 1
        last_activity_time = time_ns
        session.last = index
        if is_finance:
            session.financial += 1
            continue

        session.rounds += 1
        new_round_session = (round_session is None or round_session.session != activity_id
                             or time_ns - last_round_time > gap_ns)
        if new_round_session:
            round_session = RoundSession(index, index, activity_id)
            topology.round_sessions.append(round_session)
            session.round_sessions.append(len(topology.round_sessions) - 1)
        if new_round_session or block.funding != funding:
            block = RoundBlock([], activity_id, len(topology.round_sessions) - 1, funding)
            topology.blocks.append(block)
            session.blocks.append(len(topology.blocks) - 1)
        round_session.rounds += 1
        round_session.last = index
        block.round_indices.append(index)
        last_round_time = time_ns

    return topology
