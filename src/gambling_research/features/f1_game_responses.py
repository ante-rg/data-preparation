"""Game-aware supplements to the accepted F1 trigger and financial scopes."""

from bisect import bisect_right
from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction
from math import fsum, isclose, isfinite

from .f1_financial import _NAMES
from .f1_game_pairs import compare_stakes, game_totals, matched_game_means
from .f1_inputs import FUNDINGS
from .f1_state_core import _FundingTotals, _native_context, _observe_loss_runs
from .f1_transition import _blank_diagnostics, _checked_terminal, _scan_prefix, _TERMINAL_KNOWN_NEGATIVE


_TRIGGER_KINDS = ("loss", "win")
_DIRECTIONS = {-1: "decrease", 0: "unchanged", 1: "increase"}
_SCALES = {"eur": "EUR", "relative": "fraction"}
_RULES = ("primary", "sensitivity")
_RULE_STATUSES = ("both", "absolute_only", "relative_only", "neither", "unavailable")
_RESPONSE_SCOPE = "Eligible rounds in one accepted gaming block of the measured activity session."
_FINANCIAL_SCOPES = {
    "within": "Accepted in-session losing prefix and subsequent first round in the same gaming block for stake comparisons.",
    "cross": "Accepted terminal losing prefix and first compatible destination round of the measured adjacent link, with matching funding for stake comparisons.",
}
_GAME_COMPARISON = "Exact observed game identity resolved at the common eligible source-round position."


def _field(formula, unit, physical, denominator, *, nullable=True):
    return {
        "type": physical, "nullable": nullable, "unit": unit, "definition": formula,
        "formula": formula, "denominator": denominator,
        "null_rule": (
            "Null when the denominator is unavailable or the result is not representable as finite binary64."
            if nullable else "Always counted in the measured scope."
        ),
        "zero_rule": (
            "The published mean is zero."
            if physical == "float64" else "No qualifying observation in the measured scope."
        ),
    }


def _count(formula, *, nullable=False):
    return _field(formula, "count", "int64", "None (count).", nullable=nullable)


def _mean_fields(name, formula, unit):
    return {
        f"{name}_count": _count(f"Number of observations with the required inputs for {name}."),
        f"{name}_mean": _field(formula, unit, "float64", f"{name}_count"),
    }


def _change_fields(name, measurement):
    fields = {}
    for scale, unit in _SCALES.items():
        prefix = f"{name}_{scale}"
        formula = (
            f"Mean signed difference of destination and origin stake estimates in frozen unrounded nominal EUR. {measurement}"
            if scale == "eur" else
            f"Mean signed difference of destination and origin stake estimates divided by the positive origin stake estimate. {measurement}"
        )
        fields.update(_mean_fields(prefix, formula, unit))
        for direction in _DIRECTIONS.values():
            fields[f"{prefix}_{direction}"] = _count(
                f"Number of comparisons with an observed {direction} on this scale. {measurement}"
            )
    return fields


def _paired_fields(name, measurement):
    fields = {}
    for scale, unit in _SCALES.items():
        key = f"{name}_{scale}"
        fields[f"{key}_count"] = _count(f"Comparisons where both estimates exist. {measurement}")
        for metric, formula in {
            "unrestricted": "Mean of the unrestricted changes on the matched comparison population.",
            "controlled": "Mean of the game-controlled changes on the matched comparison population.",
            "difference": "Mean signed game-controlled change minus unrestricted change on matched comparisons.",
            "magnitude_difference": "Mean absolute game-controlled change minus absolute unrestricted change on matched comparisons.",
        }.items():
            fields[f"{key}_{metric}_mean"] = _field(f"{formula} {measurement}", unit, "float64", f"{key}_count")
        fields[f"{key}_same_sign"] = _count("Comparisons with identical signs, including both exact zeros.")
        fields[f"{key}_opposite_sign"] = _count("Comparisons with opposite nonzero signs.")
    return fields


