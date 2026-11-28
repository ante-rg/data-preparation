"""Hand-derived signal, source alignment and game-boundary cases."""

from dataclasses import replace
from decimal import Decimal, MAX_EMAX
import math
from pathlib import Path

import pandas as pd
import pytest

from gambling_research.eda.coverage import prepare_player_view
from gambling_research.features.common_data import ACCOUNT_NAMESPACE, ResearchIdentity, prepare_common_account
from gambling_research.features.f2_session_signals import SECOND_NS, Round, iter_blocks, segment_block
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.time_series import _catch22, round_signals
from gambling_research.normalization import normalize
from test_activity_topology import EDA, VALIDATION


START = pd.Timestamp("2026-01-01T00:00:00Z")
FX = FixedFXSnapshot.load(Path(__file__).resolve().parents[1] / "config/fx_eur_nbk_2026-11-26_v1.toml")


def _fixture(rows, *, orders=None, gap=60):
    records = []
    for i, (elapsed_ns, kind, game, stake, payout, funding, amount) in enumerate(rows):
        records.append({"player_id": "fixture", "event_id": f"event-{i}",
                        "event_order": str(i + 1 if orders is None else orders[i]),
                        "timestamp": (START + pd.Timedelta(elapsed_ns, unit="ns")).isoformat(),
                        "event_type": kind, "game_id": game, "bet_amount": stake, "win_amount": payout,
                        "funding_source": funding, "amount": amount, "balance_after": ""})
    events = normalize(pd.DataFrame(records))
    view = prepare_player_view("fixture.csv", "fixture", "EUR", events, VALIDATION, EDA)
    common = prepare_common_account(view, source_package="p1", namespace=ACCOUNT_NAMESPACE, currency_status="known",
                                    fx=FX, identity=ResearchIdentity(b"f2-test" * 5), gaming_gap_minutes=gap)
    return view, common.tables


def _round_at(ns, *, game="A", funding="REAL", stake="2", payout="0"):
    return ns, "ROUND", game, stake, payout, funding, ""


def _event_at(ns, kind, amount=""):
    return ns, kind, "", "", "", "", amount


def _runs_and_coverage(*sample_rows):
    rounds = tuple(Round(position, order, ns, game, Decimal(stake), Decimal(payout))
                   for position, order, ns, game, stake, payout in sample_rows)
    runs, diagnostics = segment_block(rounds)
    coverage = {(row["policy"], row["signal"]): row for row in diagnostics}
    return runs, coverage


def _signal(runs, policy, signal):
    return [(run.first_position, run.last_position, run.predecessor_position, run.values)
            for run in runs if (run.policy, run.signal) == (policy, signal)]


def test_game_aba_splits_money_and_resets_stake_change_at_each_switch():
    runs, coverage = _runs_and_coverage(
        (3, 4, 0, "A", "2", "0"),
        (6, 7, 1, "A", "4", "4"),
        (7, 8, 1, "B", "8", "8"),
        (8, 9, SECOND_NS + 1, "B", "2", "4"),
        (10, 11, SECOND_NS + 1, "A", "1", "0"),
        (11, 12, 2 * SECOND_NS + 1, "A", "0", "0"),
    )
    assert _signal(runs, "A", "stake_change") == [(6, 11, 3, (1.0, 1.0, -0.75, -0.5, -1.0))]
    assert _signal(runs, "B", "stake_change") == [
        (6, 6, 3, (1.0,)), (8, 8, 7, (-0.75,)), (11, 11, 10, (-1.0,)),
    ]
    assert _signal(runs, "B", "stake") == [
        (3, 6, None, (2.0, 4.0)), (7, 8, None, (8.0, 2.0)), (10, 11, None, (1.0, 0.0)),
    ]
    assert _signal(runs, "B", "net_result") == [
        (3, 6, None, (-2.0, 0.0)), (7, 8, None, (0.0, 2.0)), (10, 11, None, (-1.0, 0.0)),
    ]
    assert _signal(runs, "B", "payout_ratio") == [
        (3, 6, None, (0.0, 1.0)), (7, 8, None, (1.0, 2.0)), (10, 10, None, (0.0,)),
    ]
    expected_pace = [(6, 11, 3, (1e-9, 0.0, 1.0, 0.0, 1.0))]
    assert _signal(runs, "A", "inter_round_seconds") == _signal(runs, "B", "inter_round_seconds") == expected_pace
    pace_a, pace_b = [run for run in runs if run.signal == "inter_round_seconds"]
    assert pace_a.values is pace_b.values
    assert coverage["B", "stake_change"] == {
        "policy": "B", "signal": "stake_change", "observed_samples": 3, "missing_samples": 3,
        "undefined_samples": 3, "invalid_samples": 0, "sequences": 3, "game_boundaries": 2,
    }
    assert coverage["A", "inter_round_seconds"] | {"policy": "B"} == coverage["B", "inter_round_seconds"]
    assert (pace_a.first_source_order, pace_a.last_source_order) == (7, 12)


