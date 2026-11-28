from collections import Counter
from decimal import Decimal
from itertools import groupby
from types import SimpleNamespace

import numpy as np
import pandas as pd

from audit.session_preflight_structural import accumulate_structural
from gambling_research.features.f4_data import ANNOTATION_FIELDS, AccountSequences, RawBlock, build_batch
from gambling_research.features.time_series import round_signals


_SECOND = 1_000_000_000


def _block(first, stop, session, funding):
    return SimpleNamespace(round_indices=list(range(first, stop)), session=session, funding=funding)


def _counts(times, stakes, payouts, blocks, n_sessions):
    counts, histograms = Counter(), {}
    f4 = accumulate_structural(counts, histograms, times_ns=times, stakes=stakes, payouts=payouts,
                               blocks=blocks, n_sessions=n_sessions)
    assert f4 == {key: value for key, value in counts.items() if key.startswith(("f4/", "f4_30m/"))}
    return counts, histograms


def test_f2_counts_match_round_signals_and_preserve_real_zeros_and_undefined_ratios():
    times = [i * _SECOND for i in range(33)]
    times[5] = times[4]
    stakes = [20] * 10 + [0] + list(range(1, 11)) + [0] + [40] * 11
    payouts = [stake + i % 3 for i, stake in enumerate(stakes)]
    blocks = [_block(0, 22, 0, "REAL"), _block(22, 24, 0, "BONUS"),
              _block(24, 25, 0, "REAL"), _block(25, 33, 1, "MIXED")]
    counts, histograms = _counts(times, stakes, payouts, blocks, 3)

    for funding in ("REAL", "BONUS", "MIXED"):
        valid = {}
        for block in (block for block in blocks if block.funding == funding):
            rows = block.round_indices
            signals = round_signals(pd.DataFrame({
                "bet_amount": [Decimal(stakes[i]).scaleb(-2) for i in rows],
                "win_amount": [Decimal(payouts[i]).scaleb(-2) for i in rows],
                "timestamp": [pd.Timestamp(times[i], unit="ns", tz="UTC") for i in rows],
            }))
            for name, samples in signals.items():
                valid.setdefault(name, []).append(samples)
        for name, sample_blocks in valid.items():
            key = f"f2/{funding}/{name}"
            runs_per_block = [[list(group) for missing, group in groupby(samples, key=lambda x: x is None)
                               if not missing] for samples in sample_blocks]
            runs = [run for group in runs_per_block for run in group]
            assert counts[f"{key}/missing_samples"] == sum(s.count(None) for s in sample_blocks)
            assert counts[f"{key}/observed_samples"] == sum(map(len, runs))
            assert counts[f"{key}/blocks_split_by_missing"] == sum(len(group) > 1 for group in runs_per_block)
            assert histograms[f"{key}/valid_run_lengths"] == Counter(map(len, runs))
            assert histograms[f"{key}/nonconstant_run_lengths"] == Counter(
                len(run) for run in runs if min(run) != max(run))

    assert histograms["f2/REAL/stake/valid_run_lengths"] == {22: 1, 1: 1}
    assert histograms["f2/REAL/payout_ratio/valid_run_lengths"] == {10: 2, 1: 1}
    assert counts["f2/REAL/payout_ratio/undefined_samples_at_block_start"] == 0
    assert counts["f2/REAL/payout_ratio/other_undefined_samples"] == 2
    assert counts["f2/REAL/stake_change/undefined_samples_at_block_start"] == 2
    assert counts["f2/REAL/stake_change/other_undefined_samples"] == 1
    assert counts["f2/all/any_structural_sessions_ge_8"] == 2
    assert counts["f2/all/any_nonconstant_sessions_ge_8"] == 2


