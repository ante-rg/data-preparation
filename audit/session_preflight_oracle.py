"""Independent scalar verification of the v4 session architecture preflight."""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import file_digest, sha256
from itertools import groupby, pairwise
import json
from math import isclose
from pathlib import Path
import re
import tomllib
from typing import NamedTuple


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("p1", "p2")
BILLION = 10**9
MINUTE = 60 * BILLION
HOUR = 60 * MINUTE
FUNDS = ("REAL", "BONUS", "MIXED")
LENGTHS = (8, 24, 40, 48, 79)
ACTIVATION = "selfexclusevOn"
AMBIGUOUS = {
    "WithdrawalReserved", "WithdrawalCancelled", "WithdrawalCorrection",
    "UnattributedWithdrawalCorrection", "LockedWithdrawals",
    "TournamentFee", "TournamentPrize", "FreeRound", "BetRefund",
}
SIGNALS = ("stake", "net_result", "stake_change", "inter_round_seconds", "payout_ratio")


class Row(NamedTuple):
    time: int
    kind: str
    order: int
    funding: str | None = None
    stake: Decimal | None = None
    payout: Decimal | None = None
    amount: Decimal | None = None


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def file_hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def utc_ns(text):
    ending = re.search(r"(?:\.(\d+))?(?:Z|\+00:00)$", text)
    assert ending is not None
    digits = ending[1] or ""
    assert not digits[9:].strip("0")
    delta = datetime.fromisoformat(text).replace(microsecond=0) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * BILLION + int(digits[:9].ljust(9, "0"))


