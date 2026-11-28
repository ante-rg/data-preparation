"""Hand-derived checks of the activity-v1 policy on normalized source events."""

from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.coverage import ContinuityBreak, prepare_player_view
from gambling_research.features.activity_topology import prepare_activity_topology
from gambling_research.normalization import normalize


ROOT = Path(__file__).resolve().parents[1]
VALIDATION = ValidationConfig.load(ROOT / "config/validation_v4.toml")
EDA = EDAConfig.load(ROOT / "config/eda_v4.toml")
START = pd.Timestamp("2026-01-01T00:00:00Z")
MINUTE = 60 * 1_000_000_000


def prepared(events, *, orders=None, eda=EDA):
    records = []
    for position, (elapsed_ns, kind, funding, amount) in enumerate(events):
        is_round = kind == "ROUND"
        records.append({
            "timestamp": (START + pd.Timedelta(elapsed_ns, unit="ns")).isoformat(),
            "event_order": str(orders[position] if orders is not None else position + 1),
            "event_type": kind,
            "player_id": "synthetic-player",
            "event_id": f"event-{position}",
            "game_id": "game" if is_round else "",
            "bet_amount": "2.00" if is_round else "",
            "win_amount": "0.00" if is_round else "",
            "amount": amount,
            "balance_after": "",
            "funding_source": funding,
        })
    return prepare_player_view("synthetic.csv", "synthetic-player", "EUR",
                               normalize(pd.DataFrame(records)), VALIDATION, eda)


def round_at(elapsed_ns, funding="REAL"):
    return elapsed_ns, "ROUND", funding, ""


@pytest.mark.parametrize(("elapsed_ns", "sessions"), [
    (60 * MINUTE - 1, [(0, 1)]),
    (60 * MINUTE, [(0, 1)]),
    (60 * MINUTE + 1, [(0,), (1,)]),
])
def test_gap_is_strict_and_short_extract_edge_sessions_are_admitted(elapsed_ns, sessions):
    topology = prepare_activity_topology(prepared([round_at(0), round_at(elapsed_ns)]))

    assert [s.activity_positions for s in topology.sessions] == sessions
    assert topology.sessions[0].left_boundary == "extract_edge"
    assert topology.sessions[-1].right_boundary == "extract_edge"
    if len(sessions) == 2:
        assert topology.sessions[0].right_boundary == topology.sessions[1].left_boundary == "inactivity"
        assert topology.links[0].continuity_clear


def test_technical_events_do_not_divide_activities_and_existing_gaming_barriers_still_apply():
    topology = prepare_activity_topology(prepared([
        round_at(0),
        (10 * MINUTE, "FreeRoundChanged", "", ""),
        round_at(20 * MINUTE),
        (30 * MINUTE, "BalanceCorrection", "", "1.00"),
        round_at(40 * MINUTE),
        (50 * MINUTE, "balance_reconciliation", "", "-1.00"),
        round_at(60 * MINUTE),
    ]))

    assert topology.version == "activity-v1"
    assert [s.activity_positions for s in topology.sessions] == [(0, 2, 4, 6)]
    assert topology.sessions[0].context_positions == (1, 3, 5)
    assert [block.round_positions for block in topology.gaming_blocks] == [(0, 2), (4,), (6,)]
    assert [segment.initial_break for segment in topology.continuity_segments] == [
        ContinuityBreak(0), ContinuityBreak.CONFIGURED_EVENT, ContinuityBreak.CONFIGURED_EVENT,
    ]


def test_source_ties_residual_actions_funding_switch_and_self_exclusion_keep_separate_meanings():
    topology = prepare_activity_topology(prepared([
        round_at(0),
        (0, "GameAction:bet", "", ""),
        round_at(0),
        (0, "selfexclusevOn", "", ""),
        round_at(0),
        round_at(0, "BONUS"),
        round_at(0, "REAL"),
    ]))

    assert [s.activity_positions for s in topology.sessions] == [(0, 2, 4, 5, 6)]
    assert topology.sessions[0].context_positions == (1,)
    assert topology.outcome_positions == (3,)
    assert [(b.session_id, b.continuity_id, b.funding_source, b.round_positions)
            for b in topology.gaming_blocks] == [
        (1, 0, "REAL", (0,)), (1, 1, "REAL", (2, 4)), (1, 1, "BONUS", (5,)), (1, 1, "REAL", (6,)),
    ]
    assert topology.continuity_segments[1].event_slice == slice(1, 7)
    assert topology.continuity_segments[1].initial_break == ContinuityBreak.RESIDUAL_GAME_ACTION


