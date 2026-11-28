"""Source resolution and round-indexed signals for the session F2 experiment."""

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, DefaultContext, MAX_EMAX, MIN_EMIN, Overflow, Underflow, localcontext
from itertools import pairwise

from ..eda.coverage import PlayerView
from ..eda.sessions import _elapsed_nanoseconds
from .time_series import SIGNALS, _difference, _finite, _ratio


POLICIES = {"A": "game-independent-v1", "B": "game-aware-v1"}
FUNDINGS = ("REAL", "BONUS", "MIXED")
SECOND_NS = 1_000_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_PACE = "inter_round_seconds"
_STAKE_CHANGE = "stake_change"
_PREDECESSOR_SIGNALS = {_PACE, _STAKE_CHANGE}
_UNDEFINED = object()


@dataclass(frozen=True, slots=True)
class Round:
    position: int
    source_order: int
    timestamp_ns: int
    game_id: str
    stake: Decimal
    payout: Decimal


@dataclass(frozen=True, slots=True)
class SignalRun:
    policy: str
    signal: str
    first_position: int
    last_position: int
    first_source_order: int
    last_source_order: int
    predecessor_position: int | None
    values: tuple[float, ...]


def iter_blocks(
    view: PlayerView,
    sessions: Sequence[Mapping],
    gaming_blocks: Sequence[Mapping],
) -> Iterator[tuple[Mapping, tuple[Round, ...]]]:
    """Resolve authenticated common block references against an admitted history."""
    if view.observation_start is not None or view.observation_end is not None:
        raise ValueError("Session F2 requires an admitted full history")
    events = view.events
    positions = events.index.get_indexer(view.rounds.index).tolist()
    if positions and (positions[0] < 0 or any(a >= b for a, b in pairwise(positions))):
        raise ValueError("Eligible rounds must resolve to unique source positions in order")

    times, orders, segments = (events[name].tolist() for name in ("timestamp", "event_order", "_segment"))
    owners = {row["session_id"]: row for row in sessions}
    if len(owners) != len(sessions) or len({row["player_id"] for row in sessions}) > 1:
        raise ValueError("Invalid common session ownership")
    previous_end = -1
    for session in sessions:
        first, last = session["first_event_position"], session["last_event_position"]
        if (not previous_end < first <= last < len(events)
                or (orders[first], orders[last]) != (session["first_source_order"], session["last_source_order"])
                or (segments[first], segments[last]) != (
                    session["first_continuity_segment"], session["last_continuity_segment"])
                or _elapsed_nanoseconds(times[first], session["start_utc"]) != 0
                or _elapsed_nanoseconds(times[last], session["last_activity_utc"]) != 0):
            raise ValueError("Common activity endpoints differ from the admitted source")
        previous_end = last

    games, stakes, payouts, funding = (events[name].tolist() for name in (
        "game_id", "bet_amount", "win_amount", "funding_source",
    ))
    seen_blocks = set()
    block_counts, round_counts = Counter(), Counter()
    cursor = 0
    for block in gaming_blocks:
        session_id, block_id = block["session_id"], block["block_id"]
        owner = owners.get(session_id)
        first, last = block["first_round_position"], block["last_round_position"]
        stop = cursor + block["round_count"]
        category, segment = block["funding_source"], block["continuity_segment"]
        if (owner is None or owner["player_id"] != block["player_id"] or block_id in seen_blocks
                or category not in FUNDINGS or not cursor < stop <= len(positions)
                or (positions[cursor], positions[stop - 1]) != (first, last)
                or not owner["first_event_position"] <= first <= last <= owner["last_event_position"]
                or (orders[first], orders[last]) != (block["first_round_source_order"],
                                                    block["last_round_source_order"])):
            raise ValueError("Common gaming block differs from the admitted source rounds")

        aligned = []
        for position in positions[cursor:stop]:
            game = games[position]
            if (funding[position] != category or segments[position] != segment
                    or not isinstance(game, str) or not game.strip()):
                raise ValueError("Common gaming block funding, continuity or game identity differs from source")
            aligned.append(Round(position, orders[position], _elapsed_nanoseconds(_EPOCH, times[position]),
                                 game, stakes[position], payouts[position]))
        seen_blocks.add(block_id)
        block_counts[session_id] += 1
        round_counts[session_id, category] += len(aligned)
        cursor = stop
        yield block, tuple(aligned)

    if cursor != len(positions):
        raise ValueError("Common gaming blocks do not cover the admitted rounds")
    for session in sessions:
        session_id = session["session_id"]
        if block_counts[session_id] != session["gaming_block_count"] or any(
            round_counts[session_id, category] != session[f"{category.lower()}_round_count"]
            for category in FUNDINGS
        ):
            raise ValueError("Admitted funding counts differ from the common activity session")


