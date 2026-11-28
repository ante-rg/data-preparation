"""Account-local logical data for the common retrospective session architecture."""

from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
import hmac
from itertools import pairwise
import json
from math import isfinite
from numbers import Integral
import re

import pandas as pd

from ..eda.coverage import ContinuityBreak, PlayerView
from .activity_topology import ACTIVITY_GAP_MINUTES, VERSION, ActivityTopology, prepare_activity_topology
from .common_fields import (
    ACCOUNT_NAMESPACE, BONUS_CLASSES, FIELDS, IDENTITY_VERSION, PRIMARY_KEYS,
    RETROSPECTIVE_ASSUMPTION, SOURCE_DATASET_VERSION,
)
from .fixed_fx import FixedFXSnapshot


_OUTCOME_EVENT = "selfexclusevOn"
_CURRENCY = re.compile(r"[A-Z]{3}")
_KEY = re.compile(r"[a-f0-9]{64}")
_INT64_MIN = -(2 ** 63)
_INT64_MAX = 2 ** 63 - 1
_ACTIVITY_GAP_NS = ACTIVITY_GAP_MINUTES * 60 * 10 ** 9
_ALL_BREAK_FLAGS = sum(break_type.value for break_type in ContinuityBreak)
AccountTables = dict[str, list[dict]]


def _required_text(value, description):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{description} must be nonblank text")
    return value


@dataclass(frozen=True, slots=True)
class ResearchIdentity:
    """Pseudonymous keys under one access-controlled high-entropy dataset key."""

    secret: bytes = field(repr=False)

    def __post_init__(self):
        if not isinstance(self.secret, bytes) or len(self.secret) < 32:
            raise ValueError("The research identity secret must contain at least 32 bytes")

    def _derive(self, domain, *parts):
        payload = [IDENTITY_VERSION, domain]
        payload.extend(_required_text(part, "Identity component") for part in parts)
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return hmac.digest(self.secret, encoded, "sha256").hex()

    @property
    def key_fingerprint(self):
        """A domain-separated key identifier for versioned private roster binding."""
        return self._derive("key-fingerprint")

    def player_id(self, namespace, provider_id):
        return self._derive("account", namespace, provider_id)

    def session_id(self, player_id, topology_version, first_event_id):
        return self._derive("session", player_id, topology_version, first_event_id)

    def block_id(self, player_id, session_id, topology_version, gaming_gap_minutes, first_event_id):
        return self._derive("gaming-block", player_id, session_id, topology_version,
                            float(gaming_gap_minutes).hex(), first_event_id)

    def transition_id(self, player_id, origin_id, destination_id):
        return self._derive("transition", player_id, origin_id, destination_id)

    def context_id(self, player_id, event_id):
        return self._derive("context", player_id, event_id)

    def activation_id(self, player_id, event_id):
        return self._derive("activation", player_id, event_id)


@dataclass(frozen=True, slots=True)
class CommonAccount:
    tables: AccountTables
    topology: ActivityTopology


def _ns(value):
    """Read a UTC instant without losing submicrosecond precision."""
    if isinstance(value, Integral) and not isinstance(value, bool):
        instant = int(value)
    elif isinstance(value, datetime) and value.utcoffset() == timedelta(0):
        instant = pd.Timestamp(value).value
    else:
        raise ValueError("Expected an exact UTC timestamp")
    if not _INT64_MIN < instant <= _INT64_MAX:
        raise ValueError("UTC timestamp exceeds the valid nanosecond range")
    return instant


def _flags(flags):
    result = 0
    for flag in flags:
        result |= flag
    return result


def _bonus_classification(kind, amount):
    classes = BONUS_CLASSES.get(kind)
    if classes is None:
        return None
    if kind != "UpdateBonusBalance":
        return classes[0]
    if amount is None:
        return "balance_update_unknown"
    if amount > 0:
        return "balance_credit"
    if amount < 0:
        return "balance_debit"
    return "balance_update_zero"


def _block_boundary(origin, destination, continuity_field):
    if origin is None or destination is None:
        return "activity_session_edge"
    if getattr(origin, continuity_field) != getattr(destination, continuity_field):
        return "continuity_break"
    if origin.funding_source != destination.funding_source:
        return "funding_switch"
    return "gaming_gap"


