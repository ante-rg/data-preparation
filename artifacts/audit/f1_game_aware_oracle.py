"""Independent scalar replay of the bounded game-aware F1 candidate."""

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from fractions import Fraction as Q
from hashlib import file_digest, sha256
import io
from itertools import pairwise
import json
from math import isclose
from pathlib import Path
from statistics import median
from time import monotonic
import tomllib

import pyarrow as pa
import pyarrow.parquet as pq

from audit.f0_session_oracle import (
    COMMON, COMMON_SHA, FX_PATH, FX_SHA, FUNDINGS, LOCK_SHA, RESTRICTED, ROOT, Source,
    checked_bytes, policy, read_json, require, sample_selected, verified_table,
)
from audit.f1_session_oracle import FAMILY, FAMILY_SHA, verified_inputs


GAME_SHA = "6b7d0cd4333466ca45c908833332fc0b6cf68d19af7d511ee9cb085670007f26"
PRESERVED_SHA = "7152cb047f825ba0037ba2595817f6fc69b9cb84515e548941dd4f81f3355f03"
REVIEW_SHA = "5cf949c27c64dae4c8496c7b3119d9126fd40eb6c73bd979a3455a9f1f8bae18"
RULES = {"primary": (Q(1), Q(1, 2)), "sensitivity": (Q(1, 5), Q(1, 4))}
HORIZON = 10
CATEGORIES = ("deposit", "bonus_credit")
KEYS = {"states": "session_id", "state_coverage": "session_id",
        "transitions": "transition_id", "transition_coverage": "transition_id"}


