"""Check sequence topology from hand-worked and raw v4 source records."""

import argparse
import csv
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.coverage import iter_prepared
from gambling_research.features.extraction import WindowValidationError, prepare_history, prepare_window
from gambling_research.features.sequences import prepare_sequences
from gambling_research.loader import load_dataset, load_file
from gambling_research.validation import validate_dataset


ROOT = Path(__file__).resolve().parents[1]
START = datetime(2025, 1, 2, tzinfo=timezone.utc)
FUNDING = {"REAL", "BONUS", "MIXED"}
COLUMNS = (
    "player_id", "event_id", "event_order", "timestamp", "event_type", "game_id",
    "bet_amount", "win_amount", "amount", "balance_after", "funding_source",
)
ADJUSTMENTS = {
    "BalanceCorrection", "balance_reconciliation", "WithdrawalReserved", "WithdrawalCancelled",
    "BetRefund", "WithdrawalCorrection", "TournamentFee", "TournamentPrize", "FreeBetAwarded",
}
KNOWN_TYPES = ADJUSTMENTS | {
    "ROUND", "DepositWithdraw", "UpdateBonusBalance", "FreeRound", "selfexclusevOn",
    "FreeRoundChanged", "GameAction:bet", "GameAction:win", "GameAction:fbbet", "GameAction:fbwin",
}


def event(order, seconds, kind="ROUND", *, funding="REAL", stake=None, payout=None, amount=""):
    is_round = kind == "ROUND"
    return dict(zip(COLUMNS, (
        "synthetic-account", f"event-{order}", str(order),
        (START + timedelta(seconds=seconds)).isoformat(), kind, " game " if is_round else "",
        stake if stake is not None else "2.00" if is_round else "",
        payout if payout is not None else "0.00" if is_round else "",
        amount, "0.00", funding if is_round else "",
    ), strict=True))


def write_fixture(path, records):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(records)
    return load_file(path)


def timeline_rows(sequence):
    return list(zip(sequence.events.event_id, sequence.events.event_order, sequence.events.timestamp,
                    sequence.events["_source_record"], sequence.events["_segment"],
                    sequence.events["_continuity_reasons"], strict=True))