def test_exact_f2_thresholds_and_ceiling_do_not_count_constant_runs_or_repeat_sessions():
    lengths = [8, 24, 40, 48, 79, 79]
    offsets = [0, *np.cumsum(lengths)]
    session_ids = [0, 0, 1, 1, 1, 2]
    blocks = [_block(start, stop, session, "REAL")
              for start, stop, session in zip(offsets[:-1], offsets[1:], session_ids, strict=True)]
    stakes = [75 + i % 2 for i in range(offsets[-2])] + [75] * 79
    counts, _ = _counts(range(len(stakes)), stakes, stakes, blocks, 4)
    key = "f2/REAL/stake"
    assert [counts[f"{key}/structural_runs_ge_{n}"] for n in (8, 24, 40, 48, 79)] == [6, 5, 4, 3, 2]
    assert [counts[f"{key}/nonconstant_blocks_ge_{n}"] for n in (8, 24, 40, 48, 79)] == [5, 4, 3, 2, 1]
    assert [counts[f"{key}/structural_sessions_ge_{n}"] for n in (8, 24, 40, 48, 79)] == [3, 3, 2, 2, 2]
    assert [counts[f"{key}/nonconstant_sessions_ge_{n}"] for n in (8, 24, 40, 48, 79)] == [2, 2, 1, 1, 1]
    assert [counts[f"{key}/finite_cell_ceiling_ge_{n}"] for n in (8, 24, 40, 48, 79)] == [42, 42, 22, 22, 22]
    assert counts["f2/REAL/net_result/nonconstant_runs_ge_8"] == 0


def _raw_f4(blocks, times, stakes, payouts):
    return tuple(RawBlock(
        block.funding,
        tuple(Decimal(stakes[i]).scaleb(-2) for i in block.round_indices),
        tuple(Decimal(payouts[i]).scaleb(-2) for i in block.round_indices),
        np.array(block.round_indices), np.array(block.round_indices),
        np.array([times[i] for i in block.round_indices]),
        np.zeros((len(block.round_indices), len(ANNOTATION_FIELDS)), dtype=int),
    ) for block in blocks)


def test_f4_counts_match_batch_with_funding_boundaries_and_30_minute_sensitivity():
    times = np.cumsum([0, 0, 1, 1800 * _SECOND, 1, 1, 1, 1, 1,
                       1800 * _SECOND + 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1])
    stakes = [i % 3 * 21 for i in range(len(times))]
    payouts = [i % 7 * 31 for i in range(len(times))]
    blocks_60 = [_block(0, 15, 0, "REAL"), _block(15, 20, 0, "BONUS"), _block(20, 23, 1, "MIXED")]
    blocks_30 = [_block(0, 9, 0, "REAL"), _block(9, 15, 0, "REAL"), *blocks_60[1:]]
    counts, histograms = _counts(times, stakes, payouts, blocks_60, 3)

    for label, blocks in (("f4", blocks_60), ("f4_30m", blocks_30)):
        account = AccountSequences("synthetic", "EUR", ("synthetic", 0), len(times), None,
                                   _raw_f4(blocks, times, stakes, payouts))
        batch = build_batch([account], {"EUR": Decimal(1)})
        for funding, coverage in batch.coverage["synthetic"]["by_funding"].items():
            for field in ("eligible_rounds", "source_blocks", "warmup_rounds", "short_fragments",
                          "short_fragment_rounds", "modeled_rounds", "sequences"):
                assert counts[f"{label}/{funding}/{field}"] == coverage[field]
    assert histograms["f4/all/sequences_per_session"] == {0: 2, 1: 1}
    assert histograms["f4_30m/all/sequences_per_session"] == {0: 2, 2: 1}
    assert histograms["f4_30m/all/modeled_sequence_lengths"] == {5: 1, 8: 1}
    assert counts["f4_30m/all/modeled_sessions"] == 1
    assert counts["f4_30m/all/sessions_without_modeled_sequences"] == 2
    assert counts["f4_30m/all/sessions_after_warmup"] == 2
    assert counts["f4_30m/all/within_fragment_edges"] == 11


def test_no_rounds_retains_financial_sessions_in_f4_denominator():
    counts, histograms = _counts([0], [None], [None], [], 1)
    for namespace in ("f4", "f4_30m"):
        assert counts[f"{namespace}/all/modeled_sessions"] == 0
        assert counts[f"{namespace}/all/sessions_without_modeled_sequences"] == 1
        assert histograms[f"{namespace}/all/sequences_per_session"] == {0: 1}
    assert counts["f2/all/any_structural_sessions_ge_8"] == 0