def _trigger_specs():
    fields = {"triggers": _count("Accepted exact loss or significant-win triggers, with positive trigger stakes.")}
    for scope, definition in {
        "unrestricted": "Use every following round up to the horizon in the trigger's common block.",
        "strict": "Use only the contiguous game run containing the trigger, stopping by the original horizon and common block boundary.",
    }.items():
        for completeness, rounds in {
            "complete": "the configured number of following rounds",
            "partial": "a positive number of following rounds below the configured horizon",
            "zero": "zero following rounds",
        }.items():
            fields[f"{scope}_{completeness}"] = _count(f"Triggers with {rounds}. {definition}")
            if completeness != "zero":
                fields.update(_change_fields(
                    f"{scope}_{completeness}",
                    f"Compare the following window's mean stake with the trigger stake. {definition}",
                ))
        name = f"{scope}_prepost"
        fields[f"{name}_windows"] = _count(
            f"Triggers with the full preceding and following horizon. {definition}"
        )
        fields[f"{name}_positive_denominator"] = _count("Complete paired windows with positive pre-window mean stake.")
        fields.update(_change_fields(
            name, f"Compare the following window's mean stake with the preceding window's mean stake. {definition}"
        ))
    fields.update({
        "post_with_switch": _count("Original trigger-to-follow-up windows containing an observed game switch."),
        "post_following_rounds": _count("Total following rounds across original trigger response windows."),
        "post_following_rounds_in_trigger_game": _count("Following rounds whose observed game equals the trigger game."),
        "prepost_with_switch": _count("Complete original pre/trigger/post windows containing an observed game switch."),
        "prepost_equal_composition": _count("Complete original pre/post windows with identical exact game round proportions."),
        "matched_prepost_windows": _count("Complete original pre/post windows with at least one shared observed game."),
        "matched_prepost_no_shared_games": _count("Complete original pre/post windows with no shared observed game."),
        "matched_prepost_positive_denominator": _count("Shared-game windows with a strictly positive weighted pre-window mean stake."),
    })
    for name, formula, unit in (
        ("post_distinct_games", "Mean distinct observed games in the trigger and available original following rounds.", "games"),
        ("post_switches", "Mean game switches over successive rounds from the trigger through original follow-up.", "switches"),
        ("post_trigger_game_share", "Mean share of original following rounds in the trigger game across triggers with follow-up.", "fraction"),
        ("prepost_distinct_games", "Mean distinct observed games in complete original pre/trigger/post windows.", "games"),
        ("prepost_switches", "Mean observed game switches in complete original pre/trigger/post windows.", "switches"),
        ("prepost_shared_games", "Mean number of shared games in complete original pre/post windows.", "games"),
        ("prepost_shared_pre_share", "Mean preceding rounds in shared games divided by the preceding horizon.", "fraction"),
        ("prepost_shared_post_share", "Mean following rounds in shared games divided by the following horizon.", "fraction"),
    ):
        fields.update(_mean_fields(name, formula, unit))
    fields.update(_change_fields(
        "matched_prepost",
        "Use the same pre-window game-round weights over shared games on both sides of a complete paired window.",
    ))
    fields.update(_change_fields(
        "shared_game",
        "Compare the game-specific post mean with that game's pre mean. Each shared game within a paired window contributes separately.",
    ))
    fields.update(_paired_fields(
        "strict_followup_vs_unrestricted",
        "Compare trigger-to-following mean changes where both original and strict responses are available. Includes complete and positive partial follow-up.",
    ))
    fields.update(_paired_fields(
        "strict_partial_vs_unrestricted",
        "Compare original and strict trigger-to-following mean changes on the strict positive partial response population.",
    ))
    fields.update(_paired_fields(
        "matched_prepost_vs_unrestricted",
        "Compare changes of the same complete pre/post windows where both original and shared-game estimates are available.",
    ))
    return fields


