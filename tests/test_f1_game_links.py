from decimal import Decimal
from fractions import Fraction
import json

import pytest

pa = pytest.importorskip("pyarrow")

from gambling_research.features.f1_game_links import (
    LINK_COMPOSITION_COVERAGE,
    LINK_COMPOSITION_FEATURES,
    describe_link_composition,
    session_composition,
    summarize_link_composition,
)
from gambling_research.features.f1_game_readiness import readiness
from gambling_research.features.f1_inputs import Round, Session


_D = Decimal


def _endpoint(real=None, bonus=None, mixed=None):
    return {"REAL": real or {}, "BONUS": bonus or {}, "MIXED": mixed or {}}


def _real(values):
    return {name.removeprefix("REAL_game_link_"): value for name, value in values.items()
            if name.startswith("REAL_game_link_")}


def test_session_game_totals_respect_funding_and_exact_identity():
    def round_(position, funding, stake, block):
        return Round(position, 0, 0, funding, _D(stake), _D("0"), block)

    session = Session("P", "S", 0, 5, 0, 0, "edge", "edge", 60, (
        (round_(0, "REAL", "0.1", "a"), round_(1, "REAL", "0.2", "a")),
        (round_(2, "BONUS", "2", "b"),),
        (round_(3, "REAL", "0.25", "c"), round_(4, "REAL", "3", "c")),
        (round_(5, "MIXED", "1.234", "d"),),
    ), ())
    ids = {0: "01", 1: "1", 2: "01", 3: "01", 4: "1", 5: "01"}
    assert session_composition(session, ids) == {
        "REAL": {"01": (2, Fraction(7, 20)), "1": (2, Fraction(16, 5))},
        "BONUS": {"01": (1, Fraction(2))},
        "MIXED": {"01": (1, Fraction(617, 500))},
    }


def test_link_fixed_origin_weights_shared_only_and_exact_currency_arithmetic():
    origin = _endpoint({"A": (2, _D("4")), "B": (1, _D("10")), "C": (1, _D("7"))})
    destination = _endpoint({"A": (1, _D("2")), "B": (3, _D("36")), "D": (1, _D("50"))})
    values = describe_link_composition(origin, destination, _D("0.3"))
    assert set(values) == LINK_COMPOSITION_FEATURES.keys() | LINK_COMPOSITION_COVERAGE.keys()
    real = _real(values)

    assert (real["origin_games"], real["destination_games"], real["shared_games"]) == (3, 3, 2)
    assert (real["destination_only_games"], real["origin_only_games"]) == (1, 1)
    assert real["jaccard"] == 0.5
    assert (real["origin_shared_rounds"], real["destination_shared_rounds"]) == (3, 4)
    assert (real["origin_shared_round_share"], real["destination_shared_round_share"]) == (0.75, 0.8)
    # Shared origin weights 2/3 and 1/3, with endpoint means (2, 10) and (2, 12).
    # Weighted native means 14/3 and 16/3. At rate 0.3 this is EUR 1.4 -> 1.6.
    assert real["controlled_origin_mean_eur"] == 1.4
    assert real["controlled_destination_mean_eur"] == 1.6
    assert real["controlled_change_eur"] == 0.2
    assert real["controlled_relative_change"] == pytest.approx(1 / 7)
    # Full observed native means 21/4 and 88/5. Delta 12.35 before FX.
    assert real["unrestricted_change_eur"] == 3.705
    assert real["unrestricted_relative_change"] == pytest.approx(247 / 105)
    assert real["unrestricted_minus_controlled_eur"] == 3.505
    assert real["unrestricted_minus_controlled_relative"] == pytest.approx(232 / 105)
    assert real["sign_agreement"] is True
    assert real["opposite_signs"] is False
    assert values["BONUS_game_link_jaccard"] is None
    assert values["MIXED_game_link_controlled_relative_change"] is None


def test_link_distinguishes_composition_only_within_game_and_reversed_direction():
    origin = _endpoint({"A": (9, Fraction(9)), "B": (1, Fraction(11))})
    composition_only = _endpoint({"A": (1, Fraction(1)), "B": (9, Fraction(99))})
    within_only = _endpoint({"A": (9, Fraction(18)), "B": (1, Fraction(12))})
    decreased = _endpoint({"A": (1, Fraction(0)), "B": (9, Fraction(90))})

    values = _real(describe_link_composition(origin, composition_only, _D("1")))
    assert values["jaccard"] == 1
    assert values["unrestricted_change_eur"] == 8
    assert values["controlled_change_eur"] == 0
    assert values["controlled_relative_change"] == 0
    assert values["sign_agreement"] is False
    assert values["opposite_signs"] is False

    values = _real(describe_link_composition(origin, within_only, _D("1")))
    assert values["unrestricted_change_eur"] == values["controlled_change_eur"] == 1
    assert values["unrestricted_minus_controlled_eur"] == 0
    assert values["unrestricted_minus_controlled_relative"] == 0
    assert values["sign_agreement"] is True

    values = _real(describe_link_composition(origin, decreased, _D("1")))
    assert (values["unrestricted_change_eur"], values["controlled_change_eur"]) == (7, -1)
    assert values["opposite_signs"] is True