def _link_exclusion(flags):
    if flags & ContinuityBreak.ORDER_GAP:
        return "source_order_gap"
    if flags:
        return "conservative_continuity_break"
    return None


def prepare_common_account(
    view: PlayerView, *, source_package: str, namespace: str, currency_status: str,
    fx: FixedFXSnapshot, identity: ResearchIdentity, gaming_gap_minutes: float = 60,
) -> CommonAccount:
    """Build common records from one admitted, full-history PlayerView.

    Source positions address the same admitted view. A restricted roster must
    supply the original history location and fingerprint when resolving them.
    """
    player_id = identity.player_id(namespace, view.player_id)
    events = view.events
    if not events.player_id.eq(view.player_id).all():
        raise ValueError("Common account view has contradictory source ownership")
    event_ids = events.event_id.tolist()
    if any(not isinstance(event_id, str) or not event_id.strip() for event_id in event_ids):
        raise ValueError("Common account has an invalid source event identity")
    if len(set(event_ids)) != len(event_ids):
        raise ValueError("Common account has duplicate source event identities")

    topology = prepare_activity_topology(view, gaming_gap_minutes=gaming_gap_minutes)
    times = events.timestamp.tolist()
    orders = events.event_order.tolist()
    kinds = events.event_type.tolist()
    amounts = events.amount.tolist()
    segments = events["_segment"].tolist()
    break_flags = events["_continuity_reasons"].tolist()
    currency = None if view.currency in (None, "UNKNOWN") else view.currency
    common = {"player_id": player_id}
    player = common | dict(
        source_package=source_package, account_namespace=namespace,
        dataset_version=SOURCE_DATASET_VERSION, identity_version=IDENTITY_VERSION,
        currency=currency, currency_metadata_status=currency_status,
        fx_snapshot_version=fx.version, conversion_available=currency in fx.rates,
        first_recorded_utc=times[0] if times else None, last_recorded_utc=times[-1] if times else None,
        source_event_count=len(events), eligible_round_count=len(view.rounds),
        retrospective_assumption=RETROSPECTIVE_ASSUMPTION, verified_coverage=None,
    )
    tables = {name: [] for name in FIELDS if name != "splits"}
    tables["players"].append(player)
    blocks_by_session = defaultdict(list)
    for block in topology.gaming_blocks:
        blocks_by_session[block.session_id].append(block)

    def add_context(positions, assignment, session_id=None, transition_id=None):
        for position in positions:
            kind = kinds[position]
            tables["context"].append(common | dict(
                context_id=identity.context_id(player_id, event_ids[position]),
                assignment=assignment, session_id=session_id, transition_id=transition_id,
                source_position=position, source_order=orders[position], recorded_utc=times[position],
                event_type=kind, bonus_classification=_bonus_classification(kind, amounts[position]),
                continuity_segment=segments[position], continuity_break_flags=break_flags[position],
            ))

    for index, session in enumerate(topology.sessions):
        first, last = session.first_position, session.last_position
        session_id = identity.session_id(player_id, topology.version, event_ids[first])
        left = topology.sessions[index - 1].last_position if session.left_boundary == "inactivity" else None
        right = topology.sessions[index + 1].first_position if session.right_boundary == "inactivity" else None
        blocks = blocks_by_session[session.session_id]
        funding_counts = Counter()
        for block_index, block in enumerate(blocks):
            start, end = block.round_positions[0], block.round_positions[-1]
            from_block = blocks[block_index - 1] if block_index else None
            to_block = blocks[block_index + 1] if block_index + 1 < len(blocks) else None
            count = len(block.round_positions)
            funding_counts[block.funding_source] += count
            tables["gaming_blocks"].append(common | dict(
                session_id=session_id, block_id=identity.block_id(
                    player_id, session_id, topology.version, topology.gaming_gap_minutes, event_ids[start],
                ),
                block_ordinal=block_index + 1, funding_source=block.funding_source,
                first_round_position=start, last_round_position=end,
                first_round_source_order=orders[start], last_round_source_order=orders[end],
                round_count=count, continuity_segment=block.continuity_id,
                left_boundary=_block_boundary(from_block, block, "continuity_id"),
                right_boundary=_block_boundary(block, to_block, "continuity_id"),
                gaming_gap_minutes=float(topology.gaming_gap_minutes), topology_version=topology.version,
            ))
        deposits = withdrawals = 0
        for position in session.activity_positions:
            if kinds[position] == "DepositWithdraw":
                deposits += amounts[position] > 0
                withdrawals += amounts[position] < 0
        rounds = sum(funding_counts.values())
        tables["sessions"].append(common | dict(
            session_id=session_id, session_ordinal=session.session_id, session_definition_version=topology.version,
            start_utc=times[first], last_activity_utc=times[last], first_event_position=first,
            last_event_position=last, first_source_order=orders[first], last_source_order=orders[last],
            duration_ns=_ns(times[last]) - _ns(times[first]), qualifying_event_count=len(session.activity_positions),
            eligible_round_count=rounds, deposit_count=deposits, withdrawal_count=withdrawals,
            financial_only=rounds == 0, gaming_block_count=len(blocks),
            real_round_count=funding_counts["REAL"], bonus_round_count=funding_counts["BONUS"],
            mixed_round_count=funding_counts["MIXED"],
            first_continuity_segment=segments[first], last_continuity_segment=segments[last],
            continuity_break_flags=_flags(break_flags[first:last + 1]),
            left_boundary=session.left_boundary, right_boundary=session.right_boundary,
            left_witness_position=left, left_witness_utc=times[left] if left is not None else None,
            right_witness_position=right, right_witness_utc=times[right] if right is not None else None,
            retrospective_assumption=RETROSPECTIVE_ASSUMPTION,
            verified_available_utc=None, verified_coverage=None,
        ))
        add_context(session.context_positions, "in_session", session_id=session_id)

    for index, link in enumerate(topology.links, start=1):
        origin = tables["sessions"][link.from_session_id - 1]
        destination = tables["sessions"][link.to_session_id - 1]
        start, stop = origin["last_event_position"], destination["first_event_position"]
        flags = _flags(break_flags[start + 1:stop + 1])
        transition_id = identity.transition_id(player_id, origin["session_id"], destination["session_id"])
        tables["session_links"].append(common | dict(
            transition_id=transition_id, from_session_id=origin["session_id"],
            to_session_id=destination["session_id"], transition_ordinal=index,
            gap_ns=_ns(times[stop]) - _ns(times[start]), continuity_clear=link.continuity_clear,
            structurally_eligible=link.continuity_clear, ineligibility_reason=_link_exclusion(flags),
            continuity_break_flags=flags, from_event_position=start, to_event_position=stop,
            from_source_order=orders[start], to_source_order=orders[stop],
            destination_left_boundary=destination["left_boundary"],
            destination_right_boundary=destination["right_boundary"],
            destination_right_witness_utc=destination["right_witness_utc"],
            destination_right_witness_position=destination["right_witness_position"],
            verified_available_utc=None, verified_coverage=None,
        ))
        add_context(link.context_positions, "intersession", transition_id=transition_id)

    if topology.sessions:
        first = topology.sessions[0].first_position
        before, after = [], []
        for position in topology.unassigned_context_positions:
            (before if position < first else after).append(position)
        add_context(before, "before_first")
        add_context(after, "after_last")
    else:
        add_context(topology.unassigned_context_positions, "no_sessions")
    tables["context"].sort(key=lambda row: row["source_position"])

    for ordinal, position in enumerate(topology.outcome_positions, start=1):
        tables["outcomes"].append(common | dict(
            activation_id=identity.activation_id(player_id, event_ids[position]),
            activation_ordinal=ordinal, recorded_utc=times[position], source_order=orders[position],
            source_position=position, ascertainment_status="recorded_activation",
            verified_available_utc=None, verified_expiry_utc=None, verified_release_utc=None,
        ))
    validate_common_account(tables)
    return CommonAccount(tables, topology)