def _financial_specs(scope):
    nullable = scope == "cross"
    fields = {
        "association_count": _count("Financial events associated with accepted losing evidence.", nullable=nullable),
        "followup_count": _count(
            "Associated events followed by the first subsequent round with accepted continuity.", nullable=nullable
        ),
        "endpoint_count": _count(
            "Associated events with an originally scoped comparable stake endpoint pair.", nullable=nullable
        ),
        "same_game_count": _count("Comparable endpoints with identical observed games.", nullable=nullable),
        "different_game_count": _count("Comparable endpoints with different observed games.", nullable=nullable),
    }
    for name, definition in {
        "stake": "Compare accepted stake endpoints of all eligible associated events.",
        "same_game": "Compare accepted stake endpoints of associated events with identical game identity.",
        "different_game": "Compare accepted stake endpoints of associated events with different game identity.",
    }.items():
        fields.update(_change_fields(name, definition))
    for policy in _RULES:
        for direction in _DIRECTIONS.values():
            for status in _RULE_STATUSES:
                name = f"{policy}_{direction}_{status}"
                fields[name] = _count(f"Different-game {direction} comparisons classified as {status} by the {policy} rule.")
            for axis in ("absolute", "relative"):
                for result in ("pass", "available"):
                    name = f"{policy}_{direction}_{axis}_{result}"
                    fields[name] = _count(f"Different-game {direction} comparisons with {result} for the {policy} {axis} criterion.")
    if nullable:
        for field in fields.values():
            field["nullable"] = True
            field["null_rule"] = "Null without an applicable accepted association scope or when the required estimate is unavailable."
    return fields


def _scoped_fields(funding, prefix, fields, scope, role):
    return {
        f"{funding}_game_{prefix}_{name}": spec | {
            "funding": funding,
            "denominator": (
                f"{funding}_game_{prefix}_{spec['denominator']}"
                if spec["denominator"].endswith("_count") else spec["denominator"]
            ),
            "observation_rules": scope,
            "game_comparison": _GAME_COMPARISON,
            "required_source_evidence": "Accepted round stake and observed game, source-order boundaries and associations, and frozen FX for EUR.",
            "context": role,
        }
        for name, spec in fields.items()
    }


_TRIGGERS = _trigger_specs()
_PROMOTED = {"strict_complete_relative_mean", "matched_prepost_relative_mean"}
STATE_RESPONSE_FEATURES = {
    name: spec | {
        "behavioral_interpretation": spec["definition"],
        "family_relationship": (
            "Game-conditioned counterpart of the original F1 trigger-response change. Uses the accepted block index with F0–F4 and summarizes an explicit trigger response."
        ),
        "candidate_status": "promoted",
    }
    for funding in FUNDINGS
    for kind in _TRIGGER_KINDS
    for name, spec in _scoped_fields(
        funding, kind, {name: _TRIGGERS[name] for name in sorted(_PROMOTED)}, _RESPONSE_SCOPE, "intrinsic"
    ).items()
}
STATE_RESPONSE_COVERAGE = {
    name: spec
    for funding in FUNDINGS
    for kind in _TRIGGER_KINDS
    for name, spec in _scoped_fields(
        funding, kind, {name: spec for name, spec in _TRIGGERS.items() if name not in _PROMOTED},
        _RESPONSE_SCOPE, "diagnostic"
    ).items()
}
_FINANCIAL = {scope: _financial_specs(scope) for scope in _FINANCIAL_SCOPES}
_FINANCIAL_COVERAGE = {
    scope: {
        name: spec
        for funding in FUNDINGS
        for kind in _NAMES
        for name, spec in _scoped_fields(
            funding, f"{scope}_{kind}", _FINANCIAL[scope], rules,
            "direct-link diagnostic" if scope == "cross" else "intrinsic diagnostic",
        ).items()
    }
    for scope, rules in _FINANCIAL_SCOPES.items()
}
STATE_RESPONSE_COVERAGE.update(_FINANCIAL_COVERAGE["within"])
LINK_FINANCIAL_COVERAGE = _FINANCIAL_COVERAGE["cross"]


def _float(exact):
    try:
        result = float(exact)
    except OverflowError:
        return None
    if isfinite(result) and (result or not exact):
        return result
    return None


def _sign(value):
    return int(value > 0) - int(value < 0)