def digest(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def sign(value):
    return (value > 0) - (value < 0)


def avg(values):
    return sum(values, Q()) / len(values) if values else None


def changes(before, after, rate):
    change = after - before
    return change * rate, change / before if before > 0 else None


def rule_status(money, relative, bounds):
    if money is None or relative is None:
        return "unavailable"
    if abs(money) >= bounds[0]:
        return "both" if abs(relative) >= bounds[1] else "absolute_only"
    return "relative_only" if abs(relative) >= bounds[1] else "neither"


def check(expected, observed):
    for key, value in expected.items():
        actual = observed[key]
        if isinstance(value, Q):
            # Products and ratios are derived exactly. The artifact boundary is Float64.
            # Allow aggregation and endpoint subtraction at binary64 precision.
            valid = isinstance(actual, (float, int)) and isclose(actual, float(value), rel_tol=3e-12, abs_tol=2e-13)
        else:
            valid = type(actual) is type(value) and actual == value
        require(valid, f"Independent value differs for {key}")
    return len(expected)


def grouped(rows, key):
    result = defaultdict(list)
    for row in rows:
        result[row[key]].append(row)
    return result


def by_game(positions, source):
    games = defaultdict(list)
    for pos in positions:
        _, game, stake, _ = source.rounds[pos]
        games[game].append(stake)
    return games


def matched(before, after):
    shared = set(before) & set(after)
    pre_count = sum(len(before[game]) for game in shared)
    if not pre_count:
        return None, None
    pre = sum((sum(before[game]) for game in shared), Q()) / pre_count
    post = sum((len(before[game]) * avg(after[game]) for game in shared), Q()) / pre_count
    return pre, post


def measure(values, name, output):
    data = [item for item in values if item is not None]
    output[f"{name}_count"] = len(data)
    output[f"{name}_mean"] = avg(data)


def summary_changes(pairs, name, output):
    for index, scale in enumerate(("eur", "relative")):
        primary = f"{name}_{scale}"
        values = [pair[index] for pair in pairs if pair[index] is not None]
        measure(values, primary, output)
        directions = Counter(sign(value) for value in values)
        for direction, number in (("increase", 1), ("decrease", -1), ("unchanged", 0)):
            output[f"{primary}_{direction}"] = directions[number]


def paired_changes(pairs, name, output):
    for index, scale in enumerate(("eur", "relative")):
        primary = f"{name}_{scale}"
        valid = [(left[index], right[index]) for left, right in pairs
                 if left[index] is not None and right[index] is not None]
        output[f"{primary}_count"] = len(valid)
        output[f"{primary}_same_sign"] = sum(sign(a) == sign(b) for a, b in valid)
        output[f"{primary}_opposite_sign"] = sum(a * b < 0 for a, b in valid)
        for field, items in (
            ("unrestricted", [a for a, _ in valid]), ("controlled", [b for _, b in valid]),
            ("difference", [b-a for a, b in valid]), ("magnitude_difference", [abs(b)-abs(a) for a, b in valid]),
        ):
            output[f"{primary}_{field}_mean"] = avg(items)


def independent_blocks(source, session, blocks):
    begin, end = session["first_event_position"], session["last_event_position"]
    allowed = [pos for pos in source.rounds if begin <= pos <= end]
    result = []
    for block in blocks:
        first, last = block["first_round_position"], block["last_round_position"]
        positions = [pos for pos in allowed if first <= pos <= last]
        require(positions and len(positions) == block["round_count"]
                and [positions[0], positions[-1]] == [first, last], "Independent block positions")
        require(source.order[first] == block["first_round_source_order"]
                and source.order[last] == block["last_round_source_order"], "Independent common source orders")
        require(all(source.rounds[pos][0] == block["funding_source"] for pos in positions)
                and len({source.continuity[pos] for pos in positions}) == 1, "Independent block funding and continuity")
        result.append(positions)
    require([pos for block in result for pos in block] == allowed, "Common block coverage of original eligible rounds")
    return result


def adjacent(source, blocks, rate, requests, obs):
    out = {}
    for funding in FUNDINGS:
        scoped = [block for block in blocks if source.rounds[block[0]][0] == funding]
        base = f"{funding}_game_adjacent_"
        out[base + "no_predecessor"] = len(scoped)
        same, switched = [], []
        for block in scoped:
            for left, right in pairwise(block):
                if source.rounds[left][1] == source.rounds[right][1]:
                    same.append(changes(source.rounds[left][2], source.rounds[right][2], rate))
                else:
                    switched.append(changes(source.rounds[left][2], source.rounds[right][2], rate))
                    requests["adjacent_switch", obs, left, right] += 1
        for label, pairs in (("same_game", same), ("cross_game", switched)):
            prefix = base + label + "_"
            out.update({prefix + "pairs": len(pairs), prefix + "eur_available": len(pairs),
                        prefix + "relative_available": sum(rel is not None for _, rel in pairs),
                        prefix + "stake_unavailable": 0,
                        prefix + "mean_delta_eur": avg([money for money, _ in pairs]),
                        prefix + "mean_relative_delta": avg([rel for _, rel in pairs if rel is not None])})
            directions = Counter(sign(money) for money, _ in pairs)
            for suffix, direction in (("increases", 1), ("decreases", -1), ("unchanged", 0)):
                out[prefix + suffix] = directions[direction]
        out[base + "same_game_change_fraction"] = Q(sum(bool(delta) for delta, _ in same), len(same)) if same else None
        for label, bounds in RULES.items():
            statuses = Counter()
            for money, rel in switched:
                classification = rule_status(money, rel, bounds)
                statuses[classification] += 1
                statuses[classification, sign(money)] += 1
            prefix = base + "cross_game_" + label + "_"
            for status in ("both", "absolute_only", "relative_only", "neither", "unavailable"):
                out[prefix + status] = statuses[status]
                out[prefix + status + "_increases"] = statuses[status, 1]
                out[prefix + status + "_decreases"] = statuses[status, -1]
            out[prefix + "absolute_pass"] = sum(abs(money) >= bounds[0] for money, _ in switched)
            out[prefix + "relative_pass"] = sum(rel is not None and abs(rel) >= bounds[1] for _, rel in switched)
            if label == "primary":
                n = len(switched) - statuses["unavailable"]
                for direction, value in (("increase", 1), ("decrease", -1)):
                    out[prefix + direction + "_fraction"] = Q(statuses["both", value], n) if n else None
    return out


def trigger_samples(source, blocks, funding, kind, rate):
    counts = Counter()
    values = defaultdict(list)
    pairs = defaultdict(list)
    comparisons = defaultdict(list)
    for block in blocks:
        if source.rounds[block[0]][0] != funding:
            continue
        for index, trigger in enumerate(block):
            _, game, stake, payout = source.rounds[trigger]
            if stake <= 0 or (payout < stake if kind == "win" else payout >= stake):
                continue
            if kind == "win" and payout < 10 * stake:
                continue
            counts["triggers"] += 1
            post = block[index+1:index+1+HORIZON]
            pre = block[max(0, index-HORIZON):index]
            strict_post = []
            for pos in post:
                if source.rounds[pos][1] != game:
                    break
                strict_post.append(pos)
            post_games = [source.rounds[pos][1] for pos in [trigger, *post]]
            n_switches = sum(a != b for a, b in pairwise(post_games))
            following_same = post_games.count(game) - 1
            counts["post_with_switch"] += bool(n_switches)
            counts["post_following_rounds"] += len(post)
            counts["post_following_rounds_in_trigger_game"] += following_same
            values["post_switches"].append(n_switches)
            values["post_distinct_games"].append(len(set(post_games)))
            if post:
                values["post_trigger_game_share"].append(Q(following_same, len(post)))
            response = {}
            for scope, positions in (("unrestricted", post), ("strict", strict_post)):
                category = "complete" if len(positions) == HORIZON else "partial" if positions else "zero"
                counts[f"{scope}_{category}"] += 1
                if positions:
                    response[scope] = changes(stake, avg([source.rounds[pos][2] for pos in positions]), rate)
                    pairs[f"{scope}_{category}"].append(response[scope])
            if strict_post:
                pair = response["unrestricted"], response["strict"]
                comparisons["strict_followup_vs_unrestricted"].append(pair)
                if len(strict_post) < HORIZON:
                    comparisons["strict_partial_vs_unrestricted"].append(pair)
            if len(post) != HORIZON or len(pre) != HORIZON:
                continue
            pre_games, post_games = by_game(pre, source), by_game(post, source)
            observed_games = [source.rounds[pos][1] for pos in [*pre, trigger, *post]]
            pair_switches = sum(a != b for a, b in pairwise(observed_games))
            values["prepost_switches"].append(pair_switches)
            values["prepost_distinct_games"].append(len(set(observed_games)))
            counts["prepost_with_switch"] += bool(pair_switches)
            counts["prepost_equal_composition"] += (
                Counter({g: len(v) for g, v in pre_games.items()})
                == Counter({g: len(v) for g, v in post_games.items()})
            )
            pre_stake = avg([source.rounds[pos][2] for pos in pre])
            post_stake = avg([source.rounds[pos][2] for pos in post])
            full = changes(pre_stake, post_stake, rate)
            counts["unrestricted_prepost_windows"] += 1
            counts["unrestricted_prepost_positive_denominator"] += pre_stake > 0
            pairs["unrestricted_prepost"].append(full)
            if not pair_switches:
                counts["strict_prepost_windows"] += 1
                counts["strict_prepost_positive_denominator"] += pre_stake > 0
                pairs["strict_prepost"].append(full)
            shared = sorted(set(pre_games) & set(post_games))
            values["prepost_shared_games"].append(len(shared))
            values["prepost_shared_pre_share"].append(Q(sum(len(pre_games[g]) for g in shared), HORIZON))
            values["prepost_shared_post_share"].append(Q(sum(len(post_games[g]) for g in shared), HORIZON))
            if not shared:
                counts["matched_prepost_no_shared_games"] += 1
                continue
            first, last = matched(pre_games, post_games)
            adjusted = changes(first, last, rate)
            for g in shared:
                pairs["shared_game"].append(changes(avg(pre_games[g]), avg(post_games[g]), rate))
            counts["matched_prepost_windows"] += 1
            counts["matched_prepost_positive_denominator"] += first > 0
            pairs["matched_prepost"].append(adjusted)
            comparisons["matched_prepost_vs_unrestricted"].append((full, adjusted))

    expected = {name: counts[name] for name in (
        "triggers", "post_with_switch", "post_following_rounds", "post_following_rounds_in_trigger_game",
        "prepost_with_switch", "prepost_equal_composition", "matched_prepost_windows",
        "matched_prepost_no_shared_games", "matched_prepost_positive_denominator",
    )}
    for scope in ("unrestricted", "strict"):
        for suffix in ("complete", "partial", "zero", "prepost_windows", "prepost_positive_denominator"):
            name = f"{scope}_{suffix}"
            expected[name] = counts[name]
        for suffix in ("complete", "partial", "prepost"):
            name = f"{scope}_{suffix}"
            summary_changes(pairs[name], name, expected)
    for name in ("matched_prepost", "shared_game"):
        summary_changes(pairs[name], name, expected)
    for name in ("strict_followup_vs_unrestricted", "strict_partial_vs_unrestricted", "matched_prepost_vs_unrestricted"):
        paired_changes(comparisons[name], name, expected)
    for name in ("post_switches", "post_distinct_games", "post_trigger_game_share", "prepost_switches",
                 "prepost_distinct_games", "prepost_shared_games", "prepost_shared_pre_share", "prepost_shared_post_share"):
        measure(values[name], name, expected)
    return {f"{funding}_game_{kind}_{name}": value for name, value in expected.items()}


def financial_kind(source, pos, credit_positions):
    if source.kind[pos] == "DepositWithdraw" and source.amount[pos] and source.amount[pos] > 0:
        return "deposit"
    return "bonus_credit" if pos in credit_positions else None


def financial_comparisons(source, scoped, summaries, *, requests, scope, observation, rate):
    out = {}
    for funding in FUNDINGS:
        for kind in CATEGORIES:
            base = f"{funding}_game_{scope}_{kind}_"
            events, available = scoped[funding, kind]
            out[base + "association_count"] = len(events) if available or events else None
            if scope == "cross" and not events:
                for name in ("followup_count", "endpoint_count", "same_game_count", "different_game_count"):
                    out[base + name] = None
                continue
            out[base + "followup_count"] = sum(follow is not None for _, follow in events)
            pairs = {"same_game": [], "different_game": []}
            thresholds = Counter()
            for origin, destination in summaries[funding, kind]:
                before, after = source.rounds[origin], source.rounds[destination]
                relation = "same_game" if before[1] == after[1] else "different_game"
                pair = changes(before[2], after[2], rate)
                pairs[relation].append(pair)
                if relation == "different_game":
                    requests[scope + "_" + kind, observation, origin, destination] += 1
                    delta, relative = pair
                    direction = ("decrease", "unchanged", "increase")[sign(delta) + 1]
                    for label, bounds in RULES.items():
                        threshold = rule_status(delta, relative, bounds)
                        thresholds[label, direction, threshold] += 1
                        thresholds[label, direction, "absolute_available"] += 1
                        thresholds[label, direction, "absolute_pass"] += abs(delta) >= bounds[0]
                        thresholds[label, direction, "relative_available"] += relative is not None
                        thresholds[label, direction, "relative_pass"] += relative is not None and abs(relative) >= bounds[1]
            out[base + "endpoint_count"] = sum(map(len, pairs.values()))
            measured = {}
            for label, sample in pairs.items():
                out[base + label + "_count"] = len(sample)
                summary_changes(sample, label, measured)
            summary_changes(sum(pairs.values(), []), "stake", measured)
            out.update({base + name: value for name, value in measured.items()})
            for label in RULES:
                for direction in ("decrease", "increase", "unchanged"):
                    for status in ("both", "absolute_only", "relative_only", "neither", "unavailable",
                                   "absolute_available", "absolute_pass", "relative_available", "relative_pass"):
                        out[base + f"{label}_{direction}_{status}"] = thresholds[label, direction, status]
    return out


def within_financial(source, session, blocks, context, rate, requests):
    begin, end = session["first_event_position"], session["last_event_position"]
    nested = {pos: number for number, block in enumerate(blocks) for pos in block}
    flat = sorted(nested)
    credit_positions = {row["source_position"] for row in context
                        if row["assignment"] == "in_session" and row["session_id"] == session["session_id"]
                        and row["bonus_classification"] == "balance_credit"}
    active = None
    scoped = defaultdict(lambda: ([], True))
    comparable = defaultdict(list)
    for pos in range(begin, end + 1):
        if active is not None and source.continuity[pos] != source.continuity[active]:
            active = None
        if pos in nested:
            _, _, stake, payout = source.rounds[pos]
            active = pos if payout < stake else None
            continue
        kind = financial_kind(source, pos, credit_positions)
        if active is not None and kind:
            idx = bisect_left(flat, pos)
            following = flat[idx] if idx < len(flat) else None
            if following is not None and source.continuity[following] != source.continuity[pos]:
                following = None
            key = (source.rounds[active][0], kind)
            scoped[key][0].append((active, following))
            if following is not None and nested[active] == nested[following]:
                comparable[key].append((active, following))
        if kind == "deposit":
            active = None

    terminal_funding = source.rounds[flat[-1]][0] if flat else None
    terminal = (active, terminal_funding, False)
    if flat and active is None:
        # A witnessed first reset after an otherwise terminal loss is decisive.
        last = flat[-1]
        if source.rounds[last][3] >= source.rounds[last][2]:
            terminal = (None, terminal_funding, True)
        else:
            for pos in range(last+1, end+1):
                if source.continuity[pos] != source.continuity[last]:
                    break
                if financial_kind(source, pos, credit_positions) == "deposit":
                    terminal = (None, terminal_funding, True)
                    break
    values = financial_comparisons(source, scoped, comparable, requests=requests, scope="within",
                                    observation=session["session_id"], rate=rate)
    return values, terminal


def cross_financial(source, terminal, destination, dest_blocks, link, context, rate, requests):
    anchor, funding, decisive = terminal
    scoped = {(current, kind): ([], decisive and current == funding)
              for current in FUNDINGS for kind in CATEGORIES}
    comparable = defaultdict(list)
    if anchor is not None:
        first = dest_blocks[0][0] if dest_blocks else None
        end = destination["last_event_position"]
        stop = first if first is not None else end + 1
        begin = destination["first_event_position"]
        credit_positions = {row["source_position"] for row in context if row["bonus_classification"] == "balance_credit"
                            and ((row["assignment"] == "intersession" and row["transition_id"] == link["transition_id"])
                                 or (row["assignment"] == "in_session" and row["session_id"] == destination["session_id"]))}
        matching = [pos for pos in credit_positions if pos < begin]
        matching.extend(range(begin, stop))
        found = []
        available = True
        for pos in sorted(matching):
            if source.continuity[pos] != source.continuity[anchor]:
                available = False
                break
            kind = financial_kind(source, pos, credit_positions)
            if kind is None:
                continue
            found.append(kind)
            if kind == "deposit":
                break
        else:
            available = source.continuity[first if first is not None else end] == source.continuity[anchor]
        for kind in CATEGORIES:
            scoped[funding, kind] = ([], available)
        follow = first if first is not None and source.continuity[first] == source.continuity[anchor] else None
        for kind in found:
            scoped[funding, kind][0].append((anchor, follow))
            if follow is not None and source.rounds[follow][0] == funding:
                comparable[funding, kind].append((anchor, follow))
    return financial_comparisons(source, scoped, comparable, requests=requests, scope="cross",
                                 observation=link["transition_id"], rate=rate)


def link_composition(source, left, right, rate):
    out = {}
    for funding in FUNDINGS:
        left_positions = [pos for block in left for pos in block if source.rounds[pos][0] == funding]
        right_positions = [pos for block in right for pos in block if source.rounds[pos][0] == funding]
        pre, post = by_game(left_positions, source), by_game(right_positions, source)
        shared, union = set(pre) & set(post), set(pre) | set(post)
        left_shared = sum(len(pre[g]) for g in shared)
        right_shared = sum(len(post[g]) for g in shared)
        both = bool(pre and post)
        full_a = avg([source.rounds[pos][2] for pos in left_positions])
        full_b = avg([source.rounds[pos][2] for pos in right_positions])
        matched_a, matched_b = matched(pre, post)
        full_eur, full_rel = changes(full_a, full_b, rate) if both else (None, None)
        shared_eur, shared_rel = changes(matched_a, matched_b, rate) if shared else (None, None)
        computed = {
            "origin_games": len(pre), "destination_games": len(post), "shared_games": len(shared),
            "destination_only_games": len(set(post)-set(pre)), "origin_only_games": len(set(pre)-set(post)),
            "origin_rounds": len(left_positions), "destination_rounds": len(right_positions),
            "origin_shared_rounds": left_shared, "destination_shared_rounds": right_shared,
            "jaccard": Q(len(shared), len(union)) if union else None,
            "origin_shared_round_share": Q(left_shared, len(left_positions)) if left_positions else None,
            "destination_shared_round_share": Q(right_shared, len(right_positions)) if right_positions else None,
            "both_endpoints_observed": both, "no_shared_games": both and not shared, "fx_available": True,
            "unrestricted_positive_origin_mean": both and full_a > 0,
            "controlled_positive_origin_mean": bool(shared) and matched_a > 0,
            "controlled_origin_mean_eur": rate * matched_a if shared else None,
            "controlled_destination_mean_eur": rate * matched_b if shared else None,
            "controlled_change_eur": shared_eur, "unrestricted_change_eur": full_eur,
            "unrestricted_minus_controlled_eur": full_eur-shared_eur if shared else None,
            "controlled_relative_change": shared_rel, "unrestricted_relative_change": full_rel,
            "unrestricted_minus_controlled_relative": (
                full_rel-shared_rel if full_rel is not None and shared_rel is not None else None),
            "unrestricted_direction": sign(full_eur) if both else None,
            "controlled_direction": sign(shared_eur) if shared else None,
            "sign_agreement": sign(full_eur) == sign(shared_eur) if shared else None,
            "opposite_signs": full_eur * shared_eur < 0 if shared else None,
            "invalid_numeric_fields": [],
        }
        out.update({f"{funding}_game_link_{name}": value for name, value in computed.items()})
    return out


def quantile(values, percentile):
    ordered = sorted(values)
    index, remainder = divmod(percentile * (len(ordered)-1), 100)
    return (ordered[index] + Q(remainder, 100) * (ordered[index+1]-ordered[index])
            if remainder else ordered[index])


def historical_expected(source, left, right, block, rate):
    funding, game, observed, _ = source.rounds[right]
    start = source.rounds[left][2]
    past = [row[2] for pos, row in source.rounds.items() if pos < right and row[:2] == (funding, game)]
    first = not any(pos < right and row[1] == game for pos, row in source.rounds.items())
    availability = len(past) >= 20
    lower, center, upper, top = (tuple(quantile(past, p) for p in (25, 50, 75, 95))
                                 if availability else (None, None, None, None))
    direct_eur, direct_rel = changes(start, observed, rate)
    result = {
        "funding": funding, "prior_count": len(past), "first_observed_game_visit": first,
        "prior_reference_available": availability,
        "prior_p25_eur": lower * rate if availability else None,
        "prior_median_eur": center * rate if availability else None,
        "prior_p75_eur": upper * rate if availability else None,
        "prior_p95_eur": top * rate if availability else None,
        "direct_delta_eur": direct_eur, "direct_relative_delta": direct_rel,
        "direct_direction": sign(direct_eur),
        "inside_prior_iqr": lower <= observed <= upper if availability else None,
        "above_prior_p95": observed > top if availability else None,
        "primary_status": rule_status(direct_eur, direct_rel, RULES["primary"]),
        "sensitivity_status": rule_status(direct_eur, direct_rel, RULES["sensitivity"]),
    }
    reference = changes(center, observed, rate) if availability else (None, None)
    result["delta_from_prior_median_eur"], result["relative_to_prior_median"] = reference
    destination = []
    for pos in block[block.index(right):]:
        if source.rounds[pos][1] != game:
            break
        destination.append(source.rounds[pos][2])
        if len(destination) == 10:
            break
    for width in (1, 5, 10):
        complete = len(destination) >= width
        stake = median(destination[:width]) if complete else None
        origin = changes(start, stake, rate) if complete else (None, None)
        ref = changes(center, stake, rate) if complete and availability else (None, None)
        result.update({f"rounds_{width}_{name}": value for name, value in {
            "complete": complete, "median_eur": stake * rate if complete else None,
            "delta_from_origin_eur": origin[0], "relative_to_origin": origin[1],
            "delta_from_prior_median_eur": ref[0], "relative_to_prior_median": ref[1],
            "inside_prior_iqr": lower <= stake <= upper if complete and availability else None,
            "above_prior_p95": stake > top if complete and availability else None,
        }.items()})
    return result


def preservation():
    root = RESTRICTED / "post-f4-stabilization"
    snapshot = read_json(root / "preservation_snapshot.json", PRESERVED_SHA)
    require(len(snapshot) == 904, "Accepted preservation scope")
    for relative, expected in snapshot.items():
        path = ROOT / relative
        actual = str(path.readlink()) if path.is_symlink() else digest(path)
        require(actual == expected, f"Accepted dependency differs: {relative}")
    read_json(ROOT / "reports/session_foundation/post_f4_stabilization_review.json", REVIEW_SHA)
    game = RESTRICTED / "game-stake-v1"
    prior = read_json(game / "provenance.json", GAME_SHA)
    for name, expected in prior["artifacts_sha256"].items():
        require(digest(game / name) == expected, "Accepted game-aware analysis payload")
    return len(snapshot)


def structures(candidate, control, common, selected):
    generation = (candidate / ".current").resolve(strict=True)
    manifest_digest = digest(generation / "provenance.json")
    manifest = read_json(generation / "provenance.json")
    require((generation / "provenance.sha256").read_text().strip() == manifest_digest,
            "Experimental manifest fingerprint")
    require((manifest["family"], manifest["family_version"]) == ("F1", "session-behavior-game-aware-v1")
            and generation.name == manifest["generation_id"], "Candidate identity")
    common_generation = (COMMON / ".current").resolve(strict=True)
    require(manifest["common_generation"] == {"id": common_generation.name, "sha256": COMMON_SHA}
            and manifest["scope"] == read_json(common_generation / "provenance.json", COMMON_SHA)["scope"]
            and manifest["scope"]["kind"] == "training_only_pilot" and manifest["scope"]["accounts"] == 240
            and manifest["locked_split_sha256"] == LOCK_SHA, "Exact common and Training scope binding")
    config = manifest["configuration"]
    require(config["fx_sha256"] == FX_SHA and config["history_minimum"] == 20
            and config["persistence_rounds"] == [1, 5, 10]
            and config["behavior"]["response_horizon_rounds"] == 10
            and Q(config["behavior"]["large_win_gross_stake_multiple"]) == 10, "Experimental configuration")
    require({name: tuple(map(Q, rule)) for name, rule in config["game_switch_thresholds"].items()} == RULES,
            "Exact threshold configuration")
    artifacts = manifest["artifacts_sha256"]
    require(set(artifacts) == {"feature_dictionary.json", "comparison.json", "readiness.json",
                              "historical_context.json", "original_to_candidate.json",
                              *(f"{name}.parquet" for name in KEYS)}, "Candidate artifact inventory")
    for name, expected in artifacts.items():
        require(digest(generation / name) == expected, "Candidate artifact hash")
    dictionary = read_json(generation / "feature_dictionary.json")
    original_dictionary = read_json(FAMILY / ".current/feature_dictionary.json")
    require(dictionary["family"] == manifest["family"]
            and dictionary["family_version"] == manifest["family_version"], "Candidate dictionary identity")

    mapping = read_json(generation / "original_to_candidate.json")
    original_inventory = read_json(ROOT / "docs/f1_game_aware_impact_inventory.json")
    require(mapping["tables"] == original_inventory["tables"] and mapping["counts"] == original_inventory["counts"]
            and mapping["control_manifest_sha256"] == FAMILY_SHA
            and mapping["control_dictionary_sha256"] == digest(FAMILY / ".current/feature_dictionary.json"),
            "Accepted original impact inventory hash and mapping")
    tables = {}
    counts = Counter(published_payloads=len(artifacts))
    state_impact = {}
    for name, key in KEYS.items():
        table = verified_table(generation, name, manifest)
        tables[name] = table
        baseline = control[name]
        require(table.column_names[:baseline.num_columns] == baseline.column_names
                and table.select(baseline.column_names).equals(baseline, check_metadata=True),
                "Every retained original cell matches exact Arrow value, type and validity")
        expected_rows = common["sessions"] if key == "session_id" else [
            row for row in common["session_links"] if row["structurally_eligible"]]
        require(table.num_rows == (2083 if key == "session_id" else 1807)
                and table.num_rows == manifest["row_counts"][name]
                and table.select(["player_id", key]).to_pylist() ==
                [{field: row[field] for field in ("player_id", key)} for row in expected_rows], "Exact ordered keys")
        counts["ordered_key_rows"] += table.num_rows
        if name in {"states", "transitions"}:
            counts["original_predictor_cells"] += table.num_rows * (baseline.num_columns - 2)
            entries = mapping["tables"][name]
            require([item["original"] for item in entries] == baseline.column_names[2:]
                    and all(item["candidate"] == item["original"] and item["preservation"] == "exact_original"
                            for item in entries), "Complete control feature mapping")
            old_fields = {item["name"]: item for item in original_dictionary["tables"][name]["fields"]}
            independently_classified = Counter()
            for item in entries:
                field = item["original"]
                endpoint = old_fields[field].get("source_feature")
                if endpoint is not None:
                    expected = 4 if state_impact[endpoint] != 1 else 1
                elif ("mean_first_stake_change" in field and
                      ("after_deposit" in field or "_cross_" in field)):
                    expected = 3
                elif field.endswith(("_mean_stake_change_complete", "_mean_stake_change_truncated", "_mean_prepost_stake_change")):
                    expected = 2
                else:
                    expected = 1
                if name == "states":
                    state_impact[field] = expected
                require(item["category"] == expected and endpoint == item["state_source"],
                        "Independently classified impact definition")
                independently_classified[str(expected)] += 1
            require(dict(independently_classified) == mapping["counts"][name], "Impact classification prevalence")
            counts["mapped_original_predictors"] += len(entries)
        else:
            counts["original_coverage_cells"] += table.num_rows * (baseline.num_columns - 2)
        fields = dictionary["tables"][name]["fields"]
        require([item["name"] for item in fields] == table.column_names
                and fields[:baseline.num_columns] == original_dictionary["tables"][name]["fields"],
                "Complete and exactly retained feature dictionary")
        extras = fields[baseline.num_columns:]
        require([item["name"] for item in mapping["supplemental"][name]] == [item["name"] for item in extras],
                "Supplemental mapping covers additional dictionary fields")
        for item in extras:
            arrow = table.schema.field(item["name"])
            require(item["physical_type"] == str(arrow.type) and item["nullable"] == arrow.nullable
                    and item["definition"] and item["unit"], "Typed experimental field dictionary")
            if name in {"states", "transitions"}:
                require(item["role"] == "predictor" and (pa.types.is_integer(arrow.type) or pa.types.is_floating(arrow.type))
                        and all(item.get(field) for field in ("funding", "formula", "null_rule", "zero_rule", "denominator"))
                        and (item.get("source_evidence") or item.get("required_source_evidence"))
                        and not any(word in item["name"].lower() for word in (
                            "game_id", "selfexcl", "outcome", "_prior_", "history", "persistence", "split")),
                        "Predictor-only numerical schema and required dictionary rules")
                counts["added_predictor_definitions"] += 1
            else:
                require(item["role"] == "diagnostic", "Supplemental coverage role")
                counts["added_coverage_definitions"] += 1

    checkpoint = candidate / "checkpoint"
    history_link = read_json(generation / "historical_context.json")
    checkpoint_hash = history_link["checkpoint_manifest_sha256"]
    bound_sources = manifest["source_fingerprints"]
    require(bound_sources["game_aware_derivation_checkpoint"] == checkpoint_hash, "Derivation checkpoint pin")
    bound = read_json(checkpoint / "manifest.json", checkpoint_hash)
    require(bound["binding"]["source_fingerprints"] ==
            {name: value for name, value in bound_sources.items() if name != "game_aware_derivation_checkpoint"},
            "Candidate and derived intermediate source fingerprints")
    alias = {
        "accepted_f0": RESTRICTED / "f0-pilot-v1-verified/.current/provenance.json",
        "accepted_f1": FAMILY / ".current/provenance.json",
        "accepted_game_stake": RESTRICTED / "game-stake-v1/provenance.json",
        "accepted_maintenance_snapshot": RESTRICTED / "post-f4-stabilization/preservation_snapshot.json",
        "accepted_maintenance_review": ROOT / "reports/session_foundation/post_f4_stabilization_review.json",
        "game_aware_derivation_checkpoint": checkpoint / "manifest.json",
    }
    for name, expected in bound_sources.items():
        require(digest(alias.get(name, ROOT / name)) == expected, f"Candidate source fingerprint: {name}")
    counts["candidate_source_fingerprints"] = len(bound_sources)
    for name, expected in bound["artifacts_sha256"].items():
        require(digest(checkpoint / name) == expected, "Derivation payload fingerprint")
    counts["checkpoint_artifacts"] = len(bound["artifacts_sha256"])
    for name, table in tables.items():
        extra = pq.read_table(checkpoint / f"{name}.parquet")
        require(table.select(extra.column_names).equals(extra, check_metadata=True), "Exact checkpoint projection")
    history_name = "historical_context.parquet"
    require(bound["artifacts_sha256"][history_name] == history_link["historical_context_parquet_sha256"],
            "Historical evidence fingerprint")
    historical_table = pq.read_table(checkpoint / history_name)
    require(historical_table.num_rows == history_link["rows"] == bound["historical_rows"]
            and dict(zip(historical_table.column_names, map(str, historical_table.schema.types))) ==
            mapping["historical_context"]["schema"], "Historical evidence shape and separate dictionary")
    history = historical_table.to_pylist()
    state_owner = {row["session_id"]: row["player_id"] for row in common["sessions"]}
    link_owner = {row["transition_id"]: row["player_id"] for row in common["session_links"]
                  if row["structurally_eligible"]}
    historical_keys = Counter()
    for row in history:
        scope = row["scope"]
        require(scope in {"adjacent_switch", "within_deposit", "within_bonus_credit", "cross_deposit", "cross_bonus_credit"}
                and row["player_id"] in selected and row["origin_position"] < row["destination_position"],
                "Historical evidence keys and source chronology")
        owner = link_owner if scope.startswith("cross_") else state_owner
        require(owner[row["observation_id"]] == row["player_id"], "Historical evidence observation ownership")
        key = (scope, row["observation_id"])
        historical_keys[key] += 1
        require(historical_keys[key] == row["comparison_ordinal"], "Historical evidence event multiplicity and order")
    return tables, history, manifest_digest, dict(counts)


def source_replay(tables, history, common, selected, accounts, rates):
    candidate = {name: grouped(table.to_pylist(), "player_id") for name, table in tables.items()}
    scopes = {name: grouped(common[name], "player_id") for name in ("sessions", "gaming_blocks", "session_links", "context")}
    prior = grouped(history, "player_id")
    chosen = sample_selected(common, selected, accounts)
    known, barriers = policy()
    report = Counter(accounts=len(chosen))
    for account in chosen:
        record = accounts[account]
        root = (ROOT / "data/raw" / record["source_package"]).resolve()
        path = (root / record["relative_path"]).resolve(strict=True)
        require(account in selected and path.is_relative_to(root / "csv"), "Locked Training source containment")
        rows = list(csv.DictReader(io.StringIO(checked_bytes(path, record["source_sha256"]).decode("utf-8-sig"))))
        require(all(row["player_id"] == record["provider_id"] for row in rows), "Independently read source owner")
        source = Source.parse(rows, known, barriers)
        rate = rates[record["currency"]]
        blocks = grouped(scopes["gaming_blocks"][account], "session_id")
        sessions, session_blocks, found, terminals, requests = {}, {}, {}, {}, Counter()
        context = scopes["context"][account]
        for session, features, coverage in zip(scopes["sessions"][account], candidate["states"][account],
                                               candidate["state_coverage"][account], strict=True):
            sid = session["session_id"]
            sessions[sid] = session
            admitted = independent_blocks(source, session, blocks[sid])
            session_blocks[sid] = admitted
            result = adjacent(source, admitted, rate, requests, sid)
            for funding in FUNDINGS:
                for kind in ("loss", "win"):
                    result.update(trigger_samples(source, admitted, funding, kind, rate))
            financial, terminals[sid] = within_financial(source, session, admitted, context, rate, requests)
            result.update(financial)
            report.update(state_cells=check(result, features | coverage), sessions=1,
                          financial_only_sessions=int(session["financial_only"]), common_blocks=len(admitted))
            found[sid] = result
        for link, features, coverage in zip((row for row in scopes["session_links"][account] if row["structurally_eligible"]),
                                            candidate["transitions"][account], candidate["transition_coverage"][account], strict=True):
            left, right = link["from_session_id"], link["to_session_id"]
            result = link_composition(source, session_blocks[left], session_blocks[right], rate)
            result.update(cross_financial(source, terminals[left], sessions[right], session_blocks[right], link,
                                          context, rate, requests))
            for name in features:
                field = name.removeprefix("abs_change__")
                if name.startswith("abs_change__") and field in found[left]:
                    a, b = found[left][field], found[right][field]
                    result[name] = b-a if a is not None and b is not None else None
            report.update(transition_cells=check(result, features | coverage), transitions=1)
        expected_history = Counter((row["scope"], row["observation_id"], row["origin_position"], row["destination_position"])
                                   for row in prior[account])
        require(requests == expected_history, "Historical context only on independently authorized cross-game observations")
        block_by_round = {pos: block for blocks_ in session_blocks.values() for block in blocks_ for pos in block}
        for row in prior[account]:
            left, right = row["origin_position"], row["destination_position"]
            expected = historical_expected(source, left, right, block_by_round[right], rate)
            report.update(historical_cells=check(expected, row), historical_rows=1,
                          historical_principal_references=int(expected["prior_reference_available"]))
        report.update(source_events=len(rows), eligible_rounds=len(source.rounds),
                      source_timestamp_ties=sum(a == b for a, b in pairwise(source.clock)))
    return dict(report)


def full_summary(tables, history, family, control, common):
    joined = {}
    for measures, coverage in (("states", "state_coverage"), ("transitions", "transition_coverage")):
        joined[measures] = [a | b for a, b in zip(tables[measures].to_pylist(), tables[coverage].to_pylist(), strict=True)]
    report = read_json(family / ".current/comparison.json")
    observed = report["adjacent_stakes"]["total"]
    require(observed == {"compatible_adjacent_pairs": 690112, "game_switches": 4792,
                         "sessions_with_switch": 1009, "accounts_with_switch": 220, "primary_switches": 943,
                         "sensitivity_switches": 2043, "block_starts_without_predecessor": 3231},
            "Accepted independently verified adjacent reference counts")
    verified = Counter()
    for funding in FUNDINGS:
        for relation in ("same_game", "cross_game"):
            prefix = f"{funding}_game_adjacent_{relation}_"
            panel = report["adjacent_stakes"]["funding"][funding][relation]
            for field, value in panel["counts"].items():
                require(value == sum(row[prefix + field] for row in joined["states"]), "Full adjacency opportunity tally")
                verified["adjacent_tallies"] += 1
            for field, weighted in panel["directions"].items():
                by_account = defaultdict(lambda: (0, 0))
                for row in joined["states"]:
                    n = row[prefix + "pairs"] - row[prefix + "stake_unavailable"]
                    if n:
                        k, previous = by_account[row["player_id"]]
                        increment = (row[prefix + "increases"] + row[prefix + "decreases"]
                                     if field == "any_change" else row[prefix + field])
                        by_account[row["player_id"]] = k + increment, previous + n
                total = sum(n for _, n in by_account.values())
                expected = {"observations": total, "accounts": len(by_account),
                            "event_weighted": Q(sum(k for k, _ in by_account.values()), total) if total else None,
                            "equal_account_weighted": avg([Q(k, n) for k, n in by_account.values()])}
                verified["weighted_adjacency_cells"] += check(expected, weighted)
            if relation == "cross_game":
                for policy_name, policy_values in panel["thresholds"].items():
                    for field, value in policy_values["counts"].items():
                        require(value == sum(row[prefix + policy_name + "_" + field] for row in joined["states"]),
                                "Full directional threshold tally")
                        verified["threshold_tallies"] += 1
        for kind in ("loss", "win"):
            expected = report["trigger_responses"][kind][funding]["counts"]
            prefix = f"{funding}_game_{kind}_"
            for key in ("triggers", "strict_complete", "strict_partial", "strict_zero", "matched_prepost_windows",
                        "matched_prepost_no_shared_games", "matched_prepost_vs_unrestricted_relative_opposite_sign"):
                require(expected[key]["sum"] == sum(row[prefix + key] for row in joined["states"]),
                        "Trigger counts and signed matched response analysis")
                verified["trigger_tallies"] += 1
            require(expected["triggers"]["sum"] == sum(control["states"][f"{funding}_{kind}_triggers"].to_pylist()),
                    "Full trigger population parity")
        for scope, table in (("within", "states"), ("cross", "transitions")):
            for kind in CATEGORIES:
                raw = report["financial_associations"][scope][kind][funding]["counts"]
                prefix = f"{funding}_game_{scope}_{kind}_"
                original_field = (
                    f"{funding}_cross_{kind}_after_loss_count" if scope == "cross" else
                    f"{funding}_loss_deposit_links" if kind == "deposit" else f"{funding}_bonus_credit_after_loss_count"
                )
                require([row[prefix + "association_count"] for row in joined[table]]
                        == control[table][original_field].to_pylist(), "Full financial association and null parity")
                for key in ("association_count", "followup_count", "endpoint_count", "same_game_count", "different_game_count"):
                    require(raw[key]["sum"] == sum(row[prefix + key] or 0 for row in joined[table]),
                            "Full financial opportunity analysis parity")
                    verified["financial_tallies"] += 1
        panel = report["adjacent_link_composition"][funding]
        prefix = f"{funding}_game_link_"
        for field in ("no_shared_games", "opposite_signs", "sign_agreement"):
            require(panel[field]["positive_links"] == sum(bool(row[prefix + field]) for row in joined["transitions"]),
                    "Full direct-link overlap and sign summary")
            verified["composition_tallies"] += 1
    groups = Counter((row["scope"], row["funding"]) for row in history)
    for scope, values in report["historical_context"].items():
        for funding, summary in values.items():
            panel = [row for row in history if row["scope"] == scope and row["funding"] == funding]
            require(summary["comparisons"] == groups[scope, funding]
                    and summary["prior_reference_available"] == sum(row["prior_reference_available"] for row in panel)
                    and summary["first_observed_game_visit"] == sum(row["first_observed_game_visit"] for row in panel),
                    "Historical coverage full summary")
            for width in (1, 5, 10):
                require(summary["persistence"][str(width)]["complete"] ==
                        sum(row[f"rounds_{width}_complete"] for row in panel), "Persistence coverage full summary")
            verified["history_groups"] += 1

    readiness = read_json(family / ".current/readiness.json")
    for name, key in (("states", "session_id"), ("transitions", "transition_id")):
        raw = tables[name]
        features = {col: raw[col].to_pylist() for col in raw.column_names if col not in {"player_id", key}}
        for col, values in features.items():
            observed = [value for value in values if value is not None]
            expected = {"available": len(observed), "null": len(values)-len(observed),
                        "distinct": len(set(observed)), "zero": sum(value == 0 for value in observed),
                        "constant": len(set(observed)) == 1}
            verified["readiness_distribution_cells"] += check(expected, readiness[name]["candidate"]["features"][col])
        for pair in readiness[name]["added_vs_original_f1"]["pairs"]:
            paired = [(a, b) for a, b in zip(features[pair["left"]], features[pair["right"]], strict=True)
                      if a is not None and b is not None]
            require(pair["paired_finite_rows"] == len(paired), "Reported F1 correlation uses matched finite observations")
            verified["readiness_pair_denominators"] += 1
    state_values = {row["session_id"]: row for row in joined["states"]}
    eligible = (row for row in common["session_links"] if row["structurally_eligible"])
    originals = set(control["transitions"].column_names)
    for link, row in zip(eligible, joined["transitions"], strict=True):
        left, right = state_values[link["from_session_id"]], state_values[link["to_session_id"]]
        for col in tables["transitions"].column_names:
            if col not in originals and col.startswith("abs_change__"):
                field = col.removeprefix("abs_change__")
                a, b = left[field], right[field]
                require(row[col] == (b-a if a is not None and b is not None else None),
                        "Every supplemented signed endpoint difference matches and propagates nulls")
                verified["signed_endpoint_cells"] += 1
    return dict(verified)


def synthetic():
    # Fixed expectations below are obtained by hand. Candidate APIs are imported
    # only here, independently of the calculations in the raw-source replay.
    from decimal import Decimal
    from gambling_research.features.f1_game_history import Destination, historical_context
    from gambling_research.features.f1_game_pairs import compare_stakes, matched_game_means
    from gambling_research.features.f1_game_responses import _run_boundaries
    from gambling_research.features.f1_inputs import Round, Session

    exact = compare_stakes(Decimal("4"), Decimal("6"), Decimal("0.50"), same_game=False)
    require((exact.delta_eur, exact.relative, exact.threshold_status("primary")) == (Q(1), Q(1, 2), "both"),
            "Hand-derived inclusive threshold and exact fixed FX")
    absolute_only = compare_stakes(Q(6), Q(7), Q(1), same_game=False)
    relative_only = compare_stakes(Q(1, 10), Q(3, 20), Q(1), same_game=False)
    below = compare_stakes(Q(3), Q(301, 100), Q(1), same_game=False)
    zero = compare_stakes(Q(0), Q(2), Q(1), same_game=False)
    require((absolute_only.threshold_status("primary"), relative_only.threshold_status("primary"),
             below.threshold_status("primary"), below.direction, zero.delta_eur, zero.relative,
             zero.threshold_status("primary")) == ("absolute_only", "relative_only", "neither", 1, Q(2), None,
                                                    "unavailable"), "Single criteria, nonzero below-threshold and zero base")
    origin = {"A": (3, Q(6)), "B": (1, Q(8)), "C": (1, Q(50))}
    destination = {"A": (1, Q(3)), "B": (4, Q(40)), "D": (1, Q(100))}
    require(matched_game_means(origin, destination) == (Q(7, 2), Q(19, 4)),
            "Three-quarters A and one-quarter B, with a new game at each endpoint")
    require(matched_game_means({"A": (1, Q(3))}, {"B": (1, Q(9))}) == (None, None),
            "Disjoint shared-game support")
    starts, ends, switches = _run_boundaries(["A", "A", "B", "A", "A"])
    require((starts, ends, switches[-1]) == ([0, 0, 2, 3, 3], [2, 2, 3, 5, 5], 2),
            "A-B-A interrupts both following and preceding strict windows")

    def rnd(position, stake, block):
        return Round(position, 0, 0, "REAL", Decimal(stake), Decimal(0), block)

    def sess(key, block):
        return Session("account", key, block[0].position, block[-1].position,
                       0, 0, "scope", "scope", 3600, (block,), ())

    first = tuple(rnd(i, 1, "earlier") for i in range(20))
    a, b = rnd(20, 1, "current"), rnd(21, 2, "current")
    later = tuple(rnd(i, 9, "current") for i in range(22, 31))
    sessions = (sess("before", first), sess("after", (a, b, *later)))
    games = {i: "B" for i in range(31)} | {20: "A"}
    comparison = compare_stakes(a.stake, b.stake, Q(1), same_game=False)
    item = Destination("adjacent_switch", "after", a, b, comparison)
    evidence = historical_context(sessions, games, [item], Q(1))[0]
    require(evidence["prior_count"] == 20 and evidence["prior_median_eur"] == 1
            and evidence["rounds_10_complete"] and evidence["rounds_10_median_eur"] == 9
            and evidence["rounds_10_delta_from_prior_median_eur"] == 8,
            "Historical median frozen across complete same-game persistence")
    appended = sess("future", (rnd(31, 200, "future"),))
    require(historical_context((*sessions, appended), games | {31: "B"}, [item], Q(1))[0] == evidence,
            "Future-append invariance for a completed window and prior reference")
    return {"hand_derived_cases": 7}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, default=RESTRICTED / "f1-game-aware-v1")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    start = monotonic()
    accepted_paths = preservation()
    control, common, selected, accounts, _, _ = verified_inputs()
    tables, history, manifest_sha, counts = structures(args.candidate, control, common, selected)
    rates = {name: Q(value) for name, value in tomllib.loads(checked_bytes(FX_PATH, FX_SHA).decode())["rates"].items()}
    hand_checks = synthetic()
    sampled = source_replay(tables, history, common, selected, accounts, rates)
    summaries = full_summary(tables, history, args.candidate, control, common)
    evidence = {
        "status": "independently_verified", "candidate_manifest_sha256": manifest_sha,
        "accepted_f1_manifest_sha256": FAMILY_SHA, "accepted_game_stake_manifest_sha256": GAME_SHA,
        "common_manifest_sha256": COMMON_SHA, "locked_split_sha256": LOCK_SHA,
        "accepted_preservation_paths": accepted_paths, "training_accounts": len(selected),
        "candidate_integrity": counts, "analytical_evidence": summaries, "sampled_training_sources": sampled,
        "synthetic_evidence": hand_checks, "historical_context_rows": len(history),
        "candidate_widths": {name: tables[name].num_columns-2 for name in ("states", "transitions")},
        "limits": (
            "Scalar source replay is limited to six deterministic Training histories. Full-cohort checks use published "
            "keys, cell parity, endpoint arithmetic, coverage, analytical tallies and hashes. Readiness check covers "
            "missingness, exact observed zeros, distinctness, constants and correlation denominators. No inference on "
            "causation, prospective availability or behavioral thresholds."
        ),
        "audit_source_sha256": digest(Path(__file__)), "wall_seconds": monotonic() - start, "material_findings": [],
    }
    with args.out.open("x") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps(evidence, sort_keys=True))


if __name__ == "__main__":
    main()
