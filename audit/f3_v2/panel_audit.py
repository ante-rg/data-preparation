"""Read-only independent verification of the approved F3 v2 bundle."""
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import file_digest, sha256
from itertools import combinations
import json
from pathlib import Path
import re
from statistics import median
import sys
import tomllib

from oracle import NS, fieldnames, reference_scores

ROOT = Path.cwd()
RAW = ROOT / "data/raw"
V1 = ROOT / "data/processed/f3_pilot"
REVIEW = ROOT / "data/processed/f3_review/vocabulary_review.json"
PKGS = ("p1", "p2")
POLICIES = (
    "original_contiguous", "original_bounded_gap", "extended_contiguous", "extended_bounded_gap",
)
QUOTAS = {"round_only": 60, "mixed_event": 30, "financial_only": 10}
RULES = {
    "DepositWithdraw": ("DEPOSIT", "WITHDRAWAL"),
    "UpdateBonusBalance": ("BONUS_CREDIT", "BONUS_DEBIT"),
    "FreeRound": ("FREE_SPIN_PAYOUT", None),
}
KNOWN = set(tomllib.loads((ROOT / "config/validation_v4.toml").read_text())["known_event_types"])
BARRIERS = set(tomllib.loads((ROOT / "config/eda_v4.toml").read_text())["additional_continuity_break_types"])


def load_json(path):
    return json.loads(path.read_text())