def read_rows(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        for raw in csv.DictReader(stream):
            order = int(raw["event_order"])
            at = utc_ns(raw["timestamp"])
            kind = raw["event_type"]
            if kind == "ROUND":
                assert all(raw[name].strip() for name in ("player_id", "event_id", "game_id"))
                funding = raw["funding_source"]
                stake, payout = (Decimal(raw[name]) for name in ("bet_amount", "win_amount"))
                assert funding in FUNDS and stake.is_finite() and payout.is_finite() and min(stake, payout) >= 0
                yield Row(at, kind, order, funding, stake, payout)
            elif kind == "DepositWithdraw":
                amount = Decimal(raw["amount"])
                assert amount.is_finite()
                yield Row(at, kind, order, amount=amount)
            else:
                yield Row(at, kind, order)


def flags(rows, known, configured):
    """Shared policy bit values verified against independently classified raw cases."""
    result = {}
    for i, row in enumerate(rows):
        residual = row.kind.startswith("GameAction:")
        diagnosed = (
            bool(i and rows[i - 1].order + 1 != row.order),
            residual,
            row.kind not in known and not residual,
            row.kind in configured,
            row.kind == "ROUND" and row.funding is None,
        )
        mask = sum(2**bit for bit, present in enumerate(diagnosed) if present)
        if mask:
            result[i] = mask
    return result


def divide(indices, split):
    groups = []
    for i in indices:
        if not groups or split(groups[-1][-1], i):
            groups.append([])
        groups[-1].append(i)
    return groups


def oracle_topology(rows, known, configured):
    barriers = flags(rows, known, configured)
    boundaries = sorted(barriers)
    segments = [bisect_right(boundaries, i) for i in range(len(rows))]
    rounds = [i for i, row in enumerate(rows) if row.funding is not None]
    def finance(i):
        return rows[i].kind == "DepositWithdraw" and bool(rows[i].amount)
    active = [i for i, row in enumerate(rows) if row.funding is not None or finance(i)]
    def split(i, j):
        return segments[i] != segments[j] or rows[j].time - rows[i].time > HOUR
    groups = divide(active, split)
    round_groups = divide(rounds, split)
    activity_by_row = {i: a for a, part in enumerate(groups) for i in part}
    comparator = [(part[0], part[-1], activity_by_row[part[0]], len(part)) for part in round_groups]
    blocks = [(tuple(block), activity_by_row[part[0]], i, fund)
              for i, part in enumerate(round_groups)
              for fund, indices in groupby(part, key=lambda j: rows[j].funding)
              for block in [list(indices)]]
    sessions = []
    for s, part in enumerate(groups):
        start, stop = part[0], part[-1]
        seg = segments[start]
        same_prior = s > 0 and segments[groups[s - 1][-1]] == seg
        same_next = s + 1 < len(groups) and segments[groups[s + 1][0]] == seg
        begin = boundaries[seg - 1] if seg else 0
        end = boundaries[seg] if seg < len(boundaries) else len(rows)

        def admissible_witness(i):
            return barriers.get(i, 0) in (0, 1) and rows[i].kind != ACTIVATION
        before = next((i for i in range(begin, start) if admissible_witness(i)
                       and rows[start].time - rows[i].time > HOUR), None)
        after = next((i for i in range(stop + 1, end) if admissible_witness(i)
                      and rows[i].time - rows[stop].time > HOUR), None)
        left = groups[s - 1][-1] if same_prior else before
        left_break = begin if not same_prior and seg else None
        right_break = end if not same_next and end < len(rows) else None
        state = lambda witness, barrier: (
            "inactivity" if witness is not None else "continuity" if barrier is not None else "history_edge")
        sessions.append((start, stop, seg, sum(rows[i].funding is not None for i in part),
                         sum(finance(i) for i in part),
                         tuple(j for j, r in enumerate(comparator) if r[2] == s),
                         tuple(j for j, b in enumerate(blocks) if b[1] == s),
                         state(left, left_break), state(after, right_break), left, after, left_break, right_break))
    return sessions, comparator, blocks, barriers


def observed_topology(topology):
    sessions = [(s.first, s.last, s.segment, s.rounds, s.financial, tuple(s.round_sessions), tuple(s.blocks),
                 s.left_boundary, s.right_boundary, s.left_witness, s.right_witness,
                 s.left_barrier, s.right_barrier) for s in topology.sessions]
    comparator = [(s.first, s.last, s.session, s.rounds) for s in topology.round_sessions]
    blocks = [(tuple(b.round_indices), b.session, b.round_session, b.funding) for b in topology.blocks]
    return sessions, comparator, blocks, topology.barrier_reasons


def scalar_signals(rows, indices):
    stakes = [rows[i].stake for i in indices]
    payouts = [rows[i].payout for i in indices]
    times = [rows[i].time for i in indices]
    return {
        "stake": list(map(float, stakes)),
        "net_result": [float(p - s) for p, s in zip(payouts, stakes, strict=True)],
        "stake_change": [None] + [float((b - a) / a) if a else None for a, b in pairwise(stakes)],
        "inter_round_seconds": [None] + [b - a for a, b in pairwise(times)],
        "payout_ratio": [float(p / s) if s else None for p, s in zip(payouts, stakes, strict=True)],
    }


def scalar_runs(values):
    return [(len(part), len(set(part)) > 1)
            for valid, group in groupby(values, key=lambda value: value is not None)
            if valid for part in [list(group)]]


def oracle_f2(rows, blocks, counts, histograms):
    pooled = defaultdict(set)
    for funding in FUNDS:
        owned = [(p, s) for p, s, _, f in blocks if f == funding]
        if not owned:
            continue
        counts[f"f2/{funding}/sessions_with_rounds"] = len({s for _, s in owned})
        by_signal = defaultdict(list)
        for indices, session in owned:
            for signal, values in scalar_signals(rows, indices).items():
                by_signal[signal].append((session, values, scalar_runs(values)))
        for signal in SIGNALS:
            prefix = f"f2/{funding}/{signal}"
            items = by_signal[signal]
            lengths = [(n, varies, s, b) for b, (s, _, runs) in enumerate(items) for n, varies in runs]
            n_blocks = len(items)
            missing = sum(v is None for _, seq, _ in items for v in seq)
            block_starts = n_blocks if signal in ("stake_change", "inter_round_seconds") else 0
            counts.update({f"{prefix}/{key}": val for key, val in {
                "source_blocks": n_blocks,
                "blocks_with_valid_samples": sum(bool(runs) for _, _, runs in items),
                "blocks_without_valid_samples": sum(not runs for _, _, runs in items),
                "observed_samples": sum(n for n, *_ in lengths),
                "missing_samples": missing,
                "undefined_samples_at_block_start": block_starts,
                "other_undefined_samples": missing - block_starts,
                "valid_runs": len(lengths),
                "constant_runs": sum(not varies for _, varies, *_ in lengths),
                "nonconstant_runs": sum(varies for _, varies, *_ in lengths),
                "blocks_split_by_missing": sum(len(runs) > 1 for _, _, runs in items),
                "extra_runs_from_missing": sum(max(0, len(runs) - 1) for _, _, runs in items),
            }.items()})
            histograms[f"{prefix}/valid_run_lengths"].update(n for n, *_ in lengths)
            histograms[f"{prefix}/nonconstant_run_lengths"].update(n for n, varying, *_ in lengths if varying)
            varying_sessions = {}
            for length in LENGTHS:
                for feature, candidate in (("structural", lambda flag: True), ("nonconstant", bool)):
                    eligible = [(session, block) for n, varies, session, block in lengths
                                if n >= length and candidate(varies)]
                    sessions = {s for s, _ in eligible}
                    if feature == "nonconstant":
                        varying_sessions[length] = len(sessions)
                    pooled[funding, feature, length].update(sessions)
                    pooled["all", feature, length].update(sessions)
                    for level, val in (("runs", len(eligible)), ("sessions", len(sessions)),
                                       ("blocks", len({b for _, b in eligible}))):
                        counts[f"{prefix}/{feature}_{level}_ge_{length}"] = val
            for length in LENGTHS:
                group_counts = (varying_sessions[length], varying_sessions[max(length, 40)],
                                varying_sessions[max(length, 79)])
                counts[f"{prefix}/finite_cell_ceiling_ge_{length}"] = 20 * group_counts[0] + sum(group_counts[1:])
    if blocks:
        counts["f2/all/sessions_with_rounds"] = len({s for _, s, *_ in blocks})
        for (funding, feature, length), sessions in pooled.items():
            counts[f"f2/{funding}/any_{feature}_sessions_ge_{length}"] = len(sessions)


def oracle_f4(rows, blocks, total_sessions, counts, histograms):
    for namespace, threshold in (("f4", HOUR), ("f4_30m", HOUR // 2)):
        fragments = [(session, fund, len(fragment) - 1)
                     for indices, session, _, fund in blocks
                     for fragment in divide(indices, lambda a, b: rows[b].time - rows[a].time > threshold)]
        for fund in (*FUNDS, "all"):
            prefix = f"{namespace}/{fund}"
            part = [(s, n) for s, f, n in fragments if fund == "all" or fund == f]
            model = [(s, n) for s, n in part if n >= 5]
            modeled_by_session = defaultdict(list)
            for s, n in model:
                modeled_by_session[s].append(n)
            histograms[f"{prefix}/sequences_per_session"].update(
                len(modeled_by_session[i]) for i in range(total_sessions))
            histograms[f"{prefix}/modeled_rounds_per_session"].update(
                sum(modeled_by_session[i]) for i in range(total_sessions))
            histograms[f"{prefix}/modeled_sequence_lengths"].update(n for _, n in model)
            covered = len({s for s, _ in model})
            counts.update({f"{prefix}/{key}": val for key, val in {
                "eligible_rounds": sum(n + 1 for _, n in part),
                "source_blocks": len(part),
                "warmup_rounds": len(part),
                "rounds_after_warmup": sum(n for _, n in part),
                "short_fragments": sum(n < 5 for _, n in part),
                "short_fragment_rounds": sum(n for _, n in part if n < 5),
                "modeled_rounds": sum(n for _, n in model),
                "sequences": len(model),
                "within_fragment_edges": sum(n - 1 for _, n in model),
                "sessions_with_rounds": len({s for s, _ in part}),
                "sessions_after_warmup": len({s for s, n in part if n > 0}),
                "modeled_sessions": covered,
                "sessions_without_modeled_sequences": total_sessions - covered,
            }.items()})


def hand_cases():
    def point(time, kind, order, fund=None, stake=1, payout=0, amount=None):
        return Row(time, kind, order, fund, Decimal(stake), Decimal(payout),
                   Decimal(amount) if amount is not None else None)

    bridge = [
        point(0, "ROUND", 1, "REAL"),
        point(0, ACTIVATION, 2),
        point(HOUR, "DepositWithdraw", 3, amount=-5),
        point(HOUR + 1, "ROUND", 4, "BONUS"),
        point(2 * HOUR + 1, "ROUND", 5, "REAL"),
        point(3 * HOUR + 1, ACTIVATION, 6),
        point(3 * HOUR + 2, "UpdateBonusBalance", 7, amount=5),
        point(3 * HOUR + 3, "ROUND", 8, "REAL"),
        point(3 * HOUR + 3, "GameAction:bet", 9),
        point(3 * HOUR + 3, "ROUND", 10, "REAL"),
        point(4 * HOUR + 3, "ROUND", 12, "REAL"),
        point(5 * HOUR + 3, "ROUND", 13, "MIXED"),
        point(9 * HOUR, ACTIVATION, 14),
    ]
    yield "clock_ties_finance_bridge_and_censoring", bridge
    yield "f2_zeros_and_f4_split_thresholds", [
        point(i * MINUTE + (30 * MINUTE + 1 if i >= 45 else 0), "ROUND", 1 + i,
              "REAL" if i < 84 else "MIXED", stake=0 if i in (2, 39) else i % 4 + 1,
              payout=i % 7)
        for i in range(96)
    ]
    yield "left_right_activity_without_rounds", [
        point(0, "FreeRoundChanged", 1),
        point(HOUR + 1, "DepositWithdraw", 2, amount=0),
        point(HOUR + 2, "DepositWithdraw", 3, amount=20),
        point(2 * HOUR + 2, "DepositWithdraw", 4, amount=10),
        point(3 * HOUR + 2, "UpdateBonusBalance", 5, amount=-2),
        point(3 * HOUR + 3, ACTIVATION, 6),
        point(3 * HOUR + 3, "UpdateBonusBalance", 7, amount=2),
        point(3 * HOUR + 4, "balance_reconciliation", 8),
        point(3 * HOUR + 4, "DepositWithdraw", 9, amount=-5),
    ]


def hand_checks(name, expected):
    sessions, rounds, blocks, barriers = expected
    if name == "clock_ties_finance_bridge_and_censoring":
        assert [(s[0], s[1], s[2], s[9], s[10]) for s in sessions] == [
            (0, 4, 0, None, 6), (7, 7, 0, 4, None),
            (9, 9, 1, None, None), (10, 11, 2, None, None),
        ]
        assert rounds == [(0, 0, 0, 1), (3, 4, 0, 2), (7, 7, 1, 1), (9, 9, 2, 1), (10, 11, 3, 2)]
        assert [b[0] for b in blocks] == [(0,), (3,), (4,), (7,), (9,), (10,), (11,)]
        assert barriers == {8: 2, 10: 1}
        assert sessions[0][7:9] == ("history_edge", "inactivity")
        assert sessions[-1][7:9] == ("continuity", "history_edge")
    elif name == "f2_zeros_and_f4_split_thresholds":
        assert len(sessions) == len(rounds) == 1
        assert [len(b[0]) for b in blocks] == [84, 12]
    else:
        assert [(x[0], x[1], x[9], x[10]) for x in sessions] == [(2, 3, 0, 6), (8, 8, None, None)]
        assert not rounds and not blocks


def actual_fixture(rows):
    from audit.session_architecture_preflight import History

    return History(times=[r.time for r in rows], types=[r.kind for r in rows],
                   orders=[r.order for r in rows], funding=[r.funding for r in rows],
                   financial=[(r.amount > 0) - (r.amount < 0) if r.kind == "DepositWithdraw" else 0
                              for r in rows],
                   stakes=[int(r.stake * 100) if r.funding is not None else None for r in rows],
                   payouts=[int(r.payout * 100) if r.funding is not None else None for r in rows],
                   outcomes=[i for i, r in enumerate(rows) if r.kind == ACTIVATION],
                   kind_counts=Counter(r.kind for r in rows))


def oracle_relations(rows, sessions, counts, histograms):
    sums = Counter()
    link_intervals = []
    for a, b in pairwise(sessions):
        if a[2] != b[2]:
            sums["unavailable_cross_continuity"] += 1
            continue
        assert a[10] is not None and rows[b[0]].time - rows[a[1]].time > HOUR
        sums["valid_recorded_pairs"] += 1
        sums["intervening_or_endpoint_timestamp_outcome"] += any(
            r.kind == ACTIVATION and rows[a[1]].time <= r.time <= rows[b[0]].time for r in rows
        )
        sums["destination_recorded_end_witness"] += b[10] is not None
        link_intervals.append(rows[b[0]].time - rows[a[1]].time)
    sums["potential_adjacent_pairs"] = max(0, len(sessions) - 1)
    sums["players_with_fewer_than_two_sessions"] = len(sessions) < 2
    sums["players_without_valid_recorded_pair"] = not sums["valid_recorded_pairs"]
    sums["players_with_two_or_more_but_no_valid_pair"] = len(sessions) >= 2 and not sums["valid_recorded_pairs"]
    counts.update({f"transitions/{key}": val for key, val in sums.items()})
    histograms["transitions/end_to_start_gap_ns"].update(link_intervals)
    histograms["transitions/valid_pairs_per_player"].update([sums["valid_recorded_pairs"]])

    indices = [i for i, row in enumerate(rows) if row.kind == ACTIVATION]
    counts["outcomes/activation_rows"] = len(indices)
    counts["outcomes/players_with_recorded_activation"] = bool(indices)
    if not indices:
        return
    first = indices[0]
    at = rows[first].time
    prior = [s for s in sessions if s[1] < first]
    pre_end = sum(s[10] is not None and s[10] < first for s in prior)
    utc_pre = sum(s[10] is not None and rows[s[10]].time < at for s in prior)
    post = [s for s in sessions if s[0] > first]
    hit = [[i for i in indices if rows[s[0]].time <= rows[i].time <= rows[s[1]].time] for s in sessions]
    refs = [[i for i in indices if s[0] < i < s[1]] for s in sessions]
    activity_after = sum(r.funding is not None or (r.kind == "DepositWithdraw" and bool(r.amount))
                         for r in rows[first + 1:])
    rounds_after = sum(r.funding is not None for r in rows[first + 1:])
    totals = {
        "players_with_multiple_activations": len(indices) > 1,
        "players_with_no_prior_source_rows": first == 0,
        "source_rows_tied_with_first_activation": sum(r.time == at for r in rows) - 1,
        "sessions_straddling_first_activation_by_source": len(sessions) - len(prior) - len(post),
        "sessions_intersecting_first_activation_utc": sum(first in sub for sub in hit),
        "sessions_straddling_any_activation_by_source": sum(map(bool, refs)),
        "activations_inside_session_by_source": sum(map(len, refs)),
        "sessions_intersecting_any_activation_utc": sum(map(bool, hit)),
        "activation_utc_session_intersections": sum(map(len, hit)),
        "prior_sessions_without_prior_end_witness": len(prior) - pre_end,
        "players_with_no_prior_sessions": not prior,
        "players_with_priors_but_no_prior_end_witness": bool(prior and not pre_end),
        "players_with_qualifying_activity_after_first_activation": activity_after > 0,
        "players_with_rounds_after_first_activation": rounds_after > 0,
        "qualifying_rows_after_first_activation": activity_after,
        "source_rows_after_first_activation_excluding_activations": sum(
            r.kind != ACTIVATION for r in rows[first + 1:]),
    }
    counts.update({f"outcomes/{key}": val for key, val in totals.items()})
    values = {
        "activations_per_recorded_player": len(indices),
        "recorded_span_to_first_activation_ns": at - rows[0].time,
        "recorded_span_after_first_activation_ns": rows[-1].time - at,
        "source_rows_before_first_activation": first,
        "prior_sessions_by_source": len(prior),
        "strictly_prior_sessions_by_utc": sum(rows[s[1]].time < at for s in sessions),
        "prior_sessions_with_pre_activation_end_witness_by_source": pre_end,
        "prior_sessions_with_strictly_earlier_end_witness_by_utc": utc_pre,
        "post_sessions_by_source": len(post),
        "rounds_before_first_activation_by_source": sum(r.funding is not None for r in rows[:first]),
        "rounds_after_first_activation_by_source": rounds_after,
        "qualifying_events_after_first_activation_by_source": activity_after,
    }
    for key, value in values.items():
        histograms[f"outcomes/{key}"].update([value])


def verify_sample(actual, rows, known, configured):
    from audit.session_architecture_preflight import Aggregates, count_outcomes, count_topology
    from audit.session_preflight_structural import accumulate_structural
    from audit.session_preflight_topology import build_topology

    expected = oracle_topology(rows, known, configured)
    sessions, comparator, blocks, barriers = expected
    topology = build_topology(actual.times, actual.types, actual.orders, actual.funding, actual.financial, known, configured)
    observed = observed_topology(topology)
    assert observed == expected
    counts = Counter()
    histograms = defaultdict(Counter)
    oracle_f2(rows, blocks, counts, histograms)
    oracle_f4(rows, blocks, len(sessions), counts, histograms)
    oracle_relations(rows, sessions, counts, histograms)
    aggregate = Aggregates()
    count_topology(aggregate, actual, topology, known)
    count_outcomes(aggregate, actual, topology, False)
    accumulate_structural(aggregate.counts, aggregate.histograms, times_ns=actual.times,
                          stakes=actual.stakes, payouts=actual.payouts, blocks=topology.blocks,
                          n_sessions=len(sessions))
    for key, value in counts.items():
        assert aggregate.counts[key] == value, key
    for key, value in aggregate.counts.items():
        if key.split("/")[0] in ("f2", "f4", "f4_30m"):
            assert counts[key] == value, key
    for key, value in histograms.items():
        assert aggregate.histograms[key] == value, key
    return {"source_events": len(rows), "activity_sessions": len(sessions),
            "round_sessions": len(comparator), "funding_blocks": len(blocks),
            "barrier_rows": len(barriers), "scalar_tallies": len(counts),
            "scalar_histograms": len(histograms), "rounds": sum(len(item[0]) for item in blocks),
            "activation_events": counts["outcomes/activation_rows"],
            "activation_timestamp_ties": counts["outcomes/source_rows_tied_with_first_activation"],
            "eligible_f2_runs_at_24": sum(value for key, value in counts.items()
                                          if key.endswith("/nonconstant_runs_ge_24")),
            "f4_modeled_rounds_60m": counts["f4/all/modeled_rounds"],
            "f4_modeled_rounds_30m": counts["f4_30m/all/modeled_rounds"]}


def selection(validation):
    ordered = sorted(validation["players"], key=lambda rec: sha256(
        ("session-architecture-verification-v1/" + rec["file"]).encode()).hexdigest())
    shortest = sorted(r["complete_rounds"] for r in ordered)[len(ordered) // 10]
    conditions = (
        lambda r: r["event_types"].get(ACTIVATION, 0) >= 3,
        lambda r: r["event_types"].get(ACTIVATION, 0) == 1,
        lambda r: r["event_types"].get(ACTIVATION, 0) == 0 and r["event_types"].get("DepositWithdraw", 0) >= 10,
        lambda r: any(k.startswith("GameAction:") for k in r["event_types"]),
        lambda r: r["funding_sources"].get("MIXED", 0) > 4 and r["complete_rounds"] >= 2000,
        lambda r: r["complete_rounds"] <= shortest,
    )
    chosen = set()
    for condition in conditions:
        row = next(r for r in ordered if r["file"] not in chosen and condition(r))
        yield row
        chosen.add(row["file"])


def bounded():
    from audit.session_architecture_preflight import read_history

    with (ROOT / "config/validation_v4.toml").open("rb") as stream:
        validation = tomllib.load(stream)
    with (ROOT / "config/eda_v4.toml").open("rb") as stream:
        eda = tomllib.load(stream)
    known = set(validation["known_event_types"])
    configured = set(eda["additional_continuity_break_types"])
    synthetic = {}
    for name, rows in hand_cases():
        expected = oracle_topology(rows, known, configured)
        hand_checks(name, expected)
        synthetic[name] = verify_sample(actual_fixture(rows), rows, known, configured)
    by_package = {}
    for package in PACKAGES:
        report = load(ROOT / f"reports/v4/{package}/validation.json")
        sums = Counter()
        for record in selection(report):
            path = ROOT / "data/raw" / package / record["file"]
            rows = list(read_rows(path))
            content = path.read_bytes()
            assert sha256(content).hexdigest() == record["sha256"]
            actual = read_history(content, record["player_ids"][0], record["columns"], FUNDS)
            assert actual == actual_fixture(rows)
            sums["accounts"] += 1
            sums.update(verify_sample(actual, rows, known, configured))
        by_package[package] = dict(sums)
    return {"manual_fixtures": synthetic, "bounded_raw_replay": by_package}


def histogram_statistics(hist, unit):
    from fractions import Fraction

    n = sum(hist.values())
    if not n:
        return {"n": 0, "unit": unit}
    scale = BILLION if unit == "seconds" else 1
    rows = sorted(hist.items())
    endpoints = []
    total = 0
    for _, count in rows:
        total += count
        endpoints.append(total)
    def at(position):
        return rows[bisect_right(endpoints, position)][0]
    points = (("p25", 25), ("median", 50), ("p75", 75), ("p90", 90), ("p95", 95), ("p99", 99))
    stats = {}
    for label, percent in points:
        rank = Fraction((n - 1) * percent, 100)
        lo = int(rank)
        if lo == rank:
            stats[label] = at(lo) / scale
            continue
        delta = rank - lo
        stats[label] = float(((1 - delta) * at(lo) + delta * at(lo + 1)) / scale)
    total_value = sum(v * count for v, count in rows) / scale
    return stats | {"n": n, "unit": unit, "min": rows[0][0] / scale,
                    "max": rows[-1][0] / scale, "sum": total_value, "mean": total_value / n}


def verify_distributions(got, histograms):
    checked = 0
    assert len(got) == len(histograms)
    for raw_name, values in histograms.items():
        ns = raw_name.endswith("_ns")
        name = raw_name[:-3] + "_seconds" if ns else raw_name
        expected = histogram_statistics(values, "seconds" if ns else "count")
        record = got[name]
        assert expected.keys() == record.keys(), name
        for field, value in expected.items():
            same = (isclose(record[field], value, rel_tol=2e-15, abs_tol=1e-15)
                    if isinstance(value, (int, float)) else record[field] == value)
            assert same, (name, field)
            checked += 1
    return checked


def historical_anchors(package, validated, baseline_hashes, counts):
    """Reconcile full-population facts with pre-existing audit/EDA evidence."""
    raw = ROOT / "data/raw" / package
    package_dir = ROOT / "reports/v4" / package
    members = validated["players"]
    roster = set()
    by_type = Counter()
    outcomes = Counter()
    raw_hash_refs = {}
    for source in members:
        by_type.update(source["event_types"])
        assert len(source["player_ids"]) == 1 and source["player_ids"][0] not in roster
        roster.add(source["player_ids"][0])
        assert baseline_hashes[f"{package}/{source['file']}"] == source["sha256"]
        raw_hash_refs[source["file"]] = source["sha256"]
        actual = source["event_types"].get(ACTIVATION, 0)
        suffix = Path(source["file"]).stem.endswith("SE")
        outcomes.update({"filename_se_players": suffix, "players_with_recorded_activation": actual > 0,
                         "players_with_multiple_activations": actual > 1, "activation_rows": actual,
                         "filename_se_without_activation": suffix and not actual,
                         "activation_without_filename_se": bool(actual and not suffix)})
    for name in ("README.md", "account_currency.csv"):
        raw_hash_refs[name] = file_hash(raw / name)
        assert baseline_hashes[f"{package}/{name}"] == raw_hash_refs[name]
    assert counts["population/players"] == len(roster)
    assert counts["population/source_events"] == sum(by_type.values())
    assert counts["population/eligible_rounds"] == sum(source["complete_rounds"] for source in members)
    assert counts["population/eligible_rounds"] == by_type["ROUND"]
    assert {key[7:]: value for key, value in counts.items() if key.startswith("events/")} == by_type
    for key, value in outcomes.items():
        assert counts[f"outcomes/{key}"] == value

    expected_anchors = {
        "p1": (4532, 17321240, 17215494, 58615, (10624079, 6579854, 11561)),
        "p2": (5468, 11197701, 11112977, 49080, (6303116, 4800873, 8988)),
    }
    pinned = expected_anchors[package]
    assert pinned[:4] == tuple(counts[key] for key in (
        "population/players", "population/source_events", "population/eligible_rounds", "round_based/sessions"))
    assert pinned[-1] == tuple(counts[f"blocks/{fund}/rounds"] for fund in FUNDS)
    eda = load(package_dir / "eda/provenance.json")
    eda_hashes = {key.removeprefix(f"{package}/"): value for key, value in eda["raw_input_sha256"].items()}
    assert raw_hash_refs == eda_hashes
    durations = Counter()
    round_counts = Counter()
    by_account = Counter()
    with (package_dir / "eda/tables/sessions.csv").open(newline="", encoding="utf-8") as stream:
        for record in csv.DictReader(stream):
            if float(record["gap_minutes"]) != 60:
                continue
            durations[int(Decimal(record["duration_seconds"]) * BILLION)] += 1
            round_counts[int(record["rounds"])] += 1
            by_account[record["player_id"]] += 1
    return roster, {"round_based/duration_ns": durations, "round_based/rounds_per_session": round_counts,
                    "round_based/sessions_per_player": Counter(by_account.values())}


def assert_aggregate_structure(counts, hist):
    c = Counter(counts)
    activity = c["activity/sessions"]
    rounds = c["population/eligible_rounds"]
    assert activity == c["round_based/sessions"] + c["activity/financial_only"] - c["comparison/bridged_gaming_gaps_over_60m"]
    assert (c["transitions/valid_recorded_pairs"] + c["transitions/unavailable_cross_continuity"]
            == c["transitions/potential_adjacent_pairs"] == activity - c["population/players_with_activity_sessions"])
    assert c["transitions/players_without_valid_recorded_pair"] == (
        c["transitions/players_with_fewer_than_two_sessions"]
        + c["transitions/players_with_two_or_more_but_no_valid_pair"])
    for side in ("left", "right"):
        assert sum(c[f"activity/{side}_boundary/{status}"] for status in ("inactivity", "continuity", "history_edge")) == activity
    assert c["activity/both_inactivity_witnesses"] + c["activity/possible_censor_either_side"] == activity
    def total_hist(key):
        return sum(value * number for value, number in hist[key].items())
    assert total_hist("activity/rounds_per_session") == rounds
    assert total_hist("activity/qualifying_events_per_session") == rounds + c["activity/qualifying_financial_events"]
    assert total_hist("activity/blocks_per_session") == c["blocks/continuous"] == c["round_based/continuous_blocks"]
    assert total_hist("outcomes/activations_per_recorded_player") == c["outcomes/activation_rows"]
    assert (total_hist("outcomes/prior_sessions_by_source")
            - total_hist("outcomes/prior_sessions_with_pre_activation_end_witness_by_source")
            == c["outcomes/prior_sessions_without_prior_end_witness"])
    assert total_hist("outcomes/qualifying_events_after_first_activation_by_source") == c[
        "outcomes/qualifying_rows_after_first_activation"]
    assert total_hist("transitions/valid_pairs_per_player") == c["transitions/valid_recorded_pairs"]
    assert sum(c[f"split/{outcome}/players"] for outcome in ("activation_recorded", "no_activation_recorded")) == c[
        "population/players"]
    assert c["split/activation_recorded/players"] == c["outcomes/players_with_recorded_activation"]
    for fund in (*FUNDS, "all"):
        for namespace in ("f4", "f4_30m"):
            f = f"{namespace}/{fund}"
            assert total_hist(f"{f}/sequences_per_session") == c[f"{f}/sequences"]
            assert (total_hist(f"{f}/modeled_rounds_per_session") == total_hist(f"{f}/modeled_sequence_lengths")
                    == c[f"{f}/modeled_rounds"])
            assert (c[f"{f}/eligible_rounds"] - c[f"{f}/warmup_rounds"] == c[f"{f}/rounds_after_warmup"]
                    == c[f"{f}/modeled_rounds"] + c[f"{f}/short_fragment_rounds"])
            assert c[f"{f}/modeled_rounds"] - c[f"{f}/sequences"] == c[f"{f}/within_fragment_edges"]
            assert c[f"{f}/modeled_sessions"] + c[f"{f}/sessions_without_modeled_sequences"] == activity
    for fund in FUNDS:
        for signal in SIGNALS:
            f = f"f2/{fund}/{signal}"
            assert total_hist(f"{f}/valid_run_lengths") == c[f"{f}/observed_samples"]
            assert c[f"{f}/observed_samples"] + c[f"{f}/missing_samples"] == c[f"blocks/{fund}/rounds"]
            assert sum(hist[f"{f}/valid_run_lengths"].values()) == c[f"{f}/valid_runs"]
            assert sum(hist[f"{f}/nonconstant_run_lengths"].values()) == c[f"{f}/nonconstant_runs"]
            for length in LENGTHS:
                for namespace, metric in (("valid", "structural"), ("nonconstant", "nonconstant")):
                    qualified = sum(n for size, n in hist[f"{f}/{namespace}_run_lengths"].items() if size >= length)
                    assert qualified == c[f"{f}/{metric}_runs_ge_{length}"]
                assert c[f"{f}/nonconstant_sessions_ge_{length}"] <= c[f"{f}/structural_sessions_ge_{length}"]


def verify_aggregate(statistics, checkpoints):
    record = load(statistics)
    population = record["population"]
    provenance = record["provenance"]
    code_snapshot = provenance["source_and_evidence_sha256"]
    assert all(file_hash(ROOT / name) == digest for name, digest in code_snapshot.items())
    baseline_hashes = load(ROOT / "data/processed/features/provenance.json")["raw_input_sha256"]
    all_histograms = defaultdict(Counter)
    all_counts = Counter()
    roster = set()
    by_package = {}
    for package in PACKAGES:
        path = checkpoints / f"{package}.json"
        assert file_hash(path) == provenance["package_checkpoint_sha256"][package]
        part = load(path)
        assert part["snapshot"] == code_snapshot and part["package"] == package
        actual = record["packages"][package]
        assert actual["counts"] == part["counts"] and actual["performance"] == part["performance"]
        counts = part["counts"]
        hist = {key: Counter({int(value): n for value, n in values.items()})
                for key, values in part["histograms"].items()}
        checked = verify_distributions(actual["distributions"], hist)
        for metric, proportion in actual["session_proportions"].items():
            assert counts[f"activity/{metric}"] / counts["activity/sessions"] == proportion
        validation = load(ROOT / f"reports/v4/{package}/validation.json")
        observed_ids, historical = historical_anchors(package, validation, baseline_hashes, counts)
        assert not roster & observed_ids
        roster.update(observed_ids)
        for metric, expected in historical.items():
            assert hist[metric] == expected, (package, metric)
        assert_aggregate_structure(counts, hist)
        all_counts.update(counts)
        for metric, histogram in hist.items():
            all_histograms[metric].update(histogram)
        by_package[package] = {"source_hash_references_reconciled": len(observed_ids),
                               "historical_comparator_histograms_matched": len(historical),
                               "comparator_sessions": counts["round_based/sessions"],
                               "outcome_rows_reconciled": counts["outcomes/activation_rows"],
                               "quantile_and_summary_fields_matched": checked}
    assert dict(all_counts) == population["counts"]
    assert len(roster) == all_counts["population/players"]
    assert_aggregate_structure(all_counts, all_histograms)
    checked = verify_distributions(population["distributions"], all_histograms)
    for metric, proportion in population["session_proportions"].items():
        assert all_counts[f"activity/{metric}"] / all_counts["activity/sessions"] == proportion
    return {"statistics_sha256": file_hash(statistics), "source_snapshot_hashes_matched": len(code_snapshot),
            "checkpoint_hashes_matched": len(PACKAGES), "aggregate_cell_totals_matched": len(all_counts),
            "merged_quantile_and_summary_fields_matched": checked, "by_package": by_package}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--statistics", type=Path, default=ROOT / "reports/session_preflight/statistics.json")
    parser.add_argument("--checkpoints", type=Path, default=ROOT / "data/processed/session_preflight")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = bounded()
    result["population_reconciliation"] = verify_aggregate(args.statistics, args.checkpoints)
    result["verdict"] = "pass within descriptive architecture preflight scope"
    result["verification_limits"] = [
        "Independent raw replay used 12 histories, with full-population checks using frozen validation and EDA evidence.",
        "Activity sessions and transitions are conditional on observed rows and the declared continuity policy.",
        "The preflight provides F2/F4 structural bounds and leaves prospective availability unresolved.",
    ]
    rendered = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.out is None:
        print(rendered, end="")
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as stream:
            stream.write(rendered)


if __name__ == "__main__":
    main()