def _require(condition, description):
    if not condition:
        raise ValueError(description)


def _valid_type(kind, value):
    if kind == "int64":
        return isinstance(value, Integral) and not isinstance(value, bool) and 0 <= value <= _INT64_MAX
    if kind == "float64":
        return isinstance(value, float) and isfinite(value)
    if kind == "bool":
        return type(value) is bool
    if kind == "string":
        return isinstance(value, str) and bool(value.strip())
    if kind == "timestamp_ns_utc":
        try:
            _ns(value)
        except (ValueError, OverflowError):
            return False
        return True
    if kind == "decimal128_38_2":
        return isinstance(value, Decimal) and value.is_finite()
    raise ValueError(f"Unknown common field type {kind}")


def _validate_fields(table, rows, player_id):
    fields = FIELDS[table]
    primary_key = PRIMARY_KEYS[table]
    seen = set()
    for row in rows:
        _require(isinstance(row, Mapping) and row.keys() == fields.keys(), f"Invalid {table} fields")
        _require(row["player_id"] == player_id, f"Contradictory {table} account ownership")
        for name, spec in fields.items():
            value = row[name]
            if value is None:
                _require(spec["nullable"], f"Unexpected null {table}.{name}")
            else:
                _require(_valid_type(spec["type"], value), f"Invalid {table}.{name} type or range")
                _require(spec["allowed"] is None or value in spec["allowed"], f"Invalid {table}.{name} value")
        key = row[primary_key]
        _require(_KEY.fullmatch(key) is not None, f"Invalid {table} key")
        _require(key not in seen, f"Duplicate {table} key")
        seen.add(key)