class _Summary:
    """Count available inputs and aggregate exact EUR values before export."""

    def __init__(self):
        self.counts = Counter()
        self.values = defaultdict(list)
        self.money = defaultdict(int)
        self.invalid = set()

    def measure(self, name, value, *, money=False, count=True):
        if value is None:
            return
        if count:
            self.counts[f"{name}_count"] += 1
        if not value:
            return
        if money:
            self.money[name] += value
        else:
            approximate = _float(value)
            if approximate is None:
                self.invalid.add(name)
            else:
                self.values[name].append(approximate)

    def mean(self, name, count):
        if not count or name in self.invalid:
            return None
        if name in self.money:
            return _float(Fraction(self.money[name], count))
        values = self.values.get(name, ())
        try:
            return fsum(values) / count
        except OverflowError:
            return fsum(value / count for value in values)

    def change(self, name, values):
        for (scale, value) in zip(_SCALES, values, strict=True):
            if value is None:
                continue
            key = f"{name}_{scale}"
            self.counts[f"{key}_{_DIRECTIONS[_sign(value)]}"] += 1
            self.measure(key, value, money=scale == "eur")

    def paired(self, name, unrestricted, controlled):
        for scale, before, after in zip(_SCALES, unrestricted, controlled, strict=True):
            if before is None or after is None:
                continue
            key = f"{name}_{scale}"
            self.counts[f"{key}_count"] += 1
            if _sign(before) == _sign(after):
                self.counts[f"{key}_same_sign"] += 1
            elif before and after:
                self.counts[f"{key}_opposite_sign"] += 1
            for metric, value in (
                ("unrestricted", before), ("controlled", after), ("difference", after - before),
                ("magnitude_difference", abs(after) - abs(before)),
            ):
                self.measure(f"{key}_{metric}", value, money=scale == "eur", count=False)

    def row(self, prefix, specs):
        row = {}
        for name, spec in specs.items():
            value = self.counts[name]
            if spec["type"] == "float64":
                value = self.mean(name.removesuffix("_mean"), self.counts[spec["denominator"]])
            row[f"{prefix}_{name}"] = value
        return row


def _difference(native_delta, baseline, rate, *, divisor=1):
    """Return exact EUR and baseline-relative change from native sums or means."""
    if not native_delta:
        return (0 if rate is not None else None, 0 if baseline > 0 else None)
    difference = Fraction(native_delta)
    return (
        difference * rate / divisor if rate is not None else None,
        difference / Fraction(baseline) if baseline > 0 else None,
    )


def _run_boundaries(games):
    starts, ends, switches = [], [len(games)] * len(games), [0]
    start = 0
    for index, game in enumerate(games):
        switched = index > 0 and game != games[index - 1]
        if switched:
            ends[start:index] = [index] * (index - start)
            start = index
        starts.append(start)
        switches.append(switches[-1] + switched)
    return starts, ends, switches


