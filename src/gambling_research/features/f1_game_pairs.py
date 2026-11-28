"""Game identity and exact stake comparisons on the accepted F1 gaming blocks."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import pairwise
from math import isfinite

from .f1_inputs import FUNDINGS, prepare_f1_inputs


THRESHOLDS = {
    "primary": (Fraction(1), Fraction(1, 2)),
    "sensitivity": (Fraction(1, 5), Fraction(1, 4)),
}
_THRESHOLD_STATUSES = ("both", "absolute_only", "relative_only", "neither", "unavailable")
_DIRECTIONS = {-1: "decreases", 0: "unchanged", 1: "increases", None: "stake_unavailable"}
_ZERO = Fraction(0)
_PAIR_SCOPE = "One common activity session, within accepted gaming blocks in the stated funding category."
_PAIR_EVIDENCE = "Consecutive eligible common rounds with authenticated source game and stake values."


def resolve_account(view, tables, *, gaming_gap_ns):
    """Resolve exact game identities at the admitted source positions of F1 rounds."""
    sessions, context = prepare_f1_inputs(
        view, tables["sessions"], tables["gaming_blocks"], tables["context"], tables["session_links"],
        gaming_gap_ns=gaming_gap_ns,
    )
    source_games = view.events["game_id"].tolist()
    source_kinds = view.events["event_type"].tolist()
    games = {}
    seen_blocks = set()
    previous_position = -1
    for session, common in zip(sessions, tables["sessions"], strict=True):
        funding_counts = Counter()
        if len(session.blocks) != common["gaming_block_count"]:
            raise ValueError("Game-aware F1 block count differs from common session")
        for block in session.blocks:
            first = block[0]
            if first.block_id in seen_blocks or first.funding not in FUNDINGS:
                raise ValueError("Game-aware F1 requires distinct common blocks with admitted funding")
            seen_blocks.add(first.block_id)
            funding_counts[first.funding] += len(block)
            for round_ in block:
                position = round_.position
                game = source_games[position]
                if (position <= previous_position or source_kinds[position] != "ROUND"
                        or not isinstance(game, str) or not game.strip()):
                    raise ValueError("Common round has invalid source order, kind or game identity")
                games[position] = game
                previous_position = position
        if any(funding_counts[funding] != common[f"{funding.lower()}_round_count"] for funding in FUNDINGS):
            raise ValueError("Game-aware F1 funding counts differ from common session")
    return sessions, context, games


def _threshold_status(absolute, relative):
    if absolute is None or relative is None:
        return "unavailable"
    if absolute and relative:
        return "both"
    if absolute:
        return "absolute_only"
    if relative:
        return "relative_only"
    return "neither"


@dataclass(frozen=True, slots=True)
class StakeComparison:
    delta_eur: Fraction | None
    relative: Fraction | None
    direction: int | None
    same_game: bool

    def threshold_axes(self, policy):
        """Return the respective inclusive axis results, preserving missing evidence."""
        absolute, relative = THRESHOLDS[policy]
        if self.same_game:
            return None, None
        return (
            None if self.delta_eur is None else abs(self.delta_eur) >= absolute,
            None if self.relative is None else abs(self.relative) >= relative,
        )

    def threshold_status(self, policy):
        """Distinguish joint, single-axis, failed and unavailable cross-game results."""
        if self.same_game:
            return None
        return _threshold_status(*self.threshold_axes(policy))


def compare_stakes(before, after, rate, *, same_game):
    """Compare compatible native Decimal or rational stakes on the frozen EUR scale."""
    if before is None or after is None:
        return StakeComparison(None, None, None, same_game)
    coefficient = None if rate is None else Fraction(rate)
    if coefficient is not None and coefficient <= 0:
        raise ValueError("Frozen FX rate must be positive")
    if before == after:
        return StakeComparison(_ZERO if coefficient is not None else None, _ZERO if before > 0 else None,
                               0, same_game)
    origin = Fraction(before)
    delta = Fraction(after) - origin
    return StakeComparison(
        None if coefficient is None else delta * coefficient,
        delta / origin if origin > 0 else None,
        1 if delta > 0 else -1,
        same_game,
    )


def game_totals(rounds, games):
    """Count source rounds and sum exact unrounded native stakes by observed game."""
    counts, totals = Counter(), defaultdict(Fraction)
    for round_ in rounds:
        game = games[round_.position]
        counts[game] += 1
        totals[game] += Fraction(round_.stake)
    return {game: (count, totals[game]) for game, count in counts.items()}


def matched_game_means(origin_totals, destination_totals):
    """Use normalized pre-window game-round weights on both shared-game means."""
    shared = origin_totals.keys() & destination_totals.keys()
    if not shared:
        return None, None
    origin_count = sum(origin_totals[game][0] for game in shared)
    origin_sum = sum(Fraction(origin_totals[game][1]) for game in shared)
    weighted_destination = sum(
        Fraction(destination_totals[game][1]) * origin_totals[game][0] / destination_totals[game][0]
        for game in shared
    )
    return origin_sum / origin_count, weighted_destination / origin_count


def _count(definition, **extra):
    return {"type": "int64", "unit": "count", "nullable": False, "definition": definition,
            "observation_rules": _PAIR_SCOPE, "source_evidence": _PAIR_EVIDENCE,
            "zero_rule": "No such opportunity or result occurred in this measured scope.", **extra}


def _signed_mean(unit, axis, evidence):
    return {"type": "float64", "unit": unit, "nullable": True,
            "definition": f"Mean signed {axis} stake change including exact unchanged comparisons.",
            "formula": f"Sum of signed {axis} stake changes divided by their available pair count.",
            "denominator": f"Pairs with {evidence}.",
            "observation_rules": _PAIR_SCOPE, "source_evidence": _PAIR_EVIDENCE,
            "null_rule": "No measured pairs or result outside finite non-underflowing Float64.",
            "zero_rule": "Available unrounded signed changes have an exact mean of zero."}


def _fraction(definition, numerator, denominator, evidence):
    return {"type": "float64", "unit": "fraction", "nullable": True, "definition": definition,
            "formula": numerator + " divided by " + denominator + ".",
            "numerator": numerator, "denominator": denominator, "source_evidence": evidence,
            "null_rule": "Null when the denominator is zero.",
            "zero_rule": "Zero with an observed denominator and no pair in the numerator.",
            "observation_rules": _PAIR_SCOPE, "group": "intrinsic",
            "relationship_to_other_families": (
                "F0 provides unordered stake summaries. Original F1 describes trigger-specific responses. "
                "F2 characterizes whole signals, F3 uses event tokens and F4 estimates latent states."
            )}


_OPPORTUNITIES = {
    "pairs": _count("Observed adjacent opportunities in this game-comparison category."),
    "increases": _count("Adjacent pairs with an exact native stake increase."),
    "decreases": _count("Adjacent pairs with an exact native stake decrease."),
    "unchanged": _count("Adjacent pairs with exactly equal native stakes."),
    "stake_unavailable": _count("Adjacent pairs with unavailable native stake endpoints."),
    "eur_available": _count("Adjacent pairs with stake endpoints and frozen EUR conversion."),
    "relative_available": _count("Adjacent pairs with stake endpoints and positive reference stake."),
    "mean_delta_eur": _signed_mean("EUR", "unrounded EUR", "stake endpoints and frozen EUR conversion"),
    "mean_relative_delta": _signed_mean("fraction", "relative", "stake endpoints and positive reference stake"),
}
_POLICY_RESULTS = {
    "both": "pass both thresholds",
    "absolute_only": "pass the EUR threshold and fail the observed relative threshold",
    "relative_only": "pass the relative threshold and fail the observed EUR threshold",
    "neither": "fail both observed thresholds",
    "unavailable": "have one or both axes unavailable",
}


def _threshold_coverage():
    fields = {}
    for policy, (absolute, relative) in THRESHOLDS.items():
        rule = f"Inclusive {policy} minima of EUR {float(absolute):g} and {float(relative):g} relative."
        prefix = f"cross_game_{policy}_"
        for status in _THRESHOLD_STATUSES:
            definition = f"Cross-game pairs that {_POLICY_RESULTS[status]}."
            fields[prefix + status] = _count(definition, comparison_rule=rule)
            for direction in ("increases", "decreases"):
                fields[prefix + status + "_" + direction] = _count(
                    f"{definition} Subset with observed stake {direction}.", comparison_rule=rule,
                )
        for axis in ("absolute", "relative"):
            fields[prefix + axis + "_pass"] = _count(
                f"Cross-game pairs passing the observed {axis} axis regardless of the other axis.",
                comparison_rule=rule,
            )
    return fields


_DIAGNOSTIC_FIELDS = {
    "no_predecessor": _count("First eligible round of each accepted gaming block without a predecessor."),
    **{f"{group}_{name}": spec | {"game_comparison": group}
       for group in ("same_game", "cross_game") for name, spec in _OPPORTUNITIES.items()},
    **_threshold_coverage(),
}
_PREDICTOR_FIELDS = {
    "same_game_change_fraction": _fraction(
        "Frequency of observed stake adjustment during uninterrupted play of the same game.",
        "Same-game pairs with a native increase or decrease",
        "all same-game pairs with available native stake endpoints",
        _PAIR_EVIDENCE,
    ) | {"game_comparison": "equal observed source game IDs"},
    **{
        f"cross_game_primary_{direction}_fraction": _fraction(
            f"Frequency of descriptive primary stake {direction}s observed at game switches.",
            f"Cross-game pairs with a native {direction} and passes at both primary thresholds",
            "all cross-game pairs with both EUR and relative comparisons available",
            _PAIR_EVIDENCE + " Positive reference stake and fixed EUR rate.",
        ) | {"game_comparison": "unequal observed source game IDs",
             "comparison_rule": "At least EUR 1 and relative magnitude at least 0.50, jointly and inclusively."}
        for direction in ("increase", "decrease")
    },
}
ADJACENT_COVERAGE = {
    f"{funding}_game_adjacent_{name}": spec | {"funding": funding}
    for funding in FUNDINGS for name, spec in _DIAGNOSTIC_FIELDS.items()
}
ADJACENT_FEATURES = {
    f"{funding}_game_adjacent_{name}": spec | {"funding": funding}
    for funding in FUNDINGS for name, spec in _PREDICTOR_FIELDS.items()
}


def _finite_mean(total, count):
    if not count:
        return None
    try:
        value = float(total / count)
    except OverflowError:
        return None
    return value if isfinite(value) and (value or not total) else None


@dataclass(slots=True)
class _AdjacentCounts:
    counts: Counter = field(default_factory=Counter)
    eur_sum: Fraction = _ZERO
    relative_sum: Fraction = _ZERO

    def unchanged(self, *, has_eur, has_relative):
        self.counts["pairs"] += 1
        self.counts["unchanged"] += 1
        self.counts["eur_available"] += has_eur
        self.counts["relative_available"] += has_relative

    def record(self, comparison):
        direction = _DIRECTIONS[comparison.direction]
        self.counts["pairs"] += 1
        self.counts[direction] += 1
        if comparison.delta_eur is not None:
            self.counts["eur_available"] += 1
            self.eur_sum += comparison.delta_eur
        if comparison.relative is not None:
            self.counts["relative_available"] += 1
            self.relative_sum += comparison.relative
        if comparison.same_game:
            return
        for policy in THRESHOLDS:
            absolute, relative = comparison.threshold_axes(policy)
            status = _threshold_status(absolute, relative)
            self.counts[f"{policy}_{status}"] += 1
            if comparison.direction in (-1, 1):
                self.counts[f"{policy}_{status}_{direction}"] += 1
            self.counts[f"{policy}_absolute_pass"] += bool(absolute)
            self.counts[f"{policy}_relative_pass"] += bool(relative)

    def summary(self, prefix, fields):
        values = {prefix + name: self.counts[name] for name in fields}
        values[prefix + "mean_delta_eur"] = _finite_mean(self.eur_sum, self.counts["eur_available"])
        values[prefix + "mean_relative_delta"] = _finite_mean(self.relative_sum, self.counts["relative_available"])
        return values


def adjacent_summary(session, games, rate):
    """Describe observed stake opportunities and return the game-switch endpoints."""
    coefficient = None if rate is None else Fraction(rate)
    if coefficient is not None and coefficient <= 0:
        raise ValueError("Frozen FX rate must be positive")
    same = {funding: _AdjacentCounts() for funding in FUNDINGS}
    cross = {funding: _AdjacentCounts() for funding in FUNDINGS}
    starts = Counter()
    switches = []
    for block in session.blocks:
        funding = block[0].funding
        starts[funding] += 1
        for left, right in pairwise(block):
            same_game = games[left.position] == games[right.position]
            if same_game and left.stake is not None and left.stake == right.stake:
                same[funding].unchanged(has_eur=coefficient is not None, has_relative=left.stake > 0)
                continue
            comparison = compare_stakes(left.stake, right.stake, coefficient, same_game=same_game)
            if same_game:
                same[funding].record(comparison)
            else:
                cross[funding].record(comparison)
                switches.append((left, right, comparison))

    values = {}
    for funding in FUNDINGS:
        prefix = f"{funding}_game_adjacent_"
        within, between = same[funding], cross[funding]
        cross_fields = [name.removeprefix("cross_game_") for name in _DIAGNOSTIC_FIELDS
                        if name.startswith("cross_game_")]
        values.update(within.summary(prefix + "same_game_", _OPPORTUNITIES))
        values.update(between.summary(prefix + "cross_game_", cross_fields))
        values[prefix + "no_predecessor"] = starts[funding]
        comparable_same = within.counts["pairs"] - within.counts["stake_unavailable"]
        changed_same = within.counts["increases"] + within.counts["decreases"]
        values[prefix + "same_game_change_fraction"] = changed_same / comparable_same if comparable_same else None
        evaluable = between.counts["pairs"] - between.counts["primary_unavailable"]
        for direction in ("increase", "decrease"):
            count = between.counts[f"primary_both_{direction}s"]
            values[prefix + f"cross_game_primary_{direction}_fraction"] = count / evaluable if evaluable else None
    return values, tuple(switches)
