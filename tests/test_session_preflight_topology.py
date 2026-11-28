"""Boundary and compatibility checks for the isolated session preflight."""

from decimal import Decimal
from pathlib import Path
from random import Random

import pandas as pd
import pytest

from audit.session_preflight_topology import GAP_NS, build_topology
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.coverage import ContinuityBreak, prepare_player_view
from gambling_research.eda.sessions import round_session_ids
from gambling_research.features.sequences import prepare_sequences


ROOT = Path(__file__).resolve().parents[1]
VALIDATION = ValidationConfig.load(ROOT / "config" / "validation_v4.toml")
EDA = EDAConfig.load(ROOT / "config" / "eda_v4.toml")


def topology(rows):
    times, kinds, orders, funding, finance = zip(*rows) if rows else ((),) * 5
    return build_topology(times, kinds, orders, funding, finance,
                          VALIDATION.known_event_types, EDA.additional_continuity_break_types)


def test_finance_bridges_activity_without_joining_round_sessions_or_blocks():
    g = GAP_NS
    result = topology([
        (0, "FreeRoundChanged", 1, None, False),
        (g + 1, "ROUND", 2, "REAL", False),
        (2 * g + 1, "DepositWithdraw", 3, None, True),
        (3 * g + 1, "ROUND", 4, "REAL", False),
        (3 * g + 1, "selfexclusevOn", 5, None, False),
        (3 * g + 1, "ROUND", 6, "BONUS", False),
        (3 * g + 1, "ROUND", 7, "REAL", False),
        (4 * g + 1, "UpdateBonusBalance", 8, None, False),
        (4 * g + 2, "DepositWithdraw", 9, None, False),  # Observed zero amount.
        (5 * g + 1, "DepositWithdraw", 10, None, True),
    ])
    assert [(s.first, s.last, s.rounds, s.financial) for s in result.sessions] == [(1, 6, 4, 1), (9, 9, 0, 1)]
    assert [(s.left_witness, s.right_witness) for s in result.sessions] == [(0, 8), (6, None)]
    assert [(s.left_boundary, s.right_boundary) for s in result.sessions] == [
        ("inactivity", "inactivity"), ("inactivity", "history_edge"),
    ]
    assert [(s.first, s.last, s.session, s.rounds) for s in result.round_sessions] == [(1, 1, 0, 1), (3, 6, 0, 3)]
    assert [(b.round_indices, b.session, b.round_session, b.funding) for b in result.blocks] == [
        ([1], 0, 0, "REAL"), ([3], 0, 1, "REAL"), ([5], 0, 1, "BONUS"), ([6], 0, 1, "REAL"),
    ]
    assert not result.barrier_reasons


def test_order_gaps_and_ambiguous_rows_cut_activity_even_at_tied_timestamps():
    g = GAP_NS
    result = topology([
        (0, "ROUND", 1, "REAL", False),
        (0, "GameAction:unmatched", 3, None, False),
        (0, "balance_reconciliation", 4, None, False),
        (0, "DepositWithdraw", 5, None, True),
        (1, "ROUND", 7, "MIXED", False),
        (g + 2, "ROUND", 8, None, False),
        (g + 2, "UnknownTaxonomy", 9, None, False),
        (g + 2, "ROUND", 10, "MIXED", False),
    ])
    assert result.barrier_reasons == {
        1: ContinuityBreak.ORDER_GAP | ContinuityBreak.RESIDUAL_GAME_ACTION,
        2: ContinuityBreak.CONFIGURED_EVENT,
        4: ContinuityBreak.ORDER_GAP,
        5: ContinuityBreak.INELIGIBLE_ROUND,
        6: ContinuityBreak.UNKNOWN_EVENT_TYPE,
    }
    assert [(s.first, s.last, s.segment, s.left_barrier, s.right_barrier) for s in result.sessions] == [
        (0, 0, 0, None, 1), (3, 3, 2, 2, 4), (4, 4, 3, 4, 5), (7, 7, 5, 6, None),
    ]
    assert [(s.left_boundary, s.right_boundary) for s in result.sessions] == [
        ("history_edge", "continuity"), ("continuity", "continuity"),
        ("continuity", "continuity"), ("continuity", "history_edge"),
    ]
    assert all(s.left_witness is None and s.right_witness is None for s in result.sessions)
    assert [block.round_indices for block in result.blocks] == [[0], [4], [7]]


def test_outcomes_do_not_extend_sessions_or_witness_their_boundaries():
    g = GAP_NS
    rows = [
        (0, "selfexclusevOn", 1, None, False),
        (g + 1, "ROUND", 2, "REAL", False),
        (g + 2, "selfexclusevOn", 3, None, False),
        (2 * g + 2, "selfexclusevOn", 4, None, False),
    ]
    initial = topology(rows).sessions[0]
    assert (initial.first, initial.last, initial.left_witness, initial.right_witness) == (1, 1, None, None)
    later = topology([*rows, (3 * g + 2, "ROUND", 5, "REAL", False)]).sessions[0]
    assert (later.first, later.last, later.left_witness, later.right_witness) == (1, 1, None, 4)


def test_empty_and_outcome_only_histories_make_no_activity_session():
    assert topology([]).sessions == []
    assert topology([(0, "selfexclusevOn", 1, None, False)]).sessions == []


@pytest.mark.parametrize("rows", [
    [(1, "ROUND", 1, "REAL", False), (0, "ROUND", 2, "REAL", False)],
    [(0, "ROUND", 1, "REAL", False), (1, "ROUND", 1, "REAL", False)],
])
def test_invalid_source_chronology_is_rejected(rows):
    with pytest.raises(ValueError, match="Source chronology"):
        topology(rows)


def test_comparator_and_barriers_match_current_shared_player_view():
    random = Random(2208)
    timestamp = 1_700_000_000_000_000_000
    event_order = 0
    rows = []
    for _ in range(600):
        timestamp += random.choice([0, 1, 1000, GAP_NS - 1, GAP_NS, GAP_NS + 1])
        event_order += random.choice([1] * 19 + [2])
        kind = random.choice(["ROUND"] * 5 + ["DepositWithdraw", "Unknown", "BalanceCorrection", "GameAction:bet"])
        funding = random.choice([None, "REAL", "BONUS", "MIXED"]) if kind == "ROUND" else None
        rows.append((timestamp, kind, event_order, funding, kind == "DepositWithdraw"))
    frame = pd.DataFrame([{
        "player_id": "synthetic",
        "event_id": f"event-{order}",
        "event_order": order,
        "timestamp": pd.Timestamp(time, unit="ns", tz="UTC"),
        "event_type": kind,
        "game_id": "game" if funding else "",
        "bet_amount": Decimal("10") if funding else None,
        "win_amount": Decimal("0") if funding else None,
        "funding_source": funding,
    } for time, kind, order, funding, _ in rows])
    shared = prepare_player_view("synthetic.csv", "synthetic", "EUR", frame, VALIDATION, EDA)
    current = prepare_sequences(shared, 60)
    preflight = topology(rows)

    assert preflight.barrier_reasons == {i: flag for i, flag in enumerate(shared.events["_continuity_reasons"]) if flag}
    assert [(b.round_indices, b.round_session + 1, b.funding) for b in preflight.blocks] == [
        (list(current.round_event_positions[b.round_slice]), b.session_id, b.funding_source) for b in current.blocks
    ]
    round_counts = shared.rounds.groupby(round_session_ids(shared.rounds, 60), sort=False).size().tolist()
    assert [round_session.rounds for round_session in preflight.round_sessions] == round_counts
