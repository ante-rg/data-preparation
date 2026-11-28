from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

from gambling_research.features.f1_game_history import Destination, historical_context
from gambling_research.features.f1_inputs import Round, Session


def round_(position, stake, block, funding="REAL"):
    return Round(position, 0, 0, funding, Decimal(stake), Decimal(0), block)


def session(id_, *blocks):
    return Session("p", id_, blocks[0][0].position, blocks[-1][-1].position,
                   0, 0, "scope", "scope", 60, tuple(blocks), ())


def compare(origin, destination, scope="adjacent_switch"):
    return Destination(scope, "s2", origin, destination, SimpleNamespace(
        same_game=False, delta_eur=Fraction(7, 4), relative=Fraction(7, 2), direction=1,
        threshold_status=lambda policy: "both",
    ))


def test_exact_prior_quantiles_frozen_persistence_and_append_invariance():
    prior = tuple(round_(i, i + 1, "prior") for i in range(20))
    origin = round_(20, 1, "current")
    following = tuple(round_(i, 20, "current") for i in range(21, 31))
    current = session("s2", (origin, *following))
    games = {i: "B" for i in range(31)} | {20: "A"}
    earlier = session("s1", prior)
    rows = historical_context((earlier, current), games, [compare(origin, following[0])], Decimal(".25"))
    row = rows[0]
    assert row["prior_count"] == 20
    assert row["prior_p25_eur"] == 1.4375
    assert row["prior_median_eur"] == 2.625
    assert row["prior_p75_eur"] == 3.8125
    assert row["prior_p95_eur"] == 4.7625
    assert row["delta_from_prior_median_eur"] == 2.375
    assert row["relative_to_prior_median"] == 9.5 / 10.5
    assert row["above_prior_p95"] and not row["inside_prior_iqr"]
    for width in (1, 5, 10):
        assert row[f"rounds_{width}_complete"]
        assert row[f"rounds_{width}_median_eur"] == 5
        assert row[f"rounds_{width}_delta_from_prior_median_eur"] == 2.375
    future = session("s3", (round_(31, 0, "future"), round_(32, 200, "future")))
    assert historical_context((earlier, current, future), games | {31: "B", 32: "B"},
                              [compare(origin, following[0])], Decimal(".25")) == rows


def test_insufficient_funding_history_and_return_does_not_extend_run():
    previous = (round_(0, 1, "b", "BONUS"),)
    origin, destination, other, returned = (round_(i, 1, "r") for i in range(1, 5))
    games = {0: "B", 1: "A", 2: "B", 3: "C", 4: "B"}
    current = session("s2", (origin, destination, other, returned))
    records = historical_context((session("s1", previous), current), games,
                                 [compare(origin, destination), compare(destination, other)], None)
    a, b = records
    assert a["prior_count"] == 0 and not a["first_observed_game_visit"]
    assert b["prior_count"] == 0 and b["first_observed_game_visit"]
    assert a["rounds_1_complete"] and not a["rounds_5_complete"] and not a["rounds_10_complete"]
    assert a["inside_prior_iqr"] is None and a["prior_median_eur"] is None


def test_zero_reference_is_available_with_undefined_relative_change():
    earlier = session("s1", tuple(round_(i, 0, "old") for i in range(20)))
    origin, destination = round_(20, 1, "new"), round_(21, 2, "new")
    later = session("s2", (origin, destination))
    rows = historical_context((earlier, later), {i: "B" for i in range(22)} | {20: "A"},
                              [compare(origin, destination)], Decimal(1))
    row = rows[0]
    assert row["prior_reference_available"] and row["prior_median_eur"] == 0
    assert row["relative_to_prior_median"] is None and row["above_prior_p95"]
    assert row["rounds_1_relative_to_prior_median"] is None
