from collections import Counter
from dataclasses import replace
from decimal import Decimal
from math import asinh, log

import numpy as np

from gambling_research.features.extraction import prepare_history
from gambling_research.features.f4_data import (
    ANNOTATION_FIELDS,
    AccountSequences,
    Batch,
    ModeledSequence,
    RawBlock,
    apply_scaler,
    build_batch,
    coverage_summary,
    fit_currency_scales,
    fit_scaler,
    make_folds,
    prepare_account,
)

from test_sequential_patterns import EDA, VALIDATION, event, source


def test_round_emissions_keep_funding_boundaries_ties_and_same_clock_finance(tmp_path):
    rows = (
        event(1, 0, "DepositWithdraw", amount="9"),
        event(2, 0),
        event(3, 0, "DepositWithdraw", amount="2"),
        event(4, 0, "UpdateBonusBalance"),
        event(5, 0, stake="4", payout="6"),
        event(6, 0, "selfexclusevOn"),
        event(7, 10, "DepositWithdraw", amount="-1"),
        event(8, 10, stake="0"),
        event(9, 10, "FreeRound", payout="0"),
        event(10, 20, payout="2"),
        event(11, 30),
        event(12, 40),
        event(13, 40, "UpdateBonusBalance", amount="2"),
        *(event(i, 40 + i - 14, funding="BONUS") for i in range(14, 20)),
        event(20, 1_900, funding="BONUS"),
        event(21, 1_901, funding="BONUS"),
        event(22, 1_902, "balance_reconciliation", amount="1"),
        event(23, 1_903, funding="BONUS"),
    )
    view = prepare_history(source(tmp_path, *rows), "synthetic", "EUR", VALIDATION, EDA)
    account = prepare_account(view, "synthetic_observation", ("p1", 1))
    batch = build_batch([account], {"EUR": Decimal(2)}, sensitivity=True)
    real, bonus = batch.sequences
    assert account.round_count == 15
    assert account.positive_stake_median == Decimal(2)
    assert batch.lengths == (5, 5)
    assert (real.funding, bonus.funding) == ("REAL", "BONUS")
    assert real.round_positions.tolist() == [1, 2, 3, 4, 5]
    assert real.source_positions.tolist() == [6, 9, 11, 12, 13]
    np.testing.assert_allclose(real.X[0], [log(3), asinh(1), 0, log(3) - log(2)])
    np.testing.assert_allclose(real.X[1], [0, 0, log(11), -log(3)])
    assert real.time_ns[1] - real.time_ns[0] == 10_000_000_000
    assert real.annotations[0, ANNOTATION_FIELDS.index("deposit_events")] == 1
    assert real.annotations[0, ANNOTATION_FIELDS.index("bonus_missing_events")] == 1
    assert real.annotations[1, ANNOTATION_FIELDS.index("withdrawal_events")] == 1
    assert real.annotations[2, ANNOTATION_FIELDS.index("free_spin_zero_events")] == 1
    assert real.annotations.sum() == 4
    assert bonus.annotations.sum() == 0
    record = batch.coverage["synthetic_observation"]
    assert (
        record["source_blocks"], record["warmup_rounds"], record["short_fragments"],
        record["short_fragment_rounds"], record["modeled_rounds"],
    ) == (4, 4, 2, 1, 10)
    assert record["by_funding"]["REAL"]["modeled_rounds"] == 5
    assert record["by_funding"]["MIXED"]["modeled_rounds"] == 0


def synthetic_account(key, currency="EUR", value=2, stratum=("p1", 1), bad=False):
    count = 13 if bad else 6
    stakes = (Decimal(value),) * count
    payouts = (Decimal(0),) * count
    if bad:
        payouts = payouts[:6] + (Decimal("1e1000"),) + payouts[7:]
    indices = np.arange(count)
    block = RawBlock(
        "REAL", stakes, payouts, indices, indices + 2, indices * 1_000_000_000,
        np.zeros((count, len(ANNOTATION_FIELDS)), dtype=int),
    )
    return AccountSequences(key, currency, stratum, count, Decimal(value), (block,))


def test_bad_emissions_split_before_the_next_warmup_and_unknown_currency_is_unscored():
    eligible = synthetic_account("eligible", bad=True)
    unsupported = synthetic_account("unsupported", currency="GBP")
    batch = build_batch([eligible, unsupported], {"EUR": Decimal(2)})
    assert batch.lengths == (5, 5)
    assert [sequence.round_positions.tolist() for sequence in batch.sequences] == [
        [1, 2, 3, 4, 5], [8, 9, 10, 11, 12],
    ]
    coverage = coverage_summary(batch)
    assert coverage["accounts_with_modeled_rounds"] == 1
    assert coverage["totals"]["warmup_rounds"] == 2
    assert coverage["totals"]["unscorable_rounds"] == 1
    assert coverage["by_currency"]["GBP"]["unsupported_currency_rounds"] == 6
    assert coverage["by_funding"]["REAL"]["modeled_rounds"] == 10


def test_currency_scale_uses_account_medians_and_requires_five_fit_accounts():
    fit = [synthetic_account(f"eur-{i}", value=value) for i, value in enumerate((1, 2, 3, 4, 900))]
    fit += [synthetic_account(f"gbp-{i}", currency="GBP") for i in range(4)]
    fit += [synthetic_account(f"unknown-{i}", currency="UNKNOWN") for i in range(6)]
    fit.append(replace(synthetic_account("no-positive-stake"), positive_stake_median=None))
    assert fit_currency_scales(fit) == {"EUR": Decimal(3)}
    held_out = [synthetic_account("gbp-new", currency="GBP"), synthetic_account("eur-new", value=900)]
    assert build_batch(held_out, fit_currency_scales(fit)).lengths == (5,)


def test_grouped_folds_are_disjoint_stratified_and_invariant_to_input_order():
    accounts = [
        synthetic_account(f"{package}-{band}-{index}", stratum=(package, band))
        for package, n in (("p1", 7), ("p2", 5))
        for band in range(1, 5)
        for index in range(n)
    ]
    strata = {account.key: account.stratum for account in accounts}
    folds = make_folds(accounts)
    assert folds == make_folds(accounts[::-1])
    assert tuple(map(len, folds)) == (16, 16, 16)
    assert Counter(key for fold in folds for key in fold) == dict.fromkeys(strata, 1)
    counts = [Counter(strata[key] for key in fold) for fold in folds]
    for stratum in set(strata.values()):
        observed = [fold[stratum] for fold in counts]
        assert max(observed) - min(observed) <= 1


def test_fit_scaler_keeps_constant_dimensions_and_is_frozen_for_application():
    indices = np.arange(5)
    sequence = ModeledSequence(
        "fit", "REAL", np.array([[0, 10, 4], [1, 10, 2], [2, 10, 0], [3, 10, -2], [4, 10, -4]]),
        indices, indices + 2, indices, np.zeros((5, len(ANNOTATION_FIELDS)), dtype=int),
    )
    scaler = fit_scaler(Batch((sequence,), {}))
    np.testing.assert_array_equal(scaler.center, [2, 10, 0])
    np.testing.assert_array_equal(scaler.scale, [2, 1, 4])
    assert scaler.zero_iqr.tolist() == [False, True, False]
    raw_application = np.array([[6, 11, 8]])
    app = replace(sequence, key="application", X=raw_application)
    np.testing.assert_array_equal(apply_scaler(Batch((app,), {}), scaler).X, [[2, 1, 2]])
    np.testing.assert_array_equal(raw_application, [[6, 11, 8]])