def test_disjoint_game_sets_empty_endpoints_zero_baseline_and_missing_fx():
    origin = _endpoint({"A": (2, Fraction(0))})
    disjoint = _endpoint({"B": (1, Fraction(2))})
    shared = _endpoint({"A": (1, Fraction(2))})

    result = _real(describe_link_composition(origin, disjoint, _D("0.25")))
    assert result["both_endpoints_observed"]
    assert result["no_shared_games"]
    assert result["origin_shared_round_share"] == result["destination_shared_round_share"] == 0
    assert result["jaccard"] == 0
    assert result["unrestricted_change_eur"] == 0.5
    assert result["unrestricted_relative_change"] is None
    assert result["controlled_change_eur"] is None
    assert result["sign_agreement"] is None

    result = _real(describe_link_composition(origin, _endpoint(), _D("0.25")))
    assert result["jaccard"] == 0
    assert result["origin_shared_round_share"] == 0
    assert result["destination_shared_round_share"] is None
    assert not result["both_endpoints_observed"]
    assert not result["no_shared_games"]
    assert result["unrestricted_change_eur"] is None

    result = _real(describe_link_composition(origin, shared, _D("0.25")))
    assert result["controlled_change_eur"] == 0.5
    assert result["controlled_relative_change"] is None
    assert result["sign_agreement"] is True

    result = _real(describe_link_composition(shared, origin, None))
    assert result["unrestricted_relative_change"] == result["controlled_relative_change"] == -1
    assert result["controlled_change_eur"] is None
    assert result["unrestricted_change_eur"] is None
    assert result["fx_available"] is False
    assert result["sign_agreement"] is True

    result = _real(describe_link_composition(origin, shared, _D("1e-400")))
    assert result["controlled_change_eur"] is None
    assert result["controlled_direction"] == 1
    assert "REAL_game_link_controlled_change_eur" in result["invalid_numeric_fields"]


def test_composition_aggregates_use_paired_samples_and_equal_account_opportunities():
    origin = _endpoint({"A": (1, Fraction(2))})
    shared = _endpoint({"A": (1, Fraction(3))})
    disjoint = _endpoint({"B": (1, Fraction(2))})
    rows = [
        {"player_id": "one"} | describe_link_composition(origin, shared, _D("1")),
        {"player_id": "one"} | describe_link_composition(origin, disjoint, _D("1")),
        {"player_id": "one"} | describe_link_composition(origin, disjoint, _D("1")),
        {"player_id": "two"} | describe_link_composition(origin, shared, None),
        {"player_id": "three"} | describe_link_composition(origin, _endpoint(), _D("1")),
    ]
    summary = summarize_link_composition(rows)["REAL"]
    assert summary["both_endpoints_observed"]["links"] == 4
    assert summary["both_endpoints_observed"]["accounts"] == 2
    assert summary["no_shared_games"]["link_weighted_fraction"] == 0.5
    assert summary["no_shared_games"]["equal_account_weighted_fraction"] == pytest.approx(1 / 3)
    assert summary["shared_games"]["links"] == 2
    assert summary["paired_change_distributions"]["EUR"]["paired"]["links"] == 1
    assert summary["paired_change_distributions"]["EUR"]["unrestricted_change_eur"]["mean"] == 1
    assert summary["paired_change_distributions"]["fraction"]["paired"]["links"] == 2
    assert summary["paired_change_distributions"]["fraction"]["controlled_relative_change"]["mean"] == 0.5
    assert summary["sign_agreement"]["equal_account_weighted_fraction"] == 1
    assert summary["overlap"]["jaccard"]["both_endpoints_observed"]["available"] == 4
    json.dumps(summary, allow_nan=False)


def _readiness_tables():
    matrices, originals, baseline = {}, {}, {}
    for table, key in (("states", "session_id"), ("transitions", "transition_id")):
        keys = {"player_id": ["account"] * 40, key: [str(i) for i in range(40)]}
        original = [None if i == 2 else i for i in range(40)]
        added = [None if i == 0 else 2 * i for i in range(40)]
        constant = [0] * 40
        all_null = pa.array([None] * 40, type=pa.float64())
        matrices[table] = pa.table(keys | {"original": original, "added": added, "constant": constant,
                                          "all_null": all_null})
        originals[table] = pa.table(keys | {"original": original})
        baseline[table] = pa.table(keys | {"duplicate": added})
    return matrices, originals, baseline


def test_readiness_reports_coverage_exact_parity_and_pairwise_denominators():
    result = readiness(*_readiness_tables())
    states = result["states"]
    assert states["exact_original_f1_parity"] == {"columns": 1, "cells": 40}
    assert states["candidate"]["matrix"] == {
        "feature_count": 4, "available_cells": 118, "null_cells": 42, "zero_cells": 41, "nonfinite_cells": 0,
        "constant_columns": ["constant"], "all_null_columns": ["all_null"],
    }
    correlation = states["added_vs_original_f1"]["pairs"][0]
    assert (correlation["left"], correlation["right"], correlation["paired_finite_rows"]) == ("added", "original", 38)
    assert correlation["pearson_r"] == pytest.approx(1)
    assert correlation["high_abs_correlation"]
    assert not correlation["near_identical"]
    assert states["within_candidate_redundancy"]["pair_count"] == 6
    assert states["within_candidate_redundancy"]["calculation_status_counts"] == {
        "evaluable": 1, "constant_endpoint": 2, "insufficient_pairs": 3,
    }
    flagged = states["candidate_vs_f0"]["flagged"]
    assert len(flagged) == 2
    assert flagged[1]["paired_finite_rows"] == 39
    assert flagged[1]["near_identical"]
    assert flagged[1]["equal_fraction"] == 1
    json.dumps(result, allow_nan=False)


def test_readiness_rejects_reordered_keys_or_changed_original_nulls():
    candidate, original, baseline = _readiness_tables()
    baseline["states"] = baseline["states"].take(list(reversed(range(40))))
    with pytest.raises(ValueError, match="ordered common observation keys"):
        readiness(candidate, original, baseline)

    candidate, original, baseline = _readiness_tables()
    original["states"] = original["states"].set_column(2, "original", pa.array(list(range(40))))
    with pytest.raises(ValueError, match="exactly preserve original"):
        readiness(candidate, original, baseline)