def _round_samples(rounds):
    """Build A samples once and remember game starts for B."""
    samples = {signal: [] for signal in SIGNALS}
    starts = [0]
    previous = None
    # Widen the exponent range and trap Decimal underflow as in the legacy
    # extractor. Use a deterministic context for native amounts and ratios.
    with localcontext(DefaultContext, prec=80, Emax=MAX_EMAX, Emin=MIN_EMIN) as context:
        context.traps[Overflow] = True
        context.traps[Underflow] = True
        for index, current in enumerate(rounds):
            if previous is not None and current.game_id != previous.game_id:
                starts.append(index)
            stake, payout = current.stake, current.payout
            samples["stake"].append(_finite(stake))
            samples["net_result"].append(_difference(payout, stake))
            samples[_STAKE_CHANGE].append(_difference(stake, previous.stake, relative=True)
                                          if previous is not None and previous.stake > 0 else _UNDEFINED)
            samples[_PACE].append((current.timestamp_ns - previous.timestamp_ns) / SECOND_NS
                                  if previous is not None else _UNDEFINED)
            samples["payout_ratio"].append(_ratio(payout, stake) if stake > 0 else _UNDEFINED)
            previous = current
    return samples, starts


def _finite_runs(rounds, samples, starts, policy, signal):
    runs = []
    observed = undefined = invalid = 0
    for start, stop in pairwise([*starts, len(rounds)]):
        run_start = start
        values = []
        for index in range(start, stop):
            sample = _UNDEFINED if index == start and signal == _STAKE_CHANGE else samples[index]
            if sample is _UNDEFINED:
                undefined += 1
            elif sample is None:
                invalid += 1
            else:
                values.append(sample)
                observed += 1
                continue
            if values:
                runs.append(_make_run(rounds, policy, signal, run_start, index - 1, values))
            run_start = index + 1
            values = []
        if values:
            runs.append(_make_run(rounds, policy, signal, run_start, stop - 1, values))
    return runs, dict(policy=policy, signal=signal, observed_samples=observed, missing_samples=undefined + invalid,
                      undefined_samples=undefined, invalid_samples=invalid, sequences=len(starts),
                      game_boundaries=len(starts) - 1)


def _make_run(rounds, policy, signal, start, end, values):
    first, last = rounds[start], rounds[end]
    predecessor = rounds[start - 1].position if signal in _PREDECESSOR_SIGNALS else None
    return SignalRun(policy, signal, first.position, last.position, first.source_order, last.source_order,
                     predecessor, tuple(values))


def segment_block(rounds: Sequence[Round]) -> tuple[list[SignalRun], list[dict]]:
    """Yield finite runs and sample coverage for both versions of one gaming block."""
    if not rounds:
        raise ValueError("Session F2 gaming blocks must contain at least one admitted round")
    samples, game_starts = _round_samples(rounds)
    runs, diagnostics = [], []
    for signal, values in samples.items():
        control, coverage_a = _finite_runs(rounds, values, [0], "A", signal)
        if len(game_starts) == 1 or signal == _PACE:
            aware = [replace(run, policy="B") for run in control]
            coverage_b = coverage_a | {"policy": "B"}
        else:
            aware, coverage_b = _finite_runs(rounds, values, game_starts, "B", signal)
        runs.extend(control)
        runs.extend(aware)
        diagnostics.extend((coverage_a, coverage_b))
    return runs, diagnostics
