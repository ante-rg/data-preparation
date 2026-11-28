"""Past-only stake references sampled at observed cross-game destinations."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby
from math import isfinite


REFERENCE_MINIMUM = 20
PERCENTILES = (25, 50, 75, 95)
PERSISTENCE_WINDOWS = (1, 5, 10)


@dataclass(frozen=True, slots=True)
class Destination:
    scope: str
    observation_id: str
    origin: object
    destination: object
    comparison: object


class _PriorStakes:
    """Order statistics of observed stakes in a preallocated count tree."""

    def __init__(self, coordinates):
        self.values = sorted(coordinates)
        self.indices = {value: index for index, value in enumerate(self.values, start=1)}
        self.tree = [0] * (len(self.values) + 1)
        self.count = 0

    def observe(self, stake):
        index = self.indices[stake]
        self.count += 1
        while index < len(self.tree):
            self.tree[index] += 1
            index += index & -index

    def _select(self, rank):
        """Find the zero-based rank among observed stakes, retaining ties."""
        index = 0
        step = 1 << (len(self.values).bit_length() - 1)
        while step:
            candidate = index + step
            if candidate < len(self.tree) and self.tree[candidate] <= rank:
                rank -= self.tree[candidate]
                index = candidate
            step >>= 1
        return self.values[index]

    def quantile(self, percentile):
        index, remainder = divmod((self.count - 1) * percentile, 100)
        lower = Fraction(self._select(index))
        if not remainder:
            return lower
        upper = Fraction(self._select(index + 1))
        return lower + (upper - lower) * Fraction(remainder, 100)


def _finite(value):
    if value is None:
        return None
    try:
        result = float(value)
    except OverflowError:
        return None
    return result if isfinite(result) and (result != 0 or value == 0) else None


def _relative(change, baseline):
    return change / baseline if change is not None and baseline is not None and baseline > 0 else None


def _eur(value, rate):
    return _finite(value * rate) if value is not None and rate is not None else None


def _median(rounds):
    stakes = sorted(round_.stake for round_ in rounds)
    mid = len(stakes) // 2
    if len(stakes) % 2:
        return Fraction(stakes[mid])
    return (Fraction(stakes[mid - 1]) + Fraction(stakes[mid])) / 2


def _evidence(item, run, index, history, first_visit, rate, ordinal):
    origin, destination = item.origin, item.destination
    stake = Fraction(destination.stake)
    before = Fraction(origin.stake)
    available = history.count >= REFERENCE_MINIMUM
    p25, median, p75, p95 = (tuple(history.quantile(q) for q in PERCENTILES)
                             if available else (None, None, None, None))
    deviation = stake - median if available else None
    comparison = item.comparison
    record = {
        "scope": item.scope, "observation_id": item.observation_id, "funding": destination.funding,
        "origin_position": origin.position, "destination_position": destination.position,
        "comparison_ordinal": ordinal, "prior_count": history.count,
        "first_observed_game_visit": first_visit, "prior_reference_available": available,
        "prior_p25_eur": _eur(p25, rate), "prior_median_eur": _eur(median, rate),
        "prior_p75_eur": _eur(p75, rate), "prior_p95_eur": _eur(p95, rate),
        "delta_from_prior_median_eur": _eur(deviation, rate),
        "relative_to_prior_median": _finite(_relative(deviation, median)),
        "inside_prior_iqr": p25 <= stake <= p75 if available else None,
        "above_prior_p95": stake > p95 if available else None,
        "direct_delta_eur": _finite(comparison.delta_eur),
        "direct_relative_delta": _finite(comparison.relative),
        "direct_direction": comparison.direction,
        "primary_status": comparison.threshold_status("primary"),
        "sensitivity_status": comparison.threshold_status("sensitivity"),
    }
    for width in PERSISTENCE_WINDOWS:
        prefix = f"rounds_{width}_"
        complete = index + width <= len(run)
        window = _median(run[index:index + width]) if complete else None
        origin_delta = window - before if complete else None
        history_delta = window - median if complete and available else None
        record.update({
            prefix + "complete": complete,
            prefix + "median_eur": _eur(window, rate),
            prefix + "delta_from_origin_eur": _eur(origin_delta, rate),
            prefix + "relative_to_origin": _finite(_relative(origin_delta, before)),
            prefix + "delta_from_prior_median_eur": _eur(history_delta, rate),
            prefix + "relative_to_prior_median": _finite(_relative(history_delta, median)),
            prefix + "inside_prior_iqr": p25 <= window <= p75 if complete and available else None,
            prefix + "above_prior_p95": window > p95 if complete and available else None,
        })
    return record


def historical_context(sessions, games, destinations, rate):
    """Resolve destination references before observing the current source round.

    Coordinate allocation uses all distinct observed prices for logarithmic
    updates. Only earlier positions increment counts or affect quantiles.
    """
    if not sessions:
        if destinations:
            raise ValueError("Historical context requires the containing account sessions")
        return []
    by_position, coordinates = defaultdict(list), defaultdict(set)
    for item in destinations:
        if (item.origin.position >= item.destination.position or item.comparison.same_game is not False
                or item.origin.funding != item.destination.funding):
            raise ValueError("Historical context requires ordered cross-game compatible endpoints")
        by_position[item.destination.position].append(item)
    for session in sessions:
        if session.player_id != sessions[0].player_id:
            raise ValueError("Historical context is account-local")
        for block in session.blocks:
            for round_ in block:
                coordinates[games[round_.position], round_.funding].add(round_.stake)
    histories = {key: _PriorStakes(values) for key, values in coordinates.items()}
    seen_games, rows = set(), []
    ordinals = Counter()
    account_id = sessions[0].player_id
    previous_position = -1
    exact_rate = Fraction(rate) if rate is not None else None
    for session in sessions:
        for block in session.blocks:
            for game, group in groupby(block, key=lambda round_: games[round_.position]):
                run = tuple(group)
                for index, round_ in enumerate(run):
                    if round_.position <= previous_position:
                        raise ValueError("Historical context requires strictly increasing source positions")
                    previous_position = round_.position
                    history = histories[game, round_.funding]
                    for item in by_position.pop(round_.position, ()):
                        if item.destination != round_:
                            raise ValueError("Historical endpoint differs from the resolved destination")
                        key = (item.scope, item.observation_id)
                        ordinals[key] += 1
                        row = _evidence(item, run, index, history, game not in seen_games,
                                        exact_rate, ordinals[key])
                        rows.append({"player_id": account_id, **row})
                    history.observe(round_.stake)
                    seen_games.add(game)
    if by_position:
        raise ValueError("Historical destination falls outside the account's accepted rounds")
    return rows
