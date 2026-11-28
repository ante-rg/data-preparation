"""Hand-derived tests for the aggregate-only stake-change experiment."""

import numpy as np
import pytest

from audit.game_stake_summary import describe, summarize_pairs


def test_event_and_equal_account_quantiles_use_metric_available_records():
    result = describe([0, 0, 0, 8, np.nan], [1, 1, 1, 2, 3])
    assert result["pairs"] == 4
    assert result["accounts"] == 2
    assert result["event_weighted"]["mean"] == 2
    assert result["event_weighted"]["p75"] == 2
    assert result["equal_account_weighted"]["mean"] == 4
    assert result["equal_account_weighted"]["p50"] == 0
    assert result["equal_account_weighted"]["p75"] == 8
    assert describe([np.nan], [1])["equal_account_weighted"] is None


def test_pair_summary_uses_exact_levels_and_reports_missing_and_directional_denominators():
    kinds = [
        ("account", "i4"), ("session", "i4"), ("funding", "i1"), ("band", "i1"), ("switch", "?"),
        ("previous_native", "f8"), ("current_native", "f8"), ("previous_eur", "f8"), ("current_eur", "f8"),
        ("delta_eur", "f8"), ("relative", "f8"), ("direction", "i1"), ("absolute_level", "i1"),
        ("relative_level", "i1"), ("elapsed", "f8"),
    ]
    pairs = np.array([
        (1, 1, 0, 4, False, 1., 2., 1., 2., 1., 1., 1, 4, 4, 1.),
        (1, 1, 0, 4, False, 1.5, 1.75, 1.5, 1.75, .25, 1/6, 1, 2, 1, 1.),
        (1, 2, 0, 4, True, 1., .5, 1., .5, -.5, -.5, -1, 3, 3, 0.),
        (2, 3, 0, 4, False, 1., 1., 1., 1., 0., 0., 0, 0, 0, 1.),
        (2, 3, 0, 2, False, .2, .1, .2, .1, -.1, -.5, -1, 1, 3, 1.),
        (2, 3, 0, 0, False, 0., 1., 0., 1., 1., np.nan, 1, 4, -1, 1.),
        (3, 4, 1, 2, True, .2, .1, .2, .1, -.1, -.5, -1, 1, 3, 1.),
    ], dtype=kinds)
    report = summarize_pairs(pairs)["fundings"]
    real = report["REAL"]
    assert real["all_pairs"]["counts"]["relative_unavailable"] == 1
    assert real["all_pairs"]["counts"]["previous_zero_stake"] == 1
    assert real["all_pairs"]["counts"]["relative_unavailable_other_than_previous_zero"] == 0
    assert report["BONUS"]["cross_game"]["counts"]["pairs"] == 1
    assert report["MIXED"]["all_pairs"]["counts"]["pairs"] == 0

    group = real["all_pairs"]
    grid = group["threshold_grid"]
    cell = next(c for c in grid["cells"] if c["absolute_eur"] == "0.20" and c["relative_fraction"] == "0.50")
    assert grid["evaluable_pairs"] == 5
    assert cell["absolute_pass_with_other_input_unavailable"] == 1
    assert (cell["both"]["pairs"], cell["absolute_only"]["pairs"], cell["relative_only"]["pairs"]) == (2, 1, 1)
    assert cell["both"]["accounts"] == 1
    assert cell["both"]["sessions"] == 2
    assert cell["both"]["event_rate"] == 2/5
    assert cell["both"]["equal_account_rate"] == pytest.approx(1/3)
    assert cell["both"]["increase"]["event_rate"] == 1/2
    assert cell["both"]["decrease"]["event_rate_all_jointly_evaluable"] == 1/5

    assert group["joint_magnitude_bins"]["all_pairs"]["counts"][0][0] == 1
    assert group["joint_magnitude_bins"]["all_pairs"]["counts"][3][3] == 1
    assert group["joint_magnitude_bins"]["changed_pairs"]["jointly_evaluable_pairs"] == 4
    assert group["distributions"]["changed_pairs"]["signed_change_eur"]["pairs"] == 5

    matched = real["bands"]["ge1_lt2"]["matched_accounts"]
    assert matched["accounts_with_both_pair_types"] == 1
    assert matched["within_game"]["rates"]["changed"]["event_rate"] == 1
    assert matched["cross_game"]["rates"]["decrease"]["equal_account_rate"] == 1
    assert not matched["cross_game"]["sufficient_support"]