def test_finance_bridges_the_activity_gap_and_gaming_gap_is_independently_configurable():
    view = prepared([round_at(0), (45 * MINUTE, "DepositWithdraw", "", "5.00"), round_at(90 * MINUTE)])
    topology = prepare_activity_topology(view)
    relaxed = prepare_activity_topology(view, gaming_gap_minutes=120)

    assert topology.activity_gap_minutes == topology.gaming_gap_minutes == 60
    assert topology.sessions == relaxed.sessions
    assert topology.sessions[0].activity_positions == (0, 1, 2)
    assert [b.round_positions for b in topology.gaming_blocks] == [(0,), (2,)]
    assert [b.round_positions for b in relaxed.gaming_blocks] == [(0, 2)]

    separate = prepare_activity_topology(prepared([round_at(0), round_at(61 * MINUTE)]), gaming_gap_minutes=120)
    assert [(b.session_id, b.round_positions) for b in separate.gaming_blocks] == [(1, (0,)), (2, (1,))]


def test_financial_only_sessions_keep_intersession_bonus_context_and_exclude_outcomes():
    topology = prepare_activity_topology(prepared([
        (0, "UpdateBonusBalance", "", "4.00"),
        (1 * MINUTE, "DepositWithdraw", "", "-3.00"),
        (71 * MINUTE, "UpdateBonusBalance", "", "10.00"),
        (72 * MINUTE, "DepositWithdraw", "", "0.00"),
        (73 * MINUTE, "selfexclusevOn", "", ""),
        (100 * MINUTE, "DepositWithdraw", "", "4.00"),
        (150 * MINUTE, "DepositWithdraw", "", "-1.00"),
        (160 * MINUTE, "UpdateBonusBalance", "", "-4.00"),
    ]))

    assert [s.activity_positions for s in topology.sessions] == [(1,), (5, 6)]
    link, = topology.links
    assert (link.from_session_id, link.to_session_id, link.context_positions, link.continuity_clear) == (
        1, 2, (2, 3), True,
    )
    assert topology.unassigned_context_positions == (0, 7)
    assert topology.outcome_positions == (4,)
    assert not topology.gaming_blocks


def test_confirmed_order_gap_is_hard_even_when_technical_row_and_rounds_tie():
    view = prepared([
        round_at(0),
        (0, "UpdateBonusBalance", "", "4.00"),
        round_at(0),
        round_at(0),
    ], orders=[1, 3, 4, 5])
    topology = prepare_activity_topology(view)

    assert [(s.history_segment_id, s.activity_positions) for s in topology.sessions] == [(0, (0,)), (1, (2, 3))]
    assert topology.sessions[0].right_boundary == topology.sessions[1].left_boundary == "source_order_gap"
    assert topology.links[0].context_positions == (1,)
    assert not topology.links[0].continuity_clear
    assert topology.continuity_segments[1].initial_break == ContinuityBreak.ORDER_GAP
    assert [b.round_positions for b in topology.gaming_blocks] == [(0,), (2, 3)]


def test_existing_conservative_barriers_disable_cross_session_relation_without_losing_context():
    topology = prepare_activity_topology(prepared([
        round_at(0),
        (70 * MINUTE, "UpdateBonusBalance", "", "8.00"),
        (71 * MINUTE, "GameAction:win", "", ""),
        round_at(95 * MINUTE),
    ]))

    assert topology.sessions[0].history_segment_id == topology.sessions[1].history_segment_id
    assert topology.sessions[0].right_boundary == topology.sessions[1].left_boundary == "inactivity"
    assert topology.links[0].context_positions == (1, 2)
    assert not topology.links[0].continuity_clear


def test_nonactivity_only_history_preserves_context_and_outcomes_without_a_session():
    topology = prepare_activity_topology(prepared([
        (0, "UpdateBonusBalance", "", "1.00"),
        (0, "selfexclusevOn", "", ""),
    ]))

    assert not topology.sessions and not topology.gaming_blocks and not topology.links
    assert topology.unassigned_context_positions == (0,)
    assert topology.outcome_positions == (1,)


def test_rejects_clipped_views_reversed_source_order_and_admin_barrier_configuration():
    view = prepared([round_at(0)])
    with pytest.raises(ValueError, match="full supplied history"):
        prepare_activity_topology(replace(view, observation_end=START))
    with pytest.raises(ValueError, match="chronological source order"):
        prepare_activity_topology(prepared([round_at(0), round_at(1)], orders=[2, 1]))
    with pytest.raises(ValueError, match="Self-exclusion"):
        prepare_activity_topology(prepared([(0, "selfexclusevOn", "", "")], eda=replace(
            EDA, additional_continuity_break_types=("selfexclusevOn",),
        )))
