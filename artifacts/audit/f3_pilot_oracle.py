"""Reconstruct the bounded F3 panel and all exported cells from the source CSVs."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import tomllib


GAPS = (15, 30, 60)
ROOT = Path(".")
PANEL_SIZE = 24
FUNDS = {"REAL", "BONUS", "MIXED"}
FINANCIAL = {"DepositWithdraw", "UpdateBonusBalance", "FreeRound"}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def rows(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        yield from csv.DictReader(stream)


def compact_hash(value):
    return sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def choose_panel(raw):
    selected = {}
    roster = []
    for package in ("p1", "p2"):
        package_root = raw / package
        source_rows = list(rows(package_root / "account_currency.csv"))
        ranked = sorted(
            ((package_root / row["file"]).stat().st_size, row["player_id"], row)
            for row in source_rows
        )
        roster.extend(([package, player], size) for size, player, _ in ranked)
        cutpoints = [stratum * len(ranked) // 5 for stratum in range(6)]
        choices = []
        for band_number, (first, last) in enumerate(zip(cutpoints, cutpoints[1:]), 1):
            band = sorted(ranked[first:last],
                          key=lambda item: (compact_hash(("f3-panel-v1", package, item[1])), item[1]))
            choices.extend((band_number, row) for _, _, row in band[:PANEL_SIZE])
        assert len(choices) == 120
        ordered = sorted(choices, key=lambda item: (compact_hash(("f3-split-v1", package, item[1]["player_id"])),
                                                   item[1]["player_id"]))
        for rank, (band_number, row) in enumerate(ordered):
            selected[(package, row["player_id"])] = (
                package_root / row["file"], row["currency"], "discovery" if rank < 96 else "application", band_number
            )
    return selected, compact_hash(roster)


def parse_events(path, known, barriers):
    groups = [[]]
    last_order = None
    total_count = 0
    round_count = 0
    missing_finance = 0
    zero_finance = 0
    first_timestamp = last_timestamp = None
    for line in rows(path):
        total_count += 1
        timestamp = datetime.fromisoformat(line["timestamp"]).astimezone(timezone.utc)
        fractional_time = re.search(r"T[0-9:]+[.,](\d+)", line["timestamp"])
        assert fractional_time is None or not fractional_time[1][6:].strip("0")
        assert last_timestamp is None or last_timestamp <= timestamp
        if first_timestamp is None:
            first_timestamp = timestamp
        last_timestamp = timestamp
        order = int(line["event_order"])
        kind = line["event_type"]
        if total_count > 1 and ((order != last_order + 1) or kind.startswith("GameAction:")
                                or kind not in known or kind in barriers):
            groups.append([])
        last_order = order
        if kind == "ROUND":
            round_count += 1
            stake, payout = Decimal(line["bet_amount"]), Decimal(line["win_amount"])
            funding = line["funding_source"]
            assert payout >= 0 and stake >= 0 and funding in FUNDS and line["game_id"].strip()
            outcome = "LOSS" if payout < stake else "WIN" if payout > stake else "BREAKEVEN"
            token = f"ROUND_{outcome}_{funding}"
        elif kind in FINANCIAL:
            raw_value = line["win_amount"] if kind == "FreeRound" else line["amount"]
            if not raw_value:
                missing_finance += 1
                continue
            value = Decimal(raw_value)
            if value == 0:
                zero_finance += 1
                continue
            if kind == "FreeRound":
                assert value > 0
                token = "FREE_SPIN_PAYOUT"
            elif kind == "DepositWithdraw":
                token = "DEPOSIT" if value > 0 else "WITHDRAWAL"
            else:
                token = "BONUS_CREDIT" if value > 0 else "BONUS_DEBIT"
        else:
            continue
        groups[-1].append((timestamp, token, kind == "ROUND"))
    meta = (first_timestamp, last_timestamp, total_count, round_count)
    return groups, meta, missing_finance, zero_finance


def window_tokens(groups, gap, event_count, rounds, missing_finance, zero_finance):
    sessions = []
    retained_finance = leading = trailing = between = financial_only = 0
    cutoff = timedelta(minutes=gap)
    for group in groups:
        round_positions = [i for i, (_, _, is_round) in enumerate(group) if is_round]
        if not round_positions:
            financial_only += len(group)
            continue
        leading += round_positions[0]
        trailing += len(group) - 1 - round_positions[-1]
        start = previous = round_positions[0]
        for position in round_positions[1:]:
            if group[position][0] - group[previous][0] > cutoff:
                sessions.append(tuple(token for _, token, _ in group[start:previous + 1]))
                between += position - previous - 1
                start = position
            previous = position
        sessions.append(tuple(token for _, token, _ in group[start:previous + 1]))
    tokens_retained = sum(map(len, sessions))
    retained_finance = tokens_retained - rounds
    return sessions, dict(
        eligible_rounds=rounds, round_sessions=len(sessions), continuity_segments=len(groups),
        retained_tokens=tokens_retained, retained_financial_events=retained_finance,
        leading_financial_events=leading, between_session_financial_events=between,
        trailing_financial_events=trailing, financial_only_segment_events=financial_only,
        financial_events_missing_amount=missing_finance, financial_events_zero_amount=zero_finance,
        max_segment_tokens=max(map(len, sessions), default=0),
    )


def observed_patterns(sessions):
    return {
        tuple(tokens[position:position + size])
        for tokens in sessions
        for position in range(len(tokens))
        for size in (2, 3, 4)
        if position + size <= len(tokens)
    }


def panel_checks(output, raw, reference):
    provenance = json.loads((output / "provenance.json").read_text())
    artifacts = provenance["artifacts_sha256"]
    assert set(artifacts) == {path.name for path in output.iterdir() if path.name != "provenance.json"}
    assert all(digest(output / name) == value for name, value in artifacts.items())

    panel, roster = choose_panel(raw)
    assert provenance["panel"]["roster_sha256"] == roster
    assert provenance["panel"]["size_bytes_band_by_selected_input"] == {
        path.relative_to(raw).as_posix(): band for path, _, _, band in panel.values()
    }
    assert provenance["raw_input_sha256"] == {
        path.relative_to(raw).as_posix(): digest(path) for path, _, _, _ in panel.values()
    }
    assert all(digest(raw / name) == value for name, value in provenance["source_metadata_sha256"].items())
    assert {"p1/README.md", "p2/README.md", "p1/account_currency.csv", "p2/account_currency.csv"} <= set(
        provenance["source_metadata_sha256"]
    )
    assert provenance["vocabulary_sha256"] == artifacts["vocabulary.json"]
    for name, value in provenance["source_code_sha256"].items():
        assert digest(Path("src/gambling_research") / name) == value
    reference_rows = {
        row["observation_id"]: row
        for row in rows(reference)
        if (row["source_package"], row["player_id"]) in panel
    }
    observation_rows = list(rows(output / "observation_index.csv"))
    assert len(observation_rows) == 720
    new_index = {row["observation_id"]: row for row in observation_rows}
    assert new_index == reference_rows
    assert list(new_index) == list(reference_rows)
    split_rows = list(rows(output / "split_assignments.csv"))
    coverage_rows = list(rows(output / "coverage.csv"))
    assert [row["observation_id"] for row in split_rows] == list(new_index)
    assert [row["observation_id"] for row in coverage_rows] == list(new_index)
    for row in split_rows:
        index_row = new_index[row["observation_id"]]
        assert row["split"] == panel[(index_row["source_package"], index_row["player_id"])][2]
    for split, count in (("discovery", 576), ("application", 144)):
        assert sum(row["split"] == split for row in split_rows) == count

    known = set(tomllib.loads((ROOT / "config/validation_v4.toml").read_text())["known_event_types"])
    barriers = set(tomllib.loads((ROOT / "config/eda_v4.toml").read_text())["additional_continuity_break_types"])
    seen = {}
    covered = {}
    supports = defaultdict(Counter)
    eligible = Counter()
    for (package, player), (path, currency, split, _) in panel.items():
        groups, (first, last, events, rounds), missing, zero = parse_events(path, known, barriers)
        for gap in GAPS:
            observation_id = compact_hash((package, player, "full_history", first.isoformat(), last.isoformat(),
                                           float(gap)))
            index_row = new_index[observation_id]
            assert index_row["currency"] == currency
            assert int(index_row["observed_event_count"]) == events
            assert int(index_row["observed_round_count"]) == rounds
            sessions, counts = window_tokens(groups, gap, events, rounds, missing, zero)
            patterns = observed_patterns(sessions)
            seen[observation_id] = (counts["max_segment_tokens"], patterns)
            covered[observation_id] = counts
            if split == "discovery" and counts["max_segment_tokens"] >= 2:
                eligible[gap] += 1
                supports[gap].update(patterns)

    for row in coverage_rows:
        counts = covered[row["observation_id"]]
        differences = {name: (count, int(row[name])) for name, count in counts.items() if count != int(row[name])}
        assert not differences, differences

    vocabulary_document = json.loads((output / "vocabulary.json").read_text())
    vocabulary = vocabulary_document["by_gap_minutes"]
    assert vocabulary_document["parameters"] | {
        "min_length": 2, "max_length": 4, "min_fraction": 0.05, "min_accounts": 10, "limit": 100
    } == vocabulary_document["parameters"]
    summary = json.loads((output / "summary.json").read_text())
    assert summary["accounts"] == 240
    assert summary["observations"] == 720
    assert summary["accounts_by_split"] == {"discovery": 192, "application": 48}
    dictionary = json.loads((output / "feature_dictionary.json").read_text())
    assert dictionary["identifier"] == {"name": "observation_id", "role": "identifier", "use_as_predictor": False}
    assignments = {item["observation_id"]: item["split"] for item in split_rows}
    totals = {}
    for gap in GAPS:
        cutoff = max(10, (eligible[gap] + 19) // 20)
        passing = sorted(
            ((tokens, support) for tokens, support in supports[gap].items() if support >= cutoff),
            key=lambda value: (-value[1], value[0]),
        )
        passing_financial = [support for tokens, support in passing
                             if any(not token.startswith("ROUND_") for token in tokens)]
        independently_ranked = passing[:100]
        result = vocabulary[str(gap)]
        assert result["eligible_discovery_accounts"] == eligible[gap]
        by_name = {item["name"]: tuple(item["tokens"]) for item in result["patterns"]}
        assert [(tuple(item["tokens"]), item["support_accounts"]) for item in result["patterns"]] == independently_ranked
        table_name = f"pattern_presence_{gap}m"
        assert dictionary["feature_sets"][table_name] == list(by_name)
        for name, pattern in by_name.items():
            assert dictionary["features"][name]["role"] == "predictor"
            assert dictionary["features"][name]["pattern"] == list(pattern)
        matrix = list(rows(output / f"{table_name}.csv"))
        expected_ids = [row["observation_id"] for row in observation_rows if float(row["session_gap_minutes"]) == gap]
        assert [row["observation_id"] for row in matrix] == expected_ids
        scores = Counter()
        by_split = defaultdict(Counter)
        for row in matrix:
            assert list(row) == ["observation_id", *by_name]
            key = row["observation_id"]
            longest, present = seen[key]
            counts = by_split[assignments[key]]
            counts["observations"] += 1
            counts["observations_eligible_for_min_length"] += longest >= 2
            counts["observations_with_match"] += any(pattern in present for pattern in by_name.values())
            for name, pattern in by_name.items():
                expected = "" if longest < len(pattern) else str(int(pattern in present))
                assert row[name] == expected
                scores[expected] += 1
                counts[{"": "blank_cells", "0": "absent_cells", "1": "present_cells"}[expected]] += 1
        for split, counts in by_split.items():
            reported = summary["by_gap_minutes"][str(gap)]["split"][split]
            keys = ("observations", "observations_eligible_for_min_length", "observations_with_match",
                    "blank_cells", "absent_cells", "present_cells")
            assert {key: counts[key] for key in keys} == {key: reported[key] for key in keys}
        totals[gap] = dict(eligible_discovery_accounts=eligible[gap], vocabulary=len(by_name),
                           rows=len(matrix), blank=scores[""], zero=scores["0"], one=scores["1"],
                           eligible_pre_cap=len(passing), eligible_financial_pre_cap=len(passing_financial),
                           best_eligible_financial_support=max(passing_financial, default=0),
                           lowest_retained_support=independently_ranked[-1][1] if independently_ranked else None)
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--reference", type=Path, default=Path("data/processed/features/observation_index.csv"))
    args = parser.parse_args()
    result = panel_checks(args.output, args.raw, args.reference)
    print(json.dumps(result, sort_keys=True))