def _observe_paired(block, index, horizon, prefix, start, end, switches, game_ids, games, rate, summary):
    baseline = prefix[index] - prefix[index - horizon]
    following = prefix[index + horizon + 1] - prefix[index + 1]
    unrestricted = _difference(following - baseline, baseline, rate, divisor=horizon)
    summary.counts["unrestricted_prepost_windows"] += 1
    summary.counts["unrestricted_prepost_positive_denominator"] += int(baseline > 0)
    summary.change("unrestricted_prepost", unrestricted)
    switch_count = switches[index + horizon + 1] - switches[index - horizon + 1]
    summary.measure("prepost_switches", switch_count)
    summary.counts["prepost_with_switch"] += int(switch_count > 0)
    if not switch_count:
        summary.counts["strict_prepost_windows"] += 1
        summary.counts["strict_prepost_positive_denominator"] += int(baseline > 0)
        summary.change("strict_prepost", unrestricted)
        summary.measure("prepost_distinct_games", 1)
        summary.counts["prepost_equal_composition"] += 1
        summary.measure("prepost_shared_games", 1)
        summary.measure("prepost_shared_pre_share", 1)
        summary.measure("prepost_shared_post_share", 1)
        summary.change("shared_game", unrestricted)
        matched = unrestricted
    else:
        if start <= index - horizon and index + horizon < end:
            raise ValueError("Game run and switch index disagree")
        pre = game_totals(block[index - horizon:index], games)
        post = game_totals(block[index + 1:index + horizon + 1], games)
        shared = pre.keys() & post.keys()
        summary.measure("prepost_distinct_games", len(pre.keys() | post.keys() | {game_ids[index]}))
        summary.counts["prepost_equal_composition"] += int(
            pre.keys() == post.keys() and all(pre[game][0] == post[game][0] for game in shared)
        )
        summary.measure("prepost_shared_games", len(shared))
        summary.measure("prepost_shared_pre_share", Fraction(sum(pre[game][0] for game in shared), horizon))
        summary.measure("prepost_shared_post_share", Fraction(sum(post[game][0] for game in shared), horizon))
        if not shared:
            summary.counts["matched_prepost_no_shared_games"] += 1
            return
        for game in sorted(shared):
            pre_count, pre_stakes = pre[game]
            post_count, post_stakes = post[game]
            first, last = Fraction(pre_stakes, pre_count), Fraction(post_stakes, post_count)
            summary.change("shared_game", _difference(last - first, first, rate))
        left, right = matched_game_means(pre, post)
        matched = _difference(right - left, left, rate)
    summary.counts["matched_prepost_windows"] += 1
    summary.counts["matched_prepost_positive_denominator"] += int(matched[1] is not None)
    summary.change("matched_prepost", matched)
    summary.paired("matched_prepost_vs_unrestricted", unrestricted, matched)


def _observe_trigger_groups(session, games, horizon, win_multiple, rate, summaries):
    for block in session.blocks:
        funding = block[0].funding
        components = {kind: summaries[funding, kind] for kind in _TRIGGER_KINDS}
        game_ids = [games[round_.position] for round_ in block]
        starts, ends, switches = _run_boundaries(game_ids)
        prefix = [Decimal(0)]
        for round_ in block:
            prefix.append(prefix[-1] + round_.stake)

        for index, trigger in enumerate(block):
            stake = trigger.stake
            if stake <= 0:
                continue
            if trigger.payout < stake:
                summary = components["loss"]
            elif trigger.payout >= stake * win_multiple:
                summary = components["win"]
            else:
                continue
            summary.counts["triggers"] += 1
            last = min(index + horizon, len(block) - 1)
            strict_last = min(last, ends[index] - 1)
            n, strict_n = last - index, strict_last - index
            switch_count = switches[last + 1] - switches[index + 1]
            summary.counts["post_with_switch"] += int(switch_count > 0)
            summary.measure("post_switches", switch_count)
            if switch_count:
                composition = Counter(game_ids[index:last + 1])
                distinct, same = len(composition), composition[game_ids[index]] - 1
            else:
                distinct, same = 1, n
            summary.measure("post_distinct_games", distinct)
            summary.counts["post_following_rounds"] += n
            summary.counts["post_following_rounds_in_trigger_game"] += same
            if n:
                summary.measure("post_trigger_game_share", same / n)

            changes = {}
            for scope, count in (("unrestricted", n), ("strict", strict_n)):
                category = "complete" if count == horizon else "partial" if count else "zero"
                name = f"{scope}_{category}"
                summary.counts[name] += 1
                if not count:
                    continue
                if scope == "strict" and count == n:
                    change = changes["unrestricted"]
                else:
                    following_sum = prefix[index + count + 1] - prefix[index + 1]
                    reference_sum = stake * count
                    change = _difference(following_sum - reference_sum, reference_sum, rate, divisor=count)
                changes[scope] = change
                summary.change(name, change)
            if strict_n:
                summary.paired("strict_followup_vs_unrestricted", changes["unrestricted"], changes["strict"])
                if strict_n < horizon:
                    summary.paired("strict_partial_vs_unrestricted", changes["unrestricted"], changes["strict"])
            if n == horizon and index >= horizon:
                _observe_paired(block, index, horizon, prefix, starts[index], ends[index], switches, game_ids,
                                games, rate, summary)