def run_synthetic(validation, eda):
    path = Path("sequence-fixture.csv")
    rows = [
        event(1, -1), event(2, 0, "DepositWithdraw", amount="7.00"),
        event(3, 0) | {"timestamp": "2025-01-02T02:00:00+02:00", "balance_after": "malformed"},
        event(4, 0, "UpdateBonusBalance"), event(5, 0, "FreeRound", payout="0.50"),
        event(6, 0, stake="0.00", payout="1.30"),
        event(7, 900, "DepositWithdraw", amount="-3.00"), event(8, 900),
        event(9, 900, "DepositWithdraw", amount="1.25"), event(10, 900, funding="BONUS"),
        event(11, 900), event(12, 901, "selfexclusevOn"), event(13, 1800),
        event(14, 1900, "DepositWithdraw", amount="10.00"),
        event(15, 2700.000001, funding="MIXED"), event(16, 2700.000001, "GameAction:win", payout="3.00"),
        event(18, 2700.000001, "SyntheticUnknown"), event(19, 2700.000001, "BalanceCorrection", amount="-1.20"),
        event(20, 2700.000001, "balance_reconciliation", amount="3.00"),
        event(21, 2700.000001, "FreeRoundChanged"), event(22, 2700.000001, funding="MIXED"),
        event(23, 2700.000001, "DepositWithdraw", amount="2.00"),
        event(24, 86400, "FreeRoundChanged"), event(25, 86400),
    ]
    cutoff = START + timedelta(days=1)
    player = "synthetic-account"
    with TemporaryDirectory(prefix="sequence-audit-") as tmp:
        source = write_fixture(Path(tmp) / path, rows)
        def prepare(selected, at=cutoff, days=1):
            return prepare_window(selected, player, "EUR", at, days, validation, eda)

        view = prepare(source)
        seq = prepare_sequences(view, 15)
        assert (view.observation_start, view.observation_end) == (START, cutoff)
        assert seq.events.event_order.tolist() == [*range(2, 17), *range(18, 24)]
        assert seq.events["_source_record"].tolist() == list(range(3, 24))
        assert seq.round_event_positions == (1, 4, 6, 8, 9, 11, 13, 19)
        assert seq.rounds.game_id.tolist() == [" game "] * 8
        assert [(block.session_id, block.continuity_id, block.funding_source,
                 seq.rounds.iloc[block.round_slice].event_order.tolist(),
                 seq.events.iloc[block.event_slice].event_order.tolist()) for block in seq.blocks] == [
            (1, 0, "REAL", [3, 6, 8], [3, 4, 5, 6, 7, 8]),
            (1, 0, "BONUS", [10], [10]),
            (1, 0, "REAL", [11, 13], [11, 12, 13]),
            (2, 0, "MIXED", [15], [15]),
            (3, 4, "MIXED", [22], [22]),
        ]
        assert [(key, block.event_order.tolist()) for key, block in seq.event_segments()] == [
            (0, list(range(2, 16))), (1, [16]), (2, [18]), (3, [19]), (4, [20, 21, 22, 23]),
        ]
        assert seq.events["_continuity_reasons"].tolist() == [0] * 14 + [2, 5, 8, 8, 0, 0, 0]
        indexed = seq.events.set_index("event_order")
        assert indexed.at[2, "timestamp"] == indexed.at[3, "timestamp"] == START
        assert indexed.at[3, "balance_after"] is None
        assert indexed.at[4, "amount"] is None
        assert indexed.at[6, "bet_amount"] == Decimal(0)
        assert indexed.at[5, "win_amount"] == Decimal("0.50")
        assert indexed.at[7, "amount"] == Decimal("-3.00")
        assert indexed.at[9, "amount"] == Decimal("1.25")
        assert indexed.at[14, "amount"] == Decimal("10.00")
        assert indexed.at[16, "win_amount"] == Decimal("3.00")
        assert indexed.at[23, "amount"] == Decimal("2.00")
        assert [block.session_id for block in prepare_sequences(view, 30).blocks] == [1, 1, 1, 1, 2]

        dataset = load_dataset(Path(tmp))
        report = validate_dataset(dataset, validation)
        eda_profile = replace(eda, observation_start=START.isoformat(), observation_end=cutoff.isoformat())
        ((eda_view, _, _),) = iter_prepared(dataset, report, eda_profile, validation)
        eda_seq = prepare_sequences(eda_view, 15)
        assert eda_seq.events.index[0] == 1 and seq.events.index[0] == 0
        assert timeline_rows(eda_seq) == timeline_rows(seq) and eda_seq.blocks == seq.blocks
        assert eda_seq.round_event_positions == seq.round_event_positions

        earlier = prepare(source, days=2)
        assert earlier.events.set_index("event_id").at["event-3", "_source_record"] == 4
        assert earlier.events.event_order.iloc[0] == 1
        full = prepare_sequences(prepare_history(source, player, "EUR", validation, eda), 15)
        assert full.player.observation_start is full.player.observation_end is None
        assert full.events.event_order.tolist()[-2:] == [24, 25]
        empty = prepare_sequences(prepare(source, START - timedelta(days=1)), 15)
        assert empty.events.empty and not empty.blocks and list(empty.event_segments()) == []

        malformed_future = event(26, 86400, stake="malformed") | {"event_id": "event-3"}
        appended = write_fixture(Path(tmp) / "appended.csv", [*rows, malformed_future, event(27, 86401, "GameAction:bet")])
        after = prepare_sequences(prepare(appended), 15)
        assert timeline_rows(after) == timeline_rows(seq) and after.blocks == seq.blocks
        assert after.round_event_positions == seq.round_event_positions

        financial_only = write_fixture(Path(tmp) / "financial.csv", [
            event(1, 0, "DepositWithdraw", amount="2.00"), event(2, 1, "GameAction:win", payout="12.00"),
            event(3, 2, "UpdateBonusBalance"), event(4, 3, "FreeRound", payout="0.00"),
        ])
        events_only = prepare_sequences(prepare(financial_only), 15)
        assert not events_only.blocks and not events_only.round_event_positions
        assert [(key, list(part.event_order)) for key, part in events_only.event_segments()] == [(0, [1]), (1, [2, 3, 4])]

        for name, bad in (("invalid-round", event(1, 0, stake="")),
                          ("multi-account", event(1, 0) | {"player_id": "different-account"})):
            invalid = write_fixture(Path(tmp) / f"{name}.csv", [bad, event(2, 1)])
            try:
                prepare(invalid)
            except WindowValidationError:
                pass
            else:
                raise AssertionError(f"Invalid observation was admitted: {name}")

        # A parseable but out-of-order interior row should not establish adjacency.
        interleaved = write_fixture(Path(tmp) / "interleaved.csv", [
            event(1, 0), event(3, 86400), event(2, 10),
        ])
        interleaved_result = prepare_sequences(prepare(interleaved), 15)
        interleaved_bridged = (
            interleaved_result.events["_source_record"].tolist() == [2, 4]
            and len(interleaved_result.blocks) == 1
        )
        assert interleaved_bridged

        # The +100 ns timestamp is strictly past an exact 15-minute session gap.
        nanos = write_fixture(Path(tmp) / "nanos.csv", [event(1, 0), event(2, 900) | {
            "timestamp": "2025-01-02T00:15:00.000000100+00:00",
        }])
        precise = prepare_sequences(prepare(nanos), 15)
        submicrosecond_collapsed = len(precise.blocks) == 1
        assert submicrosecond_collapsed

    return {
        "manual_layout_eligible_rounds": 8,
        "manual_layout_visible_events": 21,
        "manual_layout_funding_blocks_15_minutes": 5,
        "manual_layout_continuity_segments": 5,
        "malformed_interleaved_history_bridged_in_cutoff_mode": interleaved_bridged,
        "submicrosecond_session_threshold_collapsed": submicrosecond_collapsed,
    }


