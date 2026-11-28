"""Adapt the verified F3 event items to accepted common activity sessions."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from ..eda.coverage import PlayerView
from ..eda.sessions import _elapsed_nanoseconds
from .f2_session_signals import FUNDINGS, Round, iter_blocks
from .f3_v2_tokens import Token, _EPOCH, _round_items
from .sequential_patterns import _FINANCIAL_TOKENS, _ROUND_TOKENS


STAKE_THRESHOLDS = {
    "primary": (Decimal("1.00"), Decimal("0.50")),
    "sensitivity": (Decimal("0.20"), Decimal("0.25")),
}
MODIFIERS = (
    "STAKE_INCREASE", "STAKE_DECREASE", "STAKE_STABLE", "WIN_SIGNIFICANT",
    "PACE_FASTER", "PACE_SLOWER", "PACE_TIE", "GAME_SWITCH",
)
# A positive current gap establishes the absence of a tie even when the
# preceding gap needed for a pace ratio is unavailable.
MODIFIER_DOMAINS = {
    modifier: modifier if modifier == "PACE_TIE" else modifier.partition("_")[0]
    for modifier in MODIFIERS
}
FINANCE_STATUS_FIELDS = (
    "financial_events_missing_amount", "financial_events_zero_amount",
    "financial_events_ambiguous_amount",
)
_FINANCE_BASES = tuple(base for options in _FINANCIAL_TOKENS.values() for base in options if base)
_PAIR_FIELDS = (
    "adjacent_pairs", "game_changes", "same_game_pairs", "game_comparison_unavailable",
    "same_game_stake_changes", "game_change_stake_changes", "same_game_zero_preceding_stake",
    "game_change_zero_preceding_stake",
)
_CROSS_GAME_FIELDS = (
    "qualifying_increase", "qualifying_decrease", "below_threshold_change",
    "below_threshold_increase", "below_threshold_decrease", "unchanged_native_stake",
    "unavailable_monetary_comparison",
)
_CROSS_GAME_KEYS = tuple(f"cross_game/{policy}/{field}" for policy in STAKE_THRESHOLDS
                         for field in _CROSS_GAME_FIELDS)
DIAGNOSTIC_FIELDS = (
    "source_events_in_envelope", "retained_events", "eligible_rounds", "retained_financial_events",
    "leading_financial_events", "trailing_financial_events", "financial_only_sessions",
    "financial_only_retained_events", "gaming_blocks", "gaming_inactivity_boundaries",
    "continuity_segments", "continuity_segments_with_tokens", "steady_pace_rounds",
    *FINANCE_STATUS_FIELDS,
    *(f"token/{base}" for base in sorted((*_ROUND_TOKENS.values(), *_FINANCE_BASES))),
    *_PAIR_FIELDS,
    *(f"{field}/{funding}" for field in _PAIR_FIELDS for funding in FUNDINGS),
    *(f"modifier/{policy}/{modifier}" for policy in STAKE_THRESHOLDS for modifier in MODIFIERS),
    *(f"unavailable/{policy}/{domain}" for policy in STAKE_THRESHOLDS
      for domain in sorted(set(MODIFIER_DOMAINS.values()))),
    *_CROSS_GAME_KEYS,
    *(f"{key}/{funding}" for key in _CROSS_GAME_KEYS for funding in FUNDINGS),
)


@dataclass(frozen=True, slots=True)
class SessionTokens:
    """Parallel sequences share identical event positions and fragment boundaries."""

    primary: tuple[tuple[Token, ...], ...]
    sensitivity: tuple[tuple[Token, ...], ...]
    diagnostics: dict[str, int]


def _bump_pair(diagnostics, name, funding):
    diagnostics[name] += 1
    diagnostics[f"{name}/{funding}"] += 1


def _financial_base(kind, amount, payout, diagnostics):
    options = _FINANCIAL_TOKENS.get(kind)
    if options is None:
        return None
    value = payout if kind == "FreeRound" else amount
    if value is None:
        diagnostics["financial_events_missing_amount"] += 1
    elif value == 0:
        diagnostics["financial_events_zero_amount"] += 1
    else:
        base = options[0] if value > 0 else options[1]
        if base is None:
            diagnostics["financial_events_ambiguous_amount"] += 1
        return base
    return None


def _cross_game_change(stake, preceding, rate, thresholds, funding, diagnostics):
    # The source account has one currency. Scaling the exact native difference
    # yields the same absolute EUR change as subtracting two unrounded exports.
    if preceding <= 0 or rate is None:
        for policy in thresholds:
            _bump_pair(diagnostics, f"cross_game/{policy}/unavailable_monetary_comparison", funding)
        return {policy: ((), ("STAKE",)) for policy in thresholds}

    previous = Fraction(preceding)
    change = Fraction(stake) - previous
    absolute_eur = abs(change) * rate
    relative = abs(change) / previous
    result = {}
    for policy, (min_eur, min_relative) in thresholds.items():
        direction = "increase" if change > 0 else "decrease"
        if absolute_eur >= min_eur and relative >= min_relative:
            status = f"qualifying_{direction}"
            result[policy] = ((f"STAKE_{direction.upper()}",), ())
        else:
            status = f"below_threshold_{direction}" if change else "unchanged_native_stake"
            if change:
                _bump_pair(diagnostics, f"cross_game/{policy}/below_threshold_change", funding)
            result[policy] = ((), ())
        _bump_pair(diagnostics, f"cross_game/{policy}/{status}", funding)
    return result


def _round_tokens(
    round_: Round, within_block: Round | None, funding, source_position, gap, preceding_gap,
    rate, thresholds, diagnostics,
):
    switched = within_block is not None and round_.game_id != within_block.game_id
    if within_block is None:
        _bump_pair(diagnostics, "game_comparison_unavailable", funding)
    else:
        _bump_pair(diagnostics, "adjacent_pairs", funding)
        _bump_pair(diagnostics, "game_changes" if switched else "same_game_pairs", funding)
        group = "game_change" if switched else "same_game"
        if round_.stake != within_block.stake:
            _bump_pair(diagnostics, f"{group}_stake_changes", funding)
        if within_block.stake == 0:
            _bump_pair(diagnostics, f"{group}_zero_preceding_stake", funding)

    preceding_stake = None if within_block is None or switched else within_block.stake
    items, unknown = _round_items(round_.stake, round_.payout, preceding_stake, gap, preceding_gap)
    if "PACE_STEADY" in items:
        diagnostics["steady_pace_rounds"] += 1
        items = tuple(item for item in items if item != "PACE_STEADY")
    if gap is None:
        unknown += ("PACE_TIE",)
    if within_block is None:
        unknown += ("GAME",)
    if switched:
        items += ("GAME_SWITCH",)
        unknown = tuple(domain for domain in unknown if domain != "STAKE")
        changes = _cross_game_change(round_.stake, within_block.stake, rate, thresholds, funding, diagnostics)

    stake, payout = round_.stake, round_.payout
    outcome = "LOSS" if payout < stake else "WIN" if payout > stake else "BREAKEVEN"
    base = _ROUND_TOKENS[outcome, funding]
    tokens = {}
    for policy in thresholds:
        change_items, change_unknown = changes[policy] if switched else ((), ())
        policy_items, policy_unknown = items + change_items, unknown + change_unknown
        for item in policy_items:
            diagnostics[f"modifier/{policy}/{item}"] += 1
        for domain in policy_unknown:
            diagnostics[f"unavailable/{policy}/{domain}"] += 1
        tokens[policy] = Token(base, round_.timestamp_ns, source_position, policy_items, policy_unknown)
    primary, sensitivity = tokens["primary"], tokens["sensitivity"]
    return primary, primary if primary == sensitivity else sensitivity


def _outside_finance(events, sessions, diagnostics):
    """Count excluded finance coverage only, without exporting a context sequence."""
    start = 0
    columns = ["event_type", "amount", "win_amount"]
    for session in (*sessions, {"first_event_position": len(events), "last_event_position": len(events)}):
        stop = session["first_event_position"]
        for kind, amount, payout in events.iloc[start:stop][columns].itertuples(index=False, name=None):
            if base := _financial_base(kind, amount, payout, diagnostics):
                diagnostics[f"excluded_candidate/{base}"] += 1
                diagnostics["excluded_eligible_financial_events"] += 1
        start = session["last_event_position"] + 1


def tokenize_account(
    view: PlayerView, sessions: Sequence[Mapping], blocks: Sequence[Mapping], rate: Decimal | None,
    *, outside_diagnostics: Counter | None = None,
) -> dict[str, SessionTokens]:
    """Tokenize accepted envelopes while resetting round prerequisites at their own boundaries."""
    events = view.events
    if not events.empty and "_source_record" not in events:
        raise ValueError("Session F3 requires physical source record positions")
    if rate is not None and (not isinstance(rate, Decimal) or not rate.is_finite() or rate <= 0):
        raise ValueError("Session F3 requires a positive finite frozen EUR coefficient")
    fx = Fraction(rate) if rate is not None else None
    thresholds = {
        policy: tuple(Fraction(value) for value in pair) for policy, pair in STAKE_THRESHOLDS.items()
    }
    by_session = defaultdict(list)
    for block, rounds in iter_blocks(view, sessions, blocks):
        by_session[block["session_id"]].append((block, rounds))

    result = {}
    if outside_diagnostics is not None:
        _outside_finance(events, sessions, outside_diagnostics)
    if not sessions:
        return result

    kinds, amounts, payouts, times, segments, source_positions = (events[name].tolist() for name in (
        "event_type", "amount", "win_amount", "timestamp", "_segment", "_source_record",
    ))
    for session in sessions:
        session_id = session["session_id"]
        session_blocks = by_session[session_id]
        round_positions = {
            current.position: (current, rounds[i - 1] if i else None, block["funding_source"],
                               int(block["gaming_gap_minutes"] * 60 * 1_000_000_000))
            for block, rounds in session_blocks for i, current in enumerate(rounds)
        }
        first_round = next(iter(round_positions), None)
        last_round = next(reversed(round_positions), None)
        first = session["first_event_position"]
        last = session["last_event_position"]
        diagnostics = Counter(dict.fromkeys(DIAGNOSTIC_FIELDS, 0))
        diagnostics.update(
            source_events_in_envelope=last - first + 1, eligible_rounds=len(round_positions),
            financial_only_sessions=int(session["financial_only"]), gaming_blocks=len(session_blocks),
        )

        fragments = {"primary": [], "sensitivity": []}
        primary, sensitivity = [], []
        segment = previous_round = prior_gap = None
        for position in range(first, last + 1):
            if segments[position] != segment:
                diagnostics["continuity_segments"] += 1
                segment = segments[position]
                previous_round = prior_gap = None
                if primary:
                    fragments["primary"].append(tuple(primary))
                    fragments["sensitivity"].append(tuple(sensitivity))
                    primary, sensitivity = [], []

            if position in round_positions:
                current, within_block, funding, gaming_limit = round_positions[position]
                gap = current.timestamp_ns - previous_round.timestamp_ns if previous_round is not None else None
                if gap is not None and gap > gaming_limit:
                    diagnostics["gaming_inactivity_boundaries"] += 1
                    gap = prior_gap = None
                token_p, token_s = _round_tokens(
                    current, within_block, funding, source_positions[position], gap, prior_gap,
                    fx, thresholds, diagnostics,
                )
                previous_round, prior_gap = current, gap
            else:
                financial_base = _financial_base(kinds[position], amounts[position], payouts[position], diagnostics)
                if not financial_base:
                    continue
                diagnostics["retained_financial_events"] += 1
                if first_round is None:
                    diagnostics["financial_only_retained_events"] += 1
                elif position < first_round:
                    diagnostics["leading_financial_events"] += 1
                elif position > last_round:
                    diagnostics["trailing_financial_events"] += 1
                token_p = token_s = Token(
                    financial_base, _elapsed_nanoseconds(_EPOCH, times[position]), source_positions[position],
                )
            primary.append(token_p)
            sensitivity.append(token_s)
            diagnostics[f"token/{token_p.base}"] += 1
            diagnostics["retained_events"] += 1

        if primary:
            fragments["primary"].append(tuple(primary))
            fragments["sensitivity"].append(tuple(sensitivity))
        diagnostics["continuity_segments_with_tokens"] = len(fragments["primary"])
        result[session_id] = SessionTokens(
            tuple(fragments["primary"]), tuple(fragments["sensitivity"]), dict(diagnostics),
        )
    return result