def test_invalid_finite_conversion_and_undefined_denominators_remain_distinct():
    runs, coverage = _runs_and_coverage(
        (0, 1, 0, "A", "1e-600000", "1e600000"),
        (1, 2, 0, "A", "1e600000", "1e-600000"),
        (2, 3, 0, "A", "1e-600000", "0"),
        (3, 4, 0, "A", "0", "0"),
        (4, 5, 0, "A", "0.30", "0.90"),
        (5, 6, 0, "A", "0.60", "0.60"),
    )
    assert _signal(runs, "A", "stake") == [(3, 5, None, (0.0, 0.3, 0.6))]
    assert _signal(runs, "A", "net_result") == [(3, 5, None, (0.0, 0.6, 0.0))]
    assert _signal(runs, "A", "payout_ratio") == [(2, 2, None, (0.0,)), (4, 5, None, (3.0, 1.0))]
    assert _signal(runs, "A", "stake_change") == [(2, 3, 1, (-1.0, -1.0)), (5, 5, 4, (1.0,))]
    assert coverage["A", "stake_change"]["undefined_samples"] == 2
    assert coverage["A", "stake_change"]["invalid_samples"] == 1
    assert coverage["A", "payout_ratio"]["undefined_samples"] == 1
    assert coverage["A", "payout_ratio"]["invalid_samples"] == 2


def test_decimal_maximum_exponent_does_not_suppress_other_signals():
    high, low = f"1e{MAX_EMAX}", f"1e-{MAX_EMAX}"
    runs, coverage = _runs_and_coverage(
        (0, 1, 0, "A", high, low),
        (1, 2, 0, "A", low, high),
        (2, 3, 0, "A", high, high),
        (3, 4, 0, "A", f"2e{MAX_EMAX}", high),
    )
    assert _signal(runs, "A", "net_result") == [(2, 2, None, (0.0,))]
    assert _signal(runs, "A", "stake_change") == [(1, 1, 0, (-1.0,)), (3, 3, 2, (1.0,))]
    assert _signal(runs, "A", "payout_ratio") == [(2, 3, None, (1.0, 0.5))]
    assert coverage["A", "stake"]["invalid_samples"] == 4


def test_a_reproduces_legacy_round_signals_with_source_gaps_ties_and_zeroes():
    view, tables = _fixture([
        _round_at(0, game="A", stake="2.10", payout="0"),
        _event_at(1, "FreeRoundChanged"),
        _round_at(1, game="B", stake="4.20", payout="0.60"),
        _round_at(1, game="B", stake="0", payout="1.50"),
        _round_at(2, game="A", stake="0.30", payout="0.90"),
    ])
    [(block, rounds)] = iter_blocks(view, tables["sessions"], tables["gaming_blocks"])
    assert block["round_count"] == 4
    runs, _ = segment_block(rounds)
    lookup = {round_.position: index for index, round_ in enumerate(rounds)}
    observed = {signal: [None] * len(rounds) for signal in round_signals(view.rounds)}
    for run in runs:
        if run.policy == "A":
            observed[run.signal][lookup[run.first_position]:lookup[run.last_position] + 1] = run.values
    assert observed == round_signals(view.rounds)
    assert observed["inter_round_seconds"] == [None, 1e-9, 0.0, 1e-9]