def deterministic_files(package):
    with (package / "account_currency.csv").open(newline="", encoding="utf-8-sig") as handle:
        records = list(csv.DictReader(handle))
    ordered = sorted(records, key=lambda row: ((package / row["file"]).stat().st_size, row["file"]))
    for quarter in range(4):
        size = len(ordered)
        pool = ordered[quarter * size // 4:(quarter + 1) * size // 4]
        yield from sorted(pool, key=lambda row: sha256(f"sequence-topology-v4/{row['file']}".encode()).digest())[:2]


def raw_timeline(records, *, start=None, end=None):
    rows = []
    for source_record, row in enumerate(records, 2):
        at = datetime.fromisoformat(row["timestamp"]).astimezone(timezone.utc)
        if start is None or start <= at < end:
            rows.append((source_record, at, row))
    expected = []
    previous_order = None
    segment = 0
    for source_record, at, row in rows:
        order = int(row["event_order"])
        kind = row["event_type"]
        residual = kind.startswith("GameAction:")
        flags = [previous_order is not None and order > previous_order + 1, residual,
                 not residual and kind not in KNOWN_TYPES, kind in ADJUSTMENTS]
        bits = sum(1 << i for i, flag in enumerate(flags) if flag)
        segment += bool(bits)
        expected.append((row["event_id"], order, at, source_record, segment, bits))
        previous_order = order
    return rows, expected


def raw_round_topology(rows, expected, gap):
    """Compute expected blocks in one pass over source rows."""
    positions, blocks = [], []
    previous = None
    session = 0
    for i, (_, at, row) in enumerate(rows):
        if row["event_type"] != "ROUND":
            continue
        assert row["game_id"].strip() and row["event_id"].strip() and row["player_id"].strip()
        assert Decimal(row["bet_amount"]) >= 0 and Decimal(row["win_amount"]) >= 0
        funding = row["funding_source"]
        assert funding in FUNDING
        segment = expected[i][4]
        new_session = previous is None or segment != previous[1] or at - previous[0] > timedelta(minutes=gap)
        session += new_session
        if new_session or funding != previous[2]:
            blocks.append((session, segment, funding, [i]))
        else:
            blocks[-1][3].append(i)
        previous = at, segment, funding
        positions.append(i)
    return positions, blocks


def run_v4(validation, eda):
    stats = dict(accounts=0, currencies=set(), source_events=0, eligible_rounds=0, timestamp_ties=0,
                 order_gaps=0, residual_actions=0, other_type_barriers=0, configured_barriers=0,
                 observations=0, max_fractional_second_digits=0, funding={key: 0 for key in sorted(FUNDING)})
    for name in ("p1", "p2"):
        package = ROOT / "data/raw" / name
        for metadata in deterministic_files(package):
            path = package / metadata["file"]
            with path.open(newline="", encoding="utf-8-sig") as handle:
                records = list(csv.DictReader(handle))
            source = load_file(path)
            account, currency = metadata["player_id"], metadata["currency"]
            stats["accounts"] += 1
            stats["currencies"].add(currency)
            stats["source_events"] += len(records)
            for record in records:
                fraction = re.search(r"^\d{4}-\d\d-\d\d.\d\d:\d\d:\d\d[.,](\d+)", record["timestamp"])
                if fraction:
                    stats["max_fractional_second_digits"] = max(stats["max_fractional_second_digits"], len(fraction[1]))
            full_view = prepare_history(source, account, currency, validation, eda)
            cutoff = datetime(2026, 9, 1, tzinfo=timezone.utc)
            days = 30
            cutoff_view = prepare_window(source, account, currency, cutoff, days, validation, eda)
            for view, (rows, expected) in (
                (full_view, raw_timeline(records)),
                (cutoff_view, raw_timeline(records, start=cutoff - timedelta(days=days), end=cutoff)),
            ):
                if view is full_view:
                    for _, _, record in rows:
                        if record["event_type"] == "ROUND":
                            stats["eligible_rounds"] += 1
                            stats["funding"][record["funding_source"]] += 1
                    stats["timestamp_ties"] += sum(a[1] == b[1] for a, b in zip(rows, rows[1:]))
                    for i, field in enumerate(("order_gaps", "residual_actions", "other_type_barriers", "configured_barriers")):
                        stats[field] += sum(bool(row[5] & (1 << i)) for row in expected)
                for gap in (15, 30, 60):
                    seq = prepare_sequences(view, gap)
                    assert timeline_rows(seq) == expected
                    positions, blocks = raw_round_topology(rows, expected, gap)
                    assert seq.round_event_positions == tuple(positions)
                    assert len(seq.blocks) == len(blocks)
                    for produced, (session, segment, funding, block_positions) in zip(seq.blocks, blocks, strict=True):
                        assert (produced.session_id, produced.continuity_id, produced.funding_source) == (session, segment, funding)
                        assert seq.events.iloc[produced.event_slice]["_source_record"].tolist() == [
                            rows[i][0] for i in range(block_positions[0], block_positions[-1] + 1)
                        ]
                        assert seq.rounds.iloc[produced.round_slice]["_source_record"].tolist() == [rows[i][0] for i in block_positions]
                    stats["observations"] += 1
    stats["currencies"] = sorted(stats["currencies"])
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic-only", action="store_true")
    args = parser.parse_args()
    validation = ValidationConfig.load(ROOT / "config/validation_v4.toml")
    eda = EDAConfig.load(ROOT / "config/eda_v4.toml")
    results = {"synthetic": run_synthetic(validation, eda)}
    if not args.synthetic_only:
        results["v4_topology_oracle"] = run_v4(validation, eda)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