def _require_parity(name, actual, reference):
    matched = actual == reference
    if type(actual) is float and type(reference) is float:
        matched = isclose(actual, reference, rel_tol=2e-15, abs_tol=1e-15)
    if not matched:
        raise ValueError(f"Game-aware F1 differs from accepted original evidence for {name}")


def _check_trigger_parity(summary, funding, kind, original, original_coverage):
    prefix = f"{funding}_{kind}_"
    for field, value in {
        "triggers": summary.counts["triggers"],
        "complete": summary.counts["unrestricted_complete"],
        "truncated": summary.counts["unrestricted_partial"] + summary.counts["unrestricted_zero"],
        "truncated_observed": summary.counts["unrestricted_partial"],
        "zero_followup": summary.counts["unrestricted_zero"],
        "prepost_pairs": summary.counts["unrestricted_prepost_positive_denominator"],
    }.items():
        _require_parity(prefix + field, value, original[prefix + field])
    for reference, measured in (
        ("mean_stake_change_complete", "unrestricted_complete_relative"),
        ("mean_stake_change_truncated", "unrestricted_partial_relative"),
        ("mean_prepost_stake_change", "unrestricted_prepost_relative"),
    ):
        _require_parity(
            prefix + reference, summary.mean(measured, summary.counts[f"{measured}_count"]), original[prefix + reference]
        )
    _require_parity(
        prefix + "paired_zero_pre_stake",
        summary.counts["unrestricted_prepost_windows"] - summary.counts["unrestricted_prepost_positive_denominator"],
        original_coverage[prefix + "paired_zero_pre_stake"],
    )


def _financial_pair(summary, kind, origin, destination, games, rate, cross_pairs):
    summary.counts["endpoint_count"] += 1
    same = games[origin.position] == games[destination.position]
    category = "same_game" if same else "different_game"
    summary.counts[f"{category}_count"] += 1
    comparison = compare_stakes(origin.stake, destination.stake, rate, same_game=same)
    change = comparison.delta_eur, comparison.relative
    summary.change("stake", change)
    summary.change(category, change)
    if not same:
        cross_pairs.append((kind, origin, destination, comparison))
        for policy in _RULES:
            prefix = f"{policy}_{_DIRECTIONS[comparison.direction]}"
            summary.counts[f"{prefix}_{comparison.threshold_status(policy)}"] += 1
            for axis, passed in zip(("absolute", "relative"), comparison.threshold_axes(policy), strict=True):
                summary.counts[f"{prefix}_{axis}_available"] += int(passed is not None)
                summary.counts[f"{prefix}_{axis}_pass"] += int(passed is True)


def _within_financial(session, rounds, financial, games, rate, original, original_coverage):
    groups = defaultdict(_Summary)
    positions = [round_.position for round_ in rounds] if financial else []
    source = {event.position: event for event in session.events}
    cross_pairs = []
    for position, prefix in financial.items():
        event = source[position]
        kind = "deposit" if event.is_deposit else "bonus_credit"
        last = prefix.last_round
        summary = groups[last.funding, kind]
        summary.counts["association_count"] += 1
        index = bisect_right(positions, position)
        following = rounds[index] if index < len(rounds) else None
        if following is None or following.segment != event.segment:
            continue
        summary.counts["followup_count"] += 1
        if last.block_id == following.block_id and last.stake > 0:
            _financial_pair(summary, kind, last, following, games, rate, cross_pairs)

    rows = {}
    for funding in FUNDINGS:
        for kind, (relation, count_field, *_) in _NAMES.items():
            summary = groups[funding, kind]
            accepted = {
                count_field: summary.counts["association_count"],
                f"{relation}_compatible_followup_count": summary.counts["followup_count"],
                f"{relation}_same_block_followup_count": summary.counts["endpoint_count"],
            }
            for name, value in accepted.items():
                _require_parity(f"{funding}_{name}", value, original[f"{funding}_{name}"])
            if kind == "deposit":
                _require_parity(
                    f"{funding}_deposit_after_loss_stake_change_pair_count", summary.counts["endpoint_count"],
                    original_coverage[f"{funding}_deposit_after_loss_stake_change_pair_count"],
                )
                _require_parity(
                    f"{funding}_mean_first_stake_change_after_deposit",
                    summary.mean("stake_relative", summary.counts["stake_relative_count"]),
                    original[f"{funding}_mean_first_stake_change_after_deposit"],
                )
            rows.update(summary.row(f"{funding}_game_within_{kind}", _FINANCIAL["within"]))
    return rows, cross_pairs