def test_authenticated_common_blocks_keep_all_existing_boundaries_and_funding():
    rows = [
        _round_at(0),
        _event_at(0, "selfexclusevOn"),
        _round_at(0),
        _event_at(SECOND_NS, "GameAction:bet"),
        _round_at(2 * SECOND_NS),
        _round_at(3 * SECOND_NS, funding="BONUS"),
        _round_at(4 * SECOND_NS, funding="MIXED"),
        _round_at(5 * SECOND_NS),
        _event_at(6 * SECOND_NS, "BalanceCorrection", "1"),
        _round_at(7 * SECOND_NS),
        _round_at(8 * SECOND_NS),
        _event_at(2700 * SECOND_NS, "DepositWithdraw", "1"),
        _round_at(4800 * SECOND_NS),
        _round_at(4801 * SECOND_NS),
        _round_at(4802 * SECOND_NS),
        _round_at(11405 * SECOND_NS),
        _event_at(11406 * SECOND_NS, "UnknownProviderEvent"),
        _round_at(11407 * SECOND_NS),
        _round_at(11408 * SECOND_NS, game=""),
        _round_at(11409 * SECOND_NS),
    ]
    view, common = _fixture(rows, orders=[i + 1 + (i >= 13) for i in range(len(rows))])
    blocks = list(iter_blocks(view, common["sessions"], common["gaming_blocks"]))
    assert [(block["funding_source"], tuple(round_.position for round_ in rounds)) for block, rounds in blocks] == [
        ("REAL", (0, 2)), ("REAL", (4,)), ("BONUS", (5,)), ("MIXED", (6,)), ("REAL", (7,)),
        ("REAL", (9, 10)), ("REAL", (12,)), ("REAL", (13, 14)), ("REAL", (15,)),
        ("REAL", (17,)), ("REAL", (19,)),
    ]
    assert len(common["sessions"]) == 3
    assert blocks[0][0]["session_id"] == blocks[6][0]["session_id"]
    assert blocks[6][0]["session_id"] != blocks[7][0]["session_id"]
    assert all(_signal(segment_block(rounds)[0], "A", "inter_round_seconds") == []
               for _, rounds in blocks if len(rounds) == 1)
    assert _signal(segment_block(blocks[0][1])[0], "A", "inter_round_seconds") == [(2, 2, 0, (0.0,))]


def test_activity_session_boundary_is_kept_with_a_longer_gaming_gap():
    view, common = _fixture([_round_at(0), _round_at(3600 * SECOND_NS + 1)], gap=120)
    blocks = list(iter_blocks(view, common["sessions"], common["gaming_blocks"]))
    assert [(rounds[0].position, len(rounds)) for _, rounds in blocks] == [(0, 1), (1, 1)]
    assert blocks[0][0]["session_id"] != blocks[1][0]["session_id"]


@pytest.mark.parametrize(("field", "wrong"), [
    ("first_round_position", 1), ("last_round_source_order", 999), ("funding_source", "MIXED"),
    ("continuity_segment", 99), ("round_count", 1), ("player_id", "wrong-owner"),
])
def test_iter_blocks_rejects_misaligned_common_block_reference(field, wrong):
    view, common = _fixture([_round_at(0), _round_at(1)])
    block = common["gaming_blocks"][0] | {field: wrong}
    with pytest.raises(ValueError, match="Common gaming block"):
        list(iter_blocks(view, common["sessions"], [block]))


def test_catch22_estimates_are_invariant_to_positive_native_scale_on_fixture():
    pytest.importorskip("pycatch22")
    rounds = tuple(
        Round(i, i + 1, (i * i + 2 * i) * SECOND_NS, "A" if i < 96 else "B",
              Decimal(7 + (i * i + 3 * i) % 37) / 4, Decimal((i**3 + 31 * i) % 71) / 2)
        for i in range(192)
    )
    scaled = tuple(replace(round_, stake=round_.stake * 4096, payout=round_.payout * 4096) for round_ in rounds)
    runs, diagnostics = segment_block(rounds)
    scaled_runs, scaled_diagnostics = segment_block(scaled)
    assert diagnostics == scaled_diagnostics
    for original, equivalent in zip(runs, scaled_runs, strict=True):
        factor = 4096 if original.signal in {"stake", "net_result"} else 1
        assert tuple(value * factor for value in original.values) == equivalent.values
        left = _catch22(list(original.values))
        right = _catch22(list(equivalent.values))
        for first, second in zip(left, right, strict=True):
            if math.isfinite(first):
                assert second == pytest.approx(first, rel=1e-12, abs=1e-12)
            else:
                assert not math.isfinite(second)