def rows(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        yield from csv.DictReader(stream)


def jsonl(path):
    with path.open() as stream:
        yield from map(json.loads, stream)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def timestamp_ns(value):
    fraction = re.search(r"T\d{2}:\d{2}:\d{2}[.,](\d+)", value)
    extra = int(fraction[1][:9].ljust(9, "0")[6:]) if fraction else 0
    time = datetime.fromisoformat(value).astimezone(timezone.utc)
    delta = time - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (86400 * delta.days + delta.seconds) * NS + delta.microseconds * 1000 + extra


def financial(row):
    typ = row["event_type"]
    if typ not in RULES:
        return None
    value = row["win_amount"] if typ == "FreeRound" else row["amount"]
    if not value or Decimal(value) == 0:
        return None
    return RULES[typ][0 if Decimal(value) > 0 else 1]


def compare_status(previous, current):
    return (current > previous) - (current < previous)


def round_token(event, previous, previous_gap):
    row, pos, time = event
    stake = Decimal(row["bet_amount"])
    payout = Decimal(row["win_amount"])
    source = row["funding_source"]
    outcome = {1: "WIN", 0: "BREAKEVEN", -1: "LOSS"}[compare_status(stake, payout)]
    added, unknown = [], []
    if previous is None or previous[0]["funding_source"] != source or Decimal(previous[0]["bet_amount"]) <= 0:
        unknown.append("STAKE")
    else:
        ratio = stake / Decimal(previous[0]["bet_amount"])
        added.append("STAKE_DECREASE" if ratio < Decimal(".95") else "STAKE_INCREASE" if ratio > Decimal("1.05")
                     else "STAKE_STABLE")
    if stake == 0:
        unknown.append("WIN")
    elif payout / stake >= 10:
        added.append("WIN_SIGNIFICANT")
    gap = None if previous is None else time - previous[2]
    if gap == 0:
        added.append("PACE_TIE")
    elif gap is None or not previous_gap:
        unknown.append("PACE")
    else:
        added.append("PACE_FASTER" if gap * 2 <= previous_gap else "PACE_SLOWER" if gap >= 2 * previous_gap
                     else "PACE_STEADY")
    return (f"ROUND_{outcome}_{source}", time, pos, tuple(added), tuple(unknown)), gap


def reconstruct(path):
    chunks, current = [], []
    last_order = None
    missing = zero = 0
    for position, row in enumerate(rows(path), 2):
        order = int(row["event_order"])
        kind = row["event_type"]
        if current and (order != last_order + 1 or kind not in KNOWN or kind in BARRIERS or kind.startswith("GameAction:")):
            chunks.append(current)
            current = []
        current.append((row, position, timestamp_ns(row["timestamp"])))
        last_order = order
        if kind in RULES:
            amount = row["win_amount"] if kind == "FreeRound" else row["amount"]
            missing += not amount
            zero += bool(amount) and Decimal(amount) == 0
    if current:
        chunks.append(current)

    coverage = Counter({
        "continuity_segments": len(chunks), "financial_events_missing_amount": missing,
        "financial_events_zero_amount": zero,
    })
    bridge_summary = Counter()
    sessions, details = [], []
    bridge_limit = 86400 * NS

    def emit(kind, prev, after, entries):
        bridge_rows = []
        for row, pos, at in entries:
            bridge_rows.append({
                "source_position": pos, "token": financial(row),
                "delay_after_previous_ns": None if prev is None else at - prev[2],
                "delay_before_next_ns": None if after is None else after[2] - at,
            })
        details.append({
            "kind": kind, "previous_round_position": None if prev is None else prev[1],
            "next_round_position": None if after is None else after[1],
            "elapsed_ns": None if prev is None or after is None else after[2] - prev[2],
            "financial_events": bridge_rows,
        })

    chunks_with_sessions = 0
    for chunk in chunks:
        rounds = [offset for offset, (row, _, _) in enumerate(chunk) if row["event_type"] == "ROUND"]
        finance_indices = [i for i, (row, _, _) in enumerate(chunk) if financial(row)]
        if not rounds:
            coverage["financial_only_segment_events"] += len(finance_indices)
            bridge_summary["financial_only_segments_with_finance"] += bool(finance_indices)
            bridge_summary["financial_events_without_anchor"] += len(finance_indices)
            continue

        chunks_with_sessions += 1
        boundaries = [0] + [i for i in range(1, len(rounds))
                            if chunk[rounds[i]][2] - chunk[rounds[i - 1]][2] > 1800 * NS] + [len(rounds)]
        extents = [(rounds[lo], rounds[hi - 1]) for lo, hi in zip(boundaries, boundaries[1:])]
        first, last = chunk[rounds[0]], chunk[rounds[-1]]
        leading = [chunk[i] for i in finance_indices if i < rounds[0]]
        trailing = [chunk[i] for i in finance_indices if i > rounds[-1]]
        for kind, anchor, options, which in (
            ("leading", first, leading, "before_next"), ("trailing", last, trailing, "after_previous"),
        ):
            coverage[f"{kind}_financial_events"] += len(options)
            inside = [record for record in options if abs(record[2] - anchor[2]) <= bridge_limit]
            bridge_summary[f"{kind}_anchored_financial_events"] += len(inside)
            bridge_summary[f"{kind}_unanchored_financial_events"] += len(options) - len(inside)
            bridge_summary[f"{kind}_finance_delay_{which}_ns"] += sum(abs(record[2] - anchor[2]) for record in inside)
            if inside and kind == "leading":
                emit("leading_censored", None, first, inside)

        for s, (start, end) in enumerate(extents):
            retained = []
            previous = previous_gap = None
            for event in chunk[start:end + 1]:
                row, pos, at = event
                if row["event_type"] == "ROUND":
                    token, previous_gap = round_token(event, previous, previous_gap)
                    previous = event
                    retained.append(token)
                    coverage["eligible_rounds"] += 1
                    for family in token[4]:
                        coverage[f"{family.lower()}_modifier_unavailable_rounds"] += 1
                elif token := financial(row):
                    retained.append((token, at, pos, (), ()))
                    coverage["retained_financial_events"] += 1
            sessions.append(retained)
            if s + 1 == len(extents):
                continue
            next_start = extents[s + 1][0]
            prev, after = chunk[end], chunk[next_start]
            between = [chunk[i] for i in finance_indices if end < i < next_start]
            coverage["between_session_financial_events"] += len(between)
            interval = after[2] - prev[2]
            if interval > bridge_limit:
                bridge_summary["long_session_gaps"] += 1
                bridge_summary["long_gap_financial_events"] += len(between)
                continue
            bridge_summary["paired_session_gaps"] += 1
            bridge_summary["paired_session_gaps_with_finance"] += bool(between)
            bridge_summary["paired_elapsed_ns"] += interval
            bridge_summary["paired_financial_events"] += len(between)
            for row, _, at in between:
                bridge_summary[f"paired_{financial(row).lower()}_events"] += 1
                bridge_summary["paired_finance_delay_after_previous_ns"] += at - prev[2]
                bridge_summary["paired_finance_delay_before_next_ns"] += after[2] - at
            emit("paired", prev, after, between)
        trailing_inside = [record for record in trailing if record[2] - last[2] <= bridge_limit]
        if trailing_inside:
            emit("trailing_censored", last, None, trailing_inside)
    coverage.update(round_sessions=len(sessions), retained_tokens=sum(map(len, sessions)))
    coverage["max_segment_tokens"] = max(map(len, sessions), default=0)
    bridge_summary["barrier_session_gaps"] = max(0, chunks_with_sessions - 1)
    return sessions, coverage, bridge_summary, details


def pattern(row):
    modifier = row["modifier"]
    return (tuple(row["tokens"]), -1 if modifier is None else row["modifier_position"], modifier or "")


def group(pattern_key):
    tokens = pattern_key[0]
    n_rounds = sum(token.startswith("ROUND_") for token in tokens)
    return "round_only" if n_rounds == len(tokens) else "mixed_event" if n_rounds else "financial_only"


def bounds(value):
    return {"min": min(value), "median": median(value), "max": max(value)} if value else None


def check_stability(item, indexed, full_selection, modal_limit):
    assert len(item["replicates"]) == 10
    assert set(row["accounts"] for row in item["replicates"]) == {154}
    assert set(item) >= {"jaccard", "replicates", "inclusion_counts"}
    inclusions = {pattern(row):row for row in item["inclusion_counts"]}
    assert len(inclusions) == len(item["inclusion_counts"])
    for p, row in inclusions.items():
        assert row["in_full_selection"] == (p in full_selection)
        assert 0 <= row["replicates"] <= 10 and row["inclusion_rate"] == row["replicates"] / 10
        # A subset cannot make absolute account support increase. Its floor is 10 here.
        assert not row["replicates"] or indexed[p] >= 10
    assert full_selection <= inclusions.keys()
    jacs = [row["jaccard_to_full"] for row in item["replicates"]]
    assert item["jaccard"] == bounds(jacs) and all(0 <= value <= 1 for value in jacs)
    included = sum(row["replicates"] for row in inclusions.values())
    intersections = sum(inclusions[p]["replicates"] for p in full_selection)
    if included == 10 * modal_limit and len(full_selection) == modal_limit:
        counts = [round(j * (2 * modal_limit) / (1 + j)) for j in jacs]
        assert intersections == sum(counts)
        for count, jac in zip(counts, jacs, strict=True):
            assert jac == count / (2 * modal_limit - count)


def telemetry(profile, bundle):
    for out in (profile, bundle):
        m = load_json(out / "provenance.json")
        jobs = m["mining_job_performance"]
        assert set(jobs) == set(POLICIES)
        assert set(m["artifacts_sha256"]) == {path.name for path in out.iterdir() if path.name != "provenance.json"}
        assert all(digest(out / name) == expected for name, expected in m["artifacts_sha256"].items())
        assert all(digest(ROOT / "src/gambling_research" / name) == expected for name, expected in m["source_code_sha256"].items())
        for job in jobs.values():
            assert 0 <= job["wall_seconds"] <= 600 and 0 < job["peak_rss_kib"] <= 2 * 1024**2
            assert 0 < job["address_space_limit_bytes"] <= 2 * 1024**3
        assert all("resources" not in s for s in load_json(out / "summary.json")["jobs"].values())
        assert m["accepted_v1_provenance_sha256"] == digest(V1 / "provenance.json")
        assert m["accepted_review_sha256"] == digest(REVIEW)
    prof, full = (load_json(item / "summary.json") for item in (profile, bundle))
    assert prof["profile_only"] and prof["accounts_by_split"] == {"discovery": 10}
    assert not full["profile_only"] and full["accounts_by_split"] == {"discovery": 192, "application": 48}
    return full


def expected_token_status(paths_by_key):
    output = {}
    for key, path in paths_by_key.items():
        output[key] = reconstruct(path)
    return output


def sample(paths, index, split, bridge):
    chosen = []
    for package in PKGS:
        for group_name in ("application", "discovery"):
            eligible = [key for key, row in index.items() if row["source_package"] == package
                        and split[key]["split"] == group_name]
            has_finance = [key for key in eligible if int(bridge[key]["paired_financial_events"]) > 0]
            chosen.append(min(has_finance or eligible, key=lambda k: (int(index[k]["observed_event_count"]), k)))
    return expected_token_status({key: paths[key] for key in chosen})


def check(profile, bundle):
    result = telemetry(profile, bundle)
    v1_index = {row["observation_id"]: row for row in rows(V1 / "observation_index.csv")
                if float(row["session_gap_minutes"]) == 30}
    v1_splits = {row["observation_id"]: row["split"] for row in rows(V1 / "split_assignments.csv")
                 if row["observation_id"] in v1_index}
    idx = {row["observation_id"]:row for row in rows(bundle / "observation_index.csv")}
    split = {row["observation_id"]:row for row in rows(bundle / "split_assignments.csv")}
    assert list(idx) == list(split) == list(v1_index) and len(idx) == 240
    assert all(row == {col: val for col, val in v1_index[key].items() if col != "player_id"} for key, row in idx.items())
    assert all(row["split"] == v1_splits[key] for key, row in split.items())
    assert Counter(row["split"] for row in split.values()) == {"discovery": 192, "application": 48}
    paths_by_player = {(package, row["player_id"]): RAW / package / row["file"]
                       for package in PKGS for row in rows(RAW / package / "account_currency.csv")}
    data = {key: paths_by_player[row["source_package"], row["player_id"]] for key,row in v1_index.items()}
    v1_manifest = load_json(V1 / "provenance.json")
    assert set(str(path.relative_to(RAW)) for path in data.values()) == v1_manifest["raw_input_sha256"].keys()
    assert all(int(split[key]["size_band"]) == v1_manifest["panel"]["size_bytes_band_by_selected_input"][
        str(path.relative_to(RAW))] for key, path in data.items())
    assert all(digest(path) == v1_manifest["raw_input_sha256"][str(path.relative_to(RAW))] for path in data.values())

    coverage = {row["observation_id"]: row for row in rows(bundle / "token_coverage.csv")}
    bridges = {row["observation_id"]: row for row in rows(bundle / "financial_bridge_summary.csv")}
    assert list(coverage) == list(bridges) == list(idx)
    spot = sample(data, idx, split, bridges)
    spot_bridges = defaultdict(list)
    for row in jsonl(bundle / "financial_bridges.jsonl"):
        key = row.pop("observation_id")
        assert key in idx
        if key in spot:
            spot_bridges[key].append(row)
    for key, (_, want_cov, want_bridge, want_detail) in spot.items():
        assert {col: int(count) for col, count in coverage[key].items() if col != "observation_id"} == {
            col: want_cov[col] for col in coverage[key] if col != "observation_id"}
        assert {col: int(count) for col, count in bridges[key].items() if col != "observation_id"} == {
            col: want_bridge[col] for col in bridges[key] if col != "observation_id"}
        assert spot_bridges[key] == want_detail

    frozen_voc = load_json(bundle / "vocabulary.json")
    schema = load_json(bundle / "feature_dictionary.json")
    assert len(frozen_voc) == 8 and len(schema["feature_sets"]) == 32
    assert "player_id" not in schema["features"]
    metric_names, cov_names = fieldnames()[:4], fieldnames()[4:]
    candidate_count = all_scores = checked_raw = 0
    v1_mat = list(rows(V1 / "pattern_presence_30m.csv"))
    old_candidates = {tuple(row["tokens"]): row["support_accounts"] for row in load_json(REVIEW)["by_gap"]["30"]["candidates"]}
    overall_coverage_rows = rows(bundle / "score_coverage.csv")
    for job in POLICIES:
        summary = result["jobs"][job]
        assert summary["eligible_discovery_accounts"] == 192
        assert summary["min_support_accounts"] == 10
        configs = summary["settings"]
        skips = configs["max_skips"]
        seconds = configs["max_seconds"]
        extended = configs["extended"]
        assert skips == (2 if "bounded_gap" in job else 0)
        assert seconds == (1800 if skips else None)
        assert extended == job.startswith("extended")
        candidates = list(jsonl(bundle / f"candidates_{job}.jsonl"))
        ranked = [pattern(row) for row in candidates]
        indexed = {pattern(row): row["support_accounts"] for row in candidates}
        assert len(ranked) == len(indexed) and all(0 < count <= 192 for count in indexed.values())
        assert ranked == sorted(indexed, key=lambda p: (-indexed[p], p))
        for row, p in zip(candidates, ranked):
            bases, offset, item = p
            assert 2 <= len(bases) <= 4
            assert row["category"] == group(p)
            assert (offset == -1 and not item) or (extended and 0 <= offset < len(bases) and item)
        assert summary["observed_patterns"] == len(candidates)
        assert summary["observed_by_category"] == dict(Counter(map(group, ranked)))
        candidate_count += len(candidates)
        if job == "original_contiguous":
            assert indexed == {(tokens, -1, ""): count for tokens, count in old_candidates.items()}
        eligible = [p for p in ranked if indexed[p] >= 10]
        assert summary["eligible_by_category"] == dict(Counter(map(group, eligible)))
        eligible_counts = Counter(map(group, eligible))
        portfolio_initial = {cat: min(quantity, eligible_counts[cat]) for cat,quantity in QUOTAS.items()}
        initial = {
            p for cat, n in portfolio_initial.items() for p in [q for q in eligible if group(q) == cat][:n]
        }
        refill = [p for p in eligible if p not in initial][:100 - len(initial)]
        portfolio = initial.union(refill)
        for kind in ("global", "portfolio"):
            policy = f"{job}_{kind}"
            variant = frozen_voc[policy]
            names = [row["name"] for row in variant["patterns"]]
            patterns = [pattern(row) for row in variant["patterns"]]
            assert patterns == (eligible[:100] if kind == "global" else [p for p in eligible if p in portfolio])
            assert len(names) == len(set(names)) <= 100
            assert [row["support_accounts"] for row in variant["patterns"]] == [indexed[p] for p in patterns]
            assert variant["settings"] == configs
            policy_summary = summary["portfolios"][kind]
            assert policy_summary["selected_by_category"] == dict(Counter(map(group, patterns)))
            assert policy_summary["selected"] == len(patterns)
            if kind == "portfolio":
                assert policy_summary["quota_selection"] == portfolio_initial
                assert policy_summary["global_refill"] == {cat: Counter(map(group, refill))[cat] for cat in QUOTAS}
            check_stability(policy_summary["stability"], indexed, set(patterns), len(names))
            matrices = []
            for metric in metric_names:
                name = f"{policy}_{metric}.csv"
                values = list(rows(bundle / name))
                assert [row["observation_id"] for row in values] == list(idx)
                columns = [f"{col}__{metric}" for col in names]
                assert schema["feature_sets"][name] == columns
                assert list(values[0]) == ["observation_id", *columns]
                matrices.append((columns, values))
            fractions = Counter()
            app_counts = {"support": Counter(), "breadth": [], "counts": Counter()}
            discovery_vectors = [set() for _ in names]
            common_scores = policy == "original_contiguous_global"
            for i, key in enumerate(idx):
                found = []
                for j, col in enumerate(names):
                    cov = next(overall_coverage_rows)
                    assert (cov["observation_id"], cov["policy"], cov["pattern"]) == (key, policy, col)
                    values = tuple(rows_by_account[i][columns[j]] for columns, rows_by_account in matrices)
                    p, n = (int(x) if x else None for x in values[:2])
                    f, s = (float(x) if x else None for x in values[2:])
                    structural, evaluable, unresolved, el_s, ev_s, match_s = (int(cov[field]) for field in cov_names)
                    assert structural >= evaluable >= 0 and structural == evaluable + unresolved
                    assert el_s >= ev_s >= match_s >= 0
                    assert (n is None) == (evaluable == 0)
                    assert n is None or (0 <= n <= evaluable and n >= match_s)
                    assert f == (n / evaluable if evaluable else None)
                    assert s == (match_s / ev_s if ev_s else None)
                    assert p == (1 if n else None if unresolved or not structural else 0)
                    assert (n or 0) >= match_s >= 0
                    if common_scores:
                        old_name = list(v1_mat[i])[j + 1]
                        assert values[0] == v1_mat[i][old_name]
                    if split[key]["split"] == "discovery" and p == 1:
                        discovery_vectors[j].add(key)
                    if key in spot:
                        found.append((p, n, f, s, structural, evaluable, unresolved, el_s, ev_s, match_s))
                    all_scores += 1
                if key in spot:
                    expected = reference_scores(spot[key][0], patterns, skips, seconds)
                    assert found == expected, (policy, "raw compare failed")
                    checked_raw += len(found)
            assert [len(v) for v in discovery_vectors] == [indexed[p] for p in patterns]
            pair_j = [(len(a & b), len(a | b)) for a,b in combinations(discovery_vectors, 2)]
            presence_breadth = [sum(key in mask for mask in discovery_vectors) for key in idx if split[key]["split"] == "discovery"]
            redundancy = policy_summary["redundancy"]
            assert redundancy["distinct_positive_support_vectors"] == len({frozenset(v) for v in discovery_vectors})
            assert redundancy["binary_pairs"] == len(pair_j)
            assert redundancy["identical_pairs"] == sum(a == b for a,b in pair_j)
            assert redundancy["pairs_jaccard_at_least_0_90"] == sum(10 * a >= 9 * b for a,b in pair_j)
            assert redundancy["account_breadth"] == bounds(presence_breadth)
    assert next(overall_coverage_rows, None) is None
    assert result["v1_control"] == {"candidates": len(old_candidates), "vocabulary_patterns": 100,
                                    "matched_presence_cells": 24000}
    return {
        "hash_verified_bundles": 2, "exact_alignment_rows": len(idx), "splits": Counter(v1_splits.values()),
        "frozen_policies": len(frozen_voc), "candidate_support_rows_checked": candidate_count,
        "score_and_denominator_rows_checked": all_scores, "raw_accounts_independently_reconstructed": len(spot),
        "raw_scores_independently_recomputed": checked_raw,
        "raw_bridge_records_independently_recomputed": sum(len(value[3]) for value in spot.values()),
        "v1_control_presence_cells": 24000, "discovery_redundancy_verified_policies": 8,
        "stability_internal_checks_replicates": 80,
    }


if __name__ == "__main__":
    print(json.dumps(check(Path(sys.argv[1]), Path(sys.argv[2])), indent=2))