def describe_state_responses(session, games, *, fx, currency, horizon, win_multiple, original, original_coverage):
    """Add block-local trigger and within-session financial evidence to a control state."""
    if type(horizon) is not int or horizon < 1:
        raise ValueError("F1 response horizon must be a positive integer round count")
    if not isinstance(win_multiple, Decimal) or not win_multiple.is_finite() or win_multiple <= 0:
        raise ValueError("F1 significant-win threshold must be a positive finite Decimal")
    rounds = session.rounds
    rate = fx.convert(Decimal(1), currency).eur_amount
    rate = Fraction(rate) if rate is not None else None
    summaries = {(funding, kind): _Summary() for funding in FUNDINGS for kind in _TRIGGER_KINDS}
    with localcontext(_native_context(rounds, win_multiple)):
        financial, terminal = _observe_loss_runs(session, rounds, {funding: _FundingTotals() for funding in FUNDINGS})
        _observe_trigger_groups(session, games, horizon, win_multiple, rate, summaries)
    rows, cross_pairs = _within_financial(session, rounds, financial, games, rate, original, original_coverage)
    for (funding, kind), summary in summaries.items():
        _check_trigger_parity(summary, funding, kind, original, original_coverage)
        rows.update(summary.row(f"{funding}_game_{kind}", _TRIGGERS))
    return rows, terminal, cross_pairs


def describe_link_financial(origin, destination, terminal, context, games, *, fx, currency, original, original_coverage):
    """Add game-aware financial diagnostics on one accepted adjacent link."""
    diagnostics = _blank_diagnostics()
    _checked_terminal(terminal, origin)
    associations, searched, following = _scan_prefix(origin, destination, terminal, context, diagnostics)
    for field in ("relation_search_status", "relation_followup_status"):
        _require_parity(field, diagnostics[field], original_coverage[field])
    _require_parity("terminal_status", terminal.status, original_coverage["terminal_status"])
    _require_parity("terminal_funding", terminal.funding, original_coverage["terminal_funding"])

    rows = dict.fromkeys(LINK_FINANCIAL_COVERAGE)
    cross_pairs = []
    rate = fx.convert(Decimal(1), currency).eur_amount
    for funding in FUNDINGS:
        for kind in _NAMES:
            accepted_prefix = f"{funding}_cross_{kind}_after_loss_"
            prefix = f"{funding}_game_cross_{kind}"
            events = associations.get(kind, ()) if terminal.funding == funding else ()
            scope_known = terminal.funding == funding and (searched or terminal.status in _TERMINAL_KNOWN_NEGATIVE)
            count = len(events) if events or scope_known else None
            _require_parity(accepted_prefix + "count", count, original[accepted_prefix + "count"])
            rows[f"{prefix}_association_count"] = count
            _require_parity(accepted_prefix + "followup_count", (len(events) if following else 0) if events else None,
                            original[accepted_prefix + "followup_count"])
            if not events:
                continue
            summary = _Summary()
            summary.counts["association_count"] = len(events)
            if following is not None:
                summary.counts["followup_count"] = len(events)
                last = terminal.evidence.last_round
                if following.funding == funding and last.stake > 0:
                    for _ in events:
                        _financial_pair(summary, kind, last, following, games, rate, cross_pairs)
            _require_parity(
                accepted_prefix + "mean_first_stake_change",
                summary.mean("stake_relative", summary.counts["stake_relative_count"]),
                original[accepted_prefix + "mean_first_stake_change"],
            )
            _require_parity(f"{kind}_stake_change_pairs", summary.counts["endpoint_count"],
                            original_coverage[f"{kind}_stake_change_pairs"])
            rows.update(summary.row(prefix, _FINANCIAL["cross"]))
    return rows, cross_pairs
