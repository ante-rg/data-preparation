"""Reproduce aggregate measures from the approved F3 pilot and provider CSVs."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from itertools import combinations
import json
from pathlib import Path
import re
import statistics
import tomllib

from f3_pilot_oracle import GAPS, choose_panel, panel_checks, rows

CATEGORIES = ("round_only", "financial_only", "mixed")
FINANCE_FIELDS = (
    "retained_financial_events",
    "leading_financial_events",
    "between_session_financial_events",
    "trailing_financial_events",
    "financial_only_segment_events",
)


def distribution(values):
    counts = sorted(values)
    if not counts:
        return None
    if len(counts) == 1:
        q1 = median = q3 = counts[0]
    else:
        q1, median, q3 = statistics.quantiles(counts, n=4, method="inclusive")
    return {
        "n": len(counts), "min": counts[0], "q1": q1, "median": median,
        "q3": q3, "max": counts[-1], "mean": statistics.mean(counts),
    }


def category(tokens):
    rounds = sum(token.startswith("ROUND_") for token in tokens)
    if rounds == len(tokens):
        return "round_only"
    return "mixed" if rounds else "financial_only"


def timeline(path, known, barriers):
    segments = [[]]
    previous_order = None
    for position, row in enumerate(rows(path)):
        event = row["event_type"]
        order = int(row["event_order"])
        if previous_order is not None and (
            order != previous_order + 1 or event not in known or event in barriers or event.startswith("GameAction:")
        ):
            segments.append([])
        previous_order = order
        if event == "ROUND":
            stake, payout = Decimal(row["bet_amount"]), Decimal(row["win_amount"])
            funding = row["funding_source"]
            assert funding in {"REAL", "BONUS", "MIXED"} and payout >= 0 and stake >= 0 and row["game_id"].strip()
            outcome = "LOSS" if payout < stake else "WIN" if payout > stake else "BREAKEVEN"
            token = f"ROUND_{outcome}_{funding}"
        elif event in {"DepositWithdraw", "UpdateBonusBalance", "FreeRound"}:
            amount = row["win_amount"] if event == "FreeRound" else row["amount"]
            if not amount or not (amount := Decimal(amount)):
                continue
            if event == "FreeRound":
                assert amount > 0
                token = "FREE_SPIN_PAYOUT"
            elif event == "DepositWithdraw":
                token = "DEPOSIT" if amount > 0 else "WITHDRAWAL"
            else:
                token = "BONUS_CREDIT" if amount > 0 else "BONUS_DEBIT"
        else:
            continue
        fractional = re.search(r"T[0-9:]+[.,](\d+)", row["timestamp"])
        assert fractional is None or not fractional[1][6:].strip("0")
        at = datetime.fromisoformat(row["timestamp"]).astimezone(timezone.utc)
        segments[-1].append((position, at, token))
    return segments


def session_envelopes(segments, gap):
    sessions = []
    for segment in segments:
        round_positions = [index for index, (_, _, token) in enumerate(segment) if token.startswith("ROUND_")]
        if not round_positions:
            continue
        start = previous = round_positions[0]
        for current in round_positions[1:]:
            if segment[current][1] - segment[previous][1] > gap:
                sessions.append(segment[start:previous + 1])
                start = current
            previous = current
        sessions.append(segment[start:previous + 1])
    return sessions


def encode_patterns(sessions):
    all_observed = set()
    original_adjacent = set()
    windows = Counter()
    skipped_windows = Counter()
    for session in sessions:
        tokens = tuple(token for _, _, token in session)
        positions = tuple(position for position, _, _ in session)
        for length in (2, 3, 4):
            for start in range(len(session) - length + 1):
                pattern = tokens[start:start + length]
                all_observed.add(pattern)
                windows[length] += 1
                if positions[start + length - 1] - positions[start] == length - 1:
                    original_adjacent.add(pattern)
                else:
                    skipped_windows[length] += 1
    return all_observed, original_adjacent, windows, skipped_windows


def entries(patterns, masks):
    return [{"tokens": tokens, "support_accounts": masks[tokens].bit_count()} for tokens in patterns]


def pair_redundancy(patterns, masks):
    nonempty_union = []
    exact = near = nested = nested_exact = nested_near = 0
    for left, right in combinations(patterns, 2):
        a, b = masks[left], masks[right]
        similarity = (a & b).bit_count() / (a | b).bit_count()
        nonempty_union.append(similarity)
        equal = a == b
        high = similarity >= 0.9
        exact += equal
        near += high
        shorter, longer = (left, right) if len(left) < len(right) else (right, left)
        is_nested = len(shorter) < len(longer) and any(
            longer[start:start + len(shorter)] == shorter for start in range(len(longer) - len(shorter) + 1)
        )
        if is_nested:
            nested += 1
            nested_exact += equal
            nested_near += high
    return {
        "pair_count": len(nonempty_union), "distinct_binary_vectors": len({masks[p] for p in patterns}),
        "jaccard": distribution(nonempty_union), "equal_vectors": exact, "jaccard_at_least_0_90": near,
        "direct_substring_pairs": nested, "substring_pairs_equal": nested_exact,
        "substring_pairs_jaccard_at_least_0_90": nested_near,
    }


def report_gap(gap, support, strict, account_bands, account_maxima, verified_output):
    eligible_mask = sum(
        1 << i for i, longest in enumerate(account_maxima)
        if longest[gap] >= 2
    )
    eligible_accounts = eligible_mask.bit_count()
    threshold = max(10, (eligible_accounts + 19) // 20)
    ranked = sorted(support, key=lambda p: (-support[p].bit_count(), p))
    qualifying = [p for p in ranked if support[p].bit_count() >= threshold]
    retained = qualifying[:100]
    expected = verified_output[str(gap)]
    assert expected["eligible_discovery_accounts"] == eligible_accounts
    assert entries(retained, support) == [
        {"tokens": tuple(row["tokens"]), "support_accounts": row["support_accounts"]}
        for row in expected["patterns"]
    ]
    groups = {"observed": ranked, "support_eligible": qualifying,
              "retained": retained, "support_eligible_excluded": qualifying[100:]}
    composition = {}
    for scope, patterns in groups.items():
        members = {kind: [p for p in patterns if category(p) == kind] for kind in CATEGORIES}
        composition[scope] = {
            kind: {
                "count": len(items),
                "by_length": dict(sorted(Counter(map(len, items)).items())),
                "support": distribution(support[p].bit_count() for p in items),
                "top_three": entries(items[:3], support),
                "matching_accounts": _or(support[p] for p in items).bit_count(),
                "eligible_pattern_count_per_account": distribution(
                    sum((support[p] >> i) & 1 for p in items)
                    for i, longest in enumerate(account_maxima) if longest[gap] >= 2
                ),
            }
            for kind, items in members.items()
        }
    counts = [sum((support[p] >> i) & 1 for p in retained) for i, _ in enumerate(account_maxima)]
    return {
        "eligible_discovery_accounts": eligible_accounts, "threshold": threshold,
        "candidates": entries(ranked, support),
        "composition": composition,
        "retained_redundancy": pair_redundancy(retained, support),
        "support_eligible_redundancy": pair_redundancy(qualifying, support),
        "retained_accounts_by_size_band": {
            band: distribution(count for i, count in enumerate(counts) if account_bands[i] == band)
            for band in sorted(set(account_bands))
        },
        "retained_patterns_never_strictly_adjacent": sum(p not in strict for p in retained),
        "retained_support_losing_any_accounts_under_original_adjacency": sum(support[p] != strict.get(p, 0) for p in retained),
        "eligible_patterns_never_strictly_adjacent": sum(p not in strict for p in qualifying),
        "reduced_eligibility_under_original_adjacency": {
            kind: sum(strict.get(p, 0).bit_count() < threshold for p in qualifying if category(p) == kind)
            for kind in CATEGORIES
        },
    }


def _or(values):
    aggregate = 0
    for value in values:
        aggregate |= value
    return aggregate


def financial_coverage(output):
    observations = {r["observation_id"]: float(r["session_gap_minutes"]) for r in rows(output / "observation_index.csv")}
    discovery = {r["observation_id"] for r in rows(output / "split_assignments.csv") if r["split"] == "discovery"}
    counts = defaultdict(list)
    for row in rows(output / "coverage.csv"):
        observation = row["observation_id"]
        if observation in discovery:
            counts[observations[observation]].append({name: int(row[name]) for name in FINANCE_FIELDS})
    return {
        int(gap): {
            "by_category": {
                field: {
                    "events": sum(row[field] for row in accounts),
                    "accounts_with_event": sum(row[field] > 0 for row in accounts),
                }
                for field in FINANCE_FIELDS
            },
            "any_excluded_accounts": sum(any(row[field] for field in FINANCE_FIELDS[1:]) for row in accounts),
            "token_eligible_events": sum(sum(row.values()) for row in accounts),
            "excluded_events": sum(sum(row[field] for field in FINANCE_FIELDS[1:]) for row in accounts),
        }
        for gap, accounts in counts.items()
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pilot", type=Path, default=Path("data/processed/f3_pilot"))
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--reference", type=Path, default=Path("data/processed/features/observation_index.csv"))
    args = parser.parse_args()
    checks = panel_checks(args.pilot, args.raw, args.reference)
    panel, _ = choose_panel(args.raw)
    known = set(tomllib.loads(Path("config/validation_v4.toml").read_text())["known_event_types"])
    barriers = set(tomllib.loads(Path("config/eda_v4.toml").read_text())["additional_continuity_break_types"])
    support = {gap: defaultdict(int) for gap in GAPS}
    strict = {gap: defaultdict(int) for gap in GAPS}
    windows = {gap: Counter() for gap in GAPS}
    skipped = {gap: Counter() for gap in GAPS}
    account_maxima = []
    account_bands = []
    for path, _, split, band in panel.values():
        if split != "discovery":
            continue
        bit = 1 << len(account_maxima)
        account_bands.append(band)
        segments = timeline(path, known, barriers)
        longest = {}
        for gap in GAPS:
            sessions = session_envelopes(segments, timedelta(minutes=gap))
            longest[gap] = max(map(len, sessions), default=0)
            patterns, original_adjacent, total, not_adjacent = encode_patterns(sessions)
            windows[gap].update(total)
            skipped[gap].update(not_adjacent)
            for p in patterns:
                support[gap][p] |= bit
            for p in original_adjacent:
                strict[gap][p] |= bit
        account_maxima.append(longest)
    vocab = json.loads((args.pilot / "vocabulary.json").read_text())["by_gap_minutes"]
    result = {
        "panel_reverification": checks,
        "units": "discovery accounts unless explicitly counted as events, patterns, pairs or start windows",
        "quartiles": "inclusive linear interpolation",
        "financial_coverage_discovery": financial_coverage(args.pilot),
        "by_gap": {
            gap: report_gap(gap, support[gap], strict[gap], account_bands, account_maxima, vocab)
            | {
                "discovery_accounts_scoreable_by_length": {
                    length: sum(maxima[gap] >= length for maxima in account_maxima) for length in (2, 3, 4)
                },
                "retained_timeline_start_windows": windows[gap],
                "start_windows_skipping_source_rows": {length: skipped[gap][length] for length in (2, 3, 4)},
            }
            for gap in GAPS
        },
    }
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