def _block_row_boundary(origin, destination):
    if origin is None or destination is None:
        return "activity_session_edge"
    if origin["continuity_segment"] != destination["continuity_segment"]:
        return "continuity_break"
    if origin["funding_source"] != destination["funding_source"]:
        return "funding_switch"
    return "gaming_gap"


def _verify_session_counts(session, blocks):
    funding_counts = Counter()
    for block in blocks:
        funding_counts[block["funding_source"]] += block["round_count"]
    for funding in ("REAL", "BONUS", "MIXED"):
        _require(session[f"{funding.lower()}_round_count"] == funding_counts[funding],
                 "Gaming-block funding counts do not reconcile with the session")
    rounds = sum(funding_counts.values())
    _require(
        session["eligible_round_count"] == rounds and session["gaming_block_count"] == len(blocks)
        and session["qualifying_event_count"] == rounds + session["deposit_count"] + session["withdrawal_count"]
        and session["financial_only"] == (rounds == 0),
        "Activity session counts and nested gaming blocks do not reconcile",
    )


def validate_common_account(tables: Mapping[str, Sequence[Mapping]]) -> None:
    """Validate complete common records for one account before or after storage."""
    required = FIELDS.keys() - {"splits"}
    _require(required <= tables.keys() <= FIELDS.keys(), "Incorrect common account tables")
    _require(len(tables["players"]) == 1, "Expected exactly one common player")
    player = tables["players"][0]
    _require(isinstance(player, Mapping) and "player_id" in player, "Missing common player key")
    for table, rows in tables.items():
        _validate_fields(table, rows, player["player_id"])
    if "splits" in tables:
        _require(len(tables["splits"]) == 1, "Expected exactly one split for the common player")

    currency = player["currency"]
    if player["currency_metadata_status"] == "known":
        _require(currency is not None and _CURRENCY.fullmatch(currency), "Invalid known currency metadata")
    else:
        _require(currency is None and not player["conversion_available"], "Contradictory unknown currency metadata")
    sessions = tables["sessions"]
    session_by_id = {row["session_id"]: row for row in sessions}
    ref_times = {}
    ref_orders = {}
    n_events = player["source_event_count"]
    if n_events:
        _require(player["first_recorded_utc"] is not None and player["last_recorded_utc"] is not None,
                 "Missing common player observation boundaries")
        ref_times[0] = _ns(player["first_recorded_utc"])
        last_time = _ns(player["last_recorded_utc"])
        _require(n_events != 1 or ref_times[0] == last_time, "Contradictory common player observation boundaries")
        ref_times[n_events - 1] = last_time
    else:
        _require(player["first_recorded_utc"] is None and player["last_recorded_utc"] is None,
                 "Empty observation has a recorded endpoint")

    def reference(position, order, time=None):
        _require(position < n_events, "Common source reference exceeds the admitted history")
        _require(ref_orders.setdefault(position, order) == order, "Contradictory source order references")
        if time is not None:
            instant = _ns(time)
            _require(ref_times.setdefault(position, instant) == instant, "Contradictory source time references")

    blocks_by_session = defaultdict(list)
    block_order = []
    gaps = set()
    for block in tables["gaming_blocks"]:
        session = session_by_id.get(block["session_id"])
        _require(session is not None, "Gaming block references an unknown session")
        first, last = block["first_round_position"], block["last_round_position"]
        _require(session["first_event_position"] <= first <= last <= session["last_event_position"],
                 "Gaming block is outside its owning session")
        _require(1 <= block["round_count"] <= last - first + 1, "Invalid gaming-block round count")
        _require((first == last) == (block["round_count"] == 1), "Contradictory gaming-block round range")
        _require(block["gaming_gap_minutes"] > 0 and block["topology_version"] == VERSION,
                 "Unsupported gaming topology")
        _require(session["first_continuity_segment"] <= block["continuity_segment"] <= session["last_continuity_segment"],
                 "Gaming block has an invalid conservative continuity segment")
        gaps.add(block["gaming_gap_minutes"])
        reference(first, block["first_round_source_order"])
        reference(last, block["last_round_source_order"])
        blocks_by_session[block["session_id"]].append(block)
        block_order.append((session["session_ordinal"], block["block_ordinal"]))
    _require(len(gaps) <= 1 and block_order == sorted(block_order), "Mixed gaming parameters or out-of-order blocks")

    qualifying_endpoints = set()
    for index, session in enumerate(sessions):
        _require(session["session_ordinal"] == index + 1 and session["session_definition_version"] == VERSION,
                 "Unsupported activity-session version or invalid ordinal")
        first, last = session["first_event_position"], session["last_event_position"]
        start_ns, last_ns = _ns(session["start_utc"]), _ns(session["last_activity_utc"])
        _require(first <= last and last_ns - start_ns == session["duration_ns"],
                 "Invalid activity-session range or duration")
        _require(1 <= session["qualifying_event_count"] <= last - first + 1
                 and (first == last) == (session["qualifying_event_count"] == 1),
                 "Invalid session activity count")
        _require(session["first_continuity_segment"] <= session["last_continuity_segment"]
                 and not (session["continuity_break_flags"] & ~_ALL_BREAK_FLAGS),
                 "Invalid session continuity diagnostics")
        reference(first, session["first_source_order"], session["start_utc"])
        reference(last, session["last_source_order"], session["last_activity_utc"])
        qualifying_endpoints.update((first, last))
        blocks = blocks_by_session[session["session_id"]]
        _verify_session_counts(session, blocks)
        for block_index, block in enumerate(blocks):
            first_round, last_round = block["first_round_position"], block["last_round_position"]
            left = blocks[block_index - 1] if block_index else None
            right = blocks[block_index + 1] if block_index + 1 < len(blocks) else None
            _require(block["block_ordinal"] == block_index + 1 and
                     (left is None or left["last_round_position"] < first_round
                      and left["continuity_segment"] <= block["continuity_segment"]),
                     "Gaming block ordinals, ranges or continuity are out of order")
            _require(block["left_boundary"] == _block_row_boundary(left, block)
                     and block["right_boundary"] == _block_row_boundary(block, right),
                     "Gaming-block boundary diagnostics are contradictory")
            qualifying_endpoints.update((first_round, last_round))
        for side, other_index, event_position, event_time in (
            ("left", index - 1, "last_event_position", "last_activity_utc"),
            ("right", index + 1, "first_event_position", "start_utc"),
        ):
            position = session[f"{side}_witness_position"]
            timestamp = session[f"{side}_witness_utc"]
            if session[f"{side}_boundary"] == "inactivity":
                _require(0 <= other_index < len(sessions) and timestamp is not None,
                         "Activity-session inactivity requires an observed adjacent witness")
                other = sessions[other_index]
                _require(position == other[event_position] and _ns(timestamp) == _ns(other[event_time]),
                         "Activity-session inactivity witness conflicts with the adjacent endpoint")
            else:
                _require(position is None and timestamp is None, "Unobserved activity gap has a witness")

    links = tables["session_links"]
    _require(len(links) == max(0, len(sessions) - 1), "Incomplete adjacent session-link inventory")
    link_by_id = {row["transition_id"]: row for row in links}
    for index, ((origin, destination), link) in enumerate(zip(pairwise(sessions), links, strict=True), start=1):
        _require(link["transition_ordinal"] == index and link["from_session_id"] == origin["session_id"]
                 and link["to_session_id"] == destination["session_id"],
                 "Session link must connect the adjacent ordered endpoints")
        _require(link["from_event_position"] == origin["last_event_position"] < destination["first_event_position"]
                 == link["to_event_position"] and link["from_source_order"] == origin["last_source_order"]
                 and link["to_source_order"] == destination["first_source_order"],
                 "Session link source range does not match adjacent endpoints")
        recorded_gap = _ns(destination["start_utc"]) - _ns(origin["last_activity_utc"])
        _require(link["gap_ns"] == recorded_gap and origin["right_boundary"] == destination["left_boundary"],
                 "Session link recorded gap or adjacent boundaries are contradictory")
        flags = link["continuity_break_flags"]
        clear = origin["last_continuity_segment"] == destination["first_continuity_segment"]
        exclusion = _link_exclusion(flags)
        _require(origin["last_continuity_segment"] <= destination["first_continuity_segment"]
                 and clear == (flags == 0) == link["continuity_clear"] == link["structurally_eligible"]
                 and not (flags & ~_ALL_BREAK_FLAGS) and link["ineligibility_reason"] == exclusion,
                 "Session link conservative continuity is contradictory")
        boundary = "source_order_gap" if exclusion == "source_order_gap" else "inactivity"
        _require(destination["left_boundary"] == boundary and (boundary != "inactivity" or recorded_gap > _ACTIVITY_GAP_NS),
                 "Session link breaks the accepted activity boundary policy")
        for suffix in ("left_boundary", "right_boundary", "right_witness_position", "right_witness_utc"):
            actual, expected = link[f"destination_{suffix}"], destination[suffix]
            if suffix.endswith("_utc") and actual is not None and expected is not None:
                actual, expected = _ns(actual), _ns(expected)
            _require(actual == expected, "Session link destination evidence is contradictory")

    context = tables["context"]
    outcomes = tables["outcomes"]
    used_positions = qualifying_endpoints
    for rows in (context, outcomes):
        previous = -1
        for row in rows:
            position = row["source_position"]
            _require(position > previous and position not in used_positions,
                     "Repeated or out-of-order source position in context or outcomes")
            previous = position
            used_positions.add(position)
            reference(position, row["source_order"], row["recorded_utc"])

    for ordinal, row in enumerate(outcomes, start=1):
        _require(row["activation_ordinal"] == ordinal, "Invalid outcome activation ordinal")
    for row in context:
        _verify_context(row, sessions, session_by_id, link_by_id)

    excluded_positions = sorted(row["source_position"] for row in (*context, *outcomes))
    for session in sessions:
        first, last = session["first_event_position"], session["last_event_position"]
        excluded = bisect_left(excluded_positions, last) - bisect_left(excluded_positions, first)
        _require(session["qualifying_event_count"] == last - first + 1 - excluded,
                 "Activity and context do not reconcile with the session source range")
    _require(
        n_events == len(context) + len(outcomes) + sum(row["qualifying_event_count"] for row in sessions)
        and player["eligible_round_count"] == sum(row["eligible_round_count"] for row in sessions),
        "Common tables do not reconcile with source event and eligible round counts",
    )
    _require(all(right > left for left, right in pairwise(value for _, value in sorted(ref_orders.items())))
             and all(right >= left for left, right in pairwise(value for _, value in sorted(ref_times.items()))),
             "Common source references do not preserve source order and timestamp ties")


