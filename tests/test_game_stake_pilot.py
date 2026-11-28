"""Hand-derived boundaries for the standalone game-aware research scan."""

from decimal import Decimal

import numpy as np
import pytest

from audit.game_stake_pilot import extract_account
from gambling_research.features.f2_session_signals import Round


def block(funding, stakes, games, *, session="s0"):
    return {"session_id": session, "funding_source": funding}, tuple(
        Round(i, i, i * 1_000_000_000, game, Decimal(stake), Decimal(0))
        for i, (stake, game) in enumerate(zip(stakes, games, strict=True))
    )


def test_exact_money_and_threshold_boundaries():
    sample = [block("REAL", ["0", ".20", ".30", "10"], ["a", "a", "b", "b"])]
    exact, _, switches = extract_account(sample, Decimal(1), 0, {"s0": 0})
    under, _, _ = extract_account(sample, Decimal("0.9999999999999999999999999999999999"), 0, {"s0": 0})
    assert exact["delta_eur"].tolist()[:2] == [.20, .10]
    assert exact["band"].tolist() == [0, 2, 2]
    assert under["band"].tolist() == [0, 1, 2]
    assert exact["absolute_level"][1] == 1
    assert under["absolute_level"][1] == 0
    assert exact["relative_level"][1] == 3
    assert np.isnan(exact["relative"][0]) and exact["relative_level"][0] == -1
    assert exact["previous_zero"].tolist() == [True, False, False]
    assert len(switches) == 1 and switches[0]["first_game"]


def test_funding_block_isolation_and_past_only_response():
    past = block("REAL", ["1"] * 10 + ["3"] * 10, ["b"] * 20)
    bonus = block("BONUS", ["9"], ["b"])
    switch = block("REAL", ["2", "5", "4", "3", "2", "1", "50"], ["a", "b", "b", "b", "b", "b", "c"], session="s1")
    extra = block("REAL", ["999"] * 30, ["b"] * 30, session="s1")
    sessions = {"s0": 0, "s1": 1}
    pairs, references, switches = extract_account([past, bonus, switch], Decimal(1), 0, sessions)
    later_pairs, later_refs, later_switches = extract_account([past, bonus, switch, extra], Decimal(1), 0, sessions)
    np.testing.assert_array_equal(pairs, later_pairs[:len(pairs)])
    for field in references.dtype.names:
        np.testing.assert_array_equal(references[field], later_refs[field][:len(references)])
    assert switches == later_switches
    assert len(pairs) == 25 and not any(pairs["funding"] == 1)
    assert references[20]["count"] == 0 and not references[20]["first_game"]
    assert references[22]["count"] == 20
    assert references[22]["median_eur"] == 2 and references[22]["p95_eur"] == 3
    assert references[22]["relative"] == pytest.approx(1.5)
    first = switches[0]
    assert first["above_destination_p95"] and first["large_above_destination_p95"]
    assert first["response"]["5"]["delta_reference_eur"] == 1
    assert first["response"]["5"]["delta_previous_eur"] == 1
    assert first["response"]["10"] is None
    assert switches[1]["first_game"] and switches[1]["count"] == 0
