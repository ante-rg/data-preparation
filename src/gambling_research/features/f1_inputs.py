"""Compact, source-ordered F1 views over the authenticated common indices."""

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from itertools import pairwise

from ..eda.sessions import _elapsed_nanoseconds


FUNDINGS = ("REAL", "BONUS", "MIXED")
SECOND_NS = 1_000_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True, slots=True)
class Round:
    position: int
    timestamp_ns: int
    segment: int
    funding: str
    stake: Decimal
    payout: Decimal
    block_id: str


@dataclass(frozen=True, slots=True)
class SourceEvent:
    position: int
    timestamp_ns: int
    segment: int
    kind: str
    amount: Decimal | None
    bonus_classification: str | None = None

    @property
    def is_deposit(self):
        return self.kind == "DepositWithdraw" and self.amount is not None and self.amount > 0

    @property
    def is_bonus_credit(self):
        return (self.kind == "UpdateBonusBalance" and self.bonus_classification == "balance_credit"
                and self.amount is not None and self.amount > 0)


@dataclass(frozen=True, slots=True)
class Session:
    player_id: str
    session_id: str
    first_position: int
    last_position: int
    start_segment: int
    end_segment: int
    left_boundary: str
    right_boundary: str
    gaming_gap_ns: int
    blocks: tuple[tuple[Round, ...], ...]
    events: tuple[SourceEvent, ...]

    @property
    def rounds(self):
        return tuple(round_ for block in self.blocks for round_ in block)


@dataclass(frozen=True, slots=True)
class LossEvidence:
    last_round: Round
    length: int
    loss: Decimal


@dataclass(frozen=True, slots=True)
class TerminalLoss:
    status: str
    funding: str | None = None
    evidence: LossEvidence | None = None


@dataclass(frozen=True, slots=True)
class PlayResult:
    features: dict
    coverage: dict
    financial_evidence: dict[int, LossEvidence]
    terminal: TerminalLoss


def prepare_f1_inputs(view, sessions, gaming_blocks, context, links, *, gaming_gap_ns):
    """Resolve common positions against one admitted full history and its source rows."""
    if view.observation_start is not None or view.observation_end is not None:
        raise ValueError("Session F1 requires an admitted full history")
    events = view.events
    times, kinds, amounts = events.timestamp.tolist(), events.event_type.tolist(), events.amount.tolist()
    orders, segments = events.event_order.tolist(), events["_segment"].tolist()

    def event_at(position, classification=None):
        return SourceEvent(position, _elapsed_nanoseconds(_EPOCH, times[position]), int(segments[position]),
                           kinds[position], amounts[position], classification)

    sessions_by_id = {row["session_id"]: row for row in sessions}
    link_by_id = {row["transition_id"]: row for row in links}
    player_ids = {row["player_id"] for row in sessions}
    if len(sessions_by_id) != len(sessions) or len(link_by_id) != len(links) or len(player_ids) > 1:
        raise ValueError("Invalid common session or link ownership")
    for row in sessions:
        first, last = row["first_event_position"], row["last_event_position"]
        if (not 0 <= first <= last < len(events) or orders[first] != row["first_source_order"]
                or orders[last] != row["last_source_order"] or segments[first] != row["first_continuity_segment"]
                or segments[last] != row["last_continuity_segment"] or times[first] != row["start_utc"]
                or times[last] != row["last_activity_utc"]):
            raise ValueError("Common activity endpoints differ from the admitted source")
    if any(left["last_event_position"] >= right["first_event_position"] for left, right in pairwise(sessions)):
        raise ValueError("Common activity spans are out of order")

    positions = events.index.get_indexer(view.rounds.index).tolist()
    round_money = list(view.rounds[["funding_source", "bet_amount", "win_amount"]].itertuples(index=False, name=None))
    blocks_by_session = defaultdict(list)
    cursor = 0
    for block in gaming_blocks:
        session_id = block["session_id"]
        owner = sessions_by_id.get(session_id)
        first, last = block["first_round_position"], block["last_round_position"]
        stop = cursor + block["round_count"]
        if (owner is None or owner["player_id"] != block["player_id"] or not cursor < stop <= len(positions)
                or positions[cursor] != first or positions[stop - 1] != last
                or not owner["first_event_position"] <= first <= last <= owner["last_event_position"]
                or orders[first] != block["first_round_source_order"] or orders[last] != block["last_round_source_order"]):
            raise ValueError("Common gaming block differs from the admitted source rounds")
        selected = []
        for index in range(cursor, stop):
            position = positions[index]
            funding, stake, payout = round_money[index]
            if funding != block["funding_source"] or segments[position] != block["continuity_segment"]:
                raise ValueError("Common gaming block funding or continuity differs from source")
            selected.append(Round(position, _elapsed_nanoseconds(_EPOCH, times[position]), int(segments[position]),
                                  funding, stake, payout, block["block_id"]))
        blocks_by_session[session_id].append(tuple(selected))
        cursor = stop
    if cursor != len(positions):
        raise ValueError("Common gaming blocks do not cover the admitted rounds")

    events_by_session, intersession = defaultdict(dict), defaultdict(list)
    seen_context = set()
    for row in context:
        assignment = row["assignment"]
        if assignment not in {"in_session", "intersession"}:
            continue
        position = row["source_position"]
        if (position in seen_context or not 0 <= position < len(events) or row["player_id"] not in player_ids
                or row["event_type"] != kinds[position] or row["source_order"] != orders[position]
                or row["continuity_segment"] != segments[position] or row["recorded_utc"] != times[position]
                or kinds[position] == "selfexclusevOn"):
            raise ValueError("Invalid or administrative common feature context reference")
        seen_context.add(position)
        event = event_at(position, row["bonus_classification"])
        if assignment == "in_session":
            owner = sessions_by_id.get(row["session_id"])
            if owner is None or not owner["first_event_position"] < position < owner["last_event_position"]:
                raise ValueError("Common in-session context falls outside its activity envelope")
            events_by_session[row["session_id"]][position] = event
        else:
            link = link_by_id.get(row["transition_id"])
            if link is None or not link["from_event_position"] < position < link["to_event_position"]:
                raise ValueError("Common intersession context falls outside its adjacent link")
            intersession[row["transition_id"]].append(event)

    starts = [row["first_event_position"] for row in sessions]
    for position, (kind, amount) in enumerate(zip(kinds, amounts, strict=True)):
        if kind != "DepositWithdraw" or amount is None or amount == 0:
            continue
        index = bisect_right(starts, position) - 1
        if index < 0 or position > sessions[index]["last_event_position"]:
            raise ValueError("Common session scope omits an observed qualifying transaction")
        session_id = sessions[index]["session_id"]
        events_by_session[session_id][position] = event_at(position)

    prepared = tuple(Session(row["player_id"], row["session_id"], row["first_event_position"], row["last_event_position"],
                             row["first_continuity_segment"], row["last_continuity_segment"], row["left_boundary"],
                             row["right_boundary"], gaming_gap_ns, tuple(blocks_by_session[row["session_id"]]),
                             tuple(event for _, event in sorted(events_by_session[row["session_id"]].items())))
                     for row in sessions)
    return prepared, {key: tuple(sorted(records, key=lambda event: event.position)) for key, records in intersession.items()}