def _verify_context(row, sessions, session_by_id, link_by_id):
    kind = row["event_type"]
    _require(kind != _OUTCOME_EVENT and row["bonus_classification"] in BONUS_CLASSES.get(kind, (None,))
             and not (row["continuity_break_flags"] & ~_ALL_BREAK_FLAGS),
             "Invalid retained context event semantics")
    position, assignment = row["source_position"], row["assignment"]
    if assignment == "in_session":
        session = session_by_id.get(row["session_id"])
        _require(session is not None and row["transition_id"] is None
                 and session["first_event_position"] < position < session["last_event_position"],
                 "Context is outside its owning activity session")
        return
    if assignment == "intersession":
        link = link_by_id.get(row["transition_id"])
        _require(link is not None and row["session_id"] is None
                 and link["from_event_position"] < position < link["to_event_position"],
                 "Context is outside its owning intersession range")
        return
    _require(row["session_id"] is None and row["transition_id"] is None,
             "Unassigned edge context has an observation owner")
    if sessions:
        _require((assignment == "before_first" and position < sessions[0]["first_event_position"])
                 or (assignment == "after_last" and position > sessions[-1]["last_event_position"]),
                 "Unassigned context is outside its stated extract edge")
    else:
        _require(assignment == "no_sessions", "Context without sessions must have the no-sessions assignment")
