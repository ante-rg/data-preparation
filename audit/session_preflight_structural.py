"""Count F2/F4 eligibility on supplied v4 topology without running either model."""

from collections import Counter
from itertools import chain

import numpy as np

from gambling_research.features.f4_data import FUNDING, GAP_MINUTES, MIN_MODELED_ROUNDS
from gambling_research.features.time_series import CHARACTERISTICS


LENGTH_THRESHOLDS = (8, 24, 40, 48, 79)
_FUNDING_CODE = {name: index for index, name in enumerate(FUNDING)}
_NS_PER_SECOND = 1_000_000_000


def _histogram(histograms, key, values):
    values, counts = np.unique(values, return_counts=True)
    histograms.setdefault(key, Counter()).update(dict(zip(map(int, values), map(int, counts), strict=True)))


def _at_least(values):
    return len(values) - np.searchsorted(np.sort(values), LENGTH_THRESHOLDS)


def _f2_samples(stakes, payouts, gaps, block_starts):
    # Convert exact source cents and block-local gaps to the same units and
    # Float64 comparisons used to detect constant runs in the F2 extractor.
    yield "stake", stakes / 100, np.ones(len(stakes), dtype=bool), False
    yield "net_result", (payouts - stakes) / 100, np.ones(len(stakes), dtype=bool), False

    previous = np.roll(stakes, 1)
    valid = ~block_starts & (previous > 0)
    changes = np.zeros(len(stakes), dtype=float)
    np.divide(stakes - previous, previous, where=valid, out=changes)
    yield "stake_change", changes, valid, True
    yield "inter_round_seconds", gaps / _NS_PER_SECOND, ~block_starts, True

    valid = stakes > 0
    ratio = np.zeros(len(stakes), dtype=float)
    np.divide(payouts, stakes, where=valid, out=ratio)
    yield "payout_ratio", ratio, valid, False


def _f2_runs(values, valid, block_starts):
    adjacent_valid = valid[1:] & valid[:-1] & ~block_starts[1:]
    starts = np.flatnonzero(valid & np.r_[True, ~adjacent_valid])
    stops = np.flatnonzero(valid & np.r_[~adjacent_valid, True]) + 1
    changed = np.r_[False, adjacent_valid & (values[1:] != values[:-1])]
    last_change = np.maximum.accumulate(np.where(changed, np.arange(len(values)), -1))
    return starts, stops - starts, last_change[stops - 1] > starts


def _group_max(size, groups, values):
    maximum = np.zeros(size, dtype=int)
    np.maximum.at(maximum, groups, values)
    return maximum


def _f2_funding_signal(counts, histograms, key, block_sizes, run_lengths, varying, run_blocks,
                       run_sessions, n_sessions, starts_missing):
    lengths_varying = run_lengths[varying]
    sessions_varying = run_sessions[varying]
    runs_per_block = np.bincount(run_blocks, minlength=len(block_sizes))
    valid_blocks = int(np.count_nonzero(runs_per_block))
    max_by_block = _group_max(len(block_sizes), run_blocks, run_lengths)
    max_varying_by_block = _group_max(len(block_sizes), run_blocks[varying], lengths_varying)
    max_by_session = _group_max(n_sessions, run_sessions, run_lengths)
    max_varying_by_session = _group_max(n_sessions, sessions_varying, lengths_varying)
    observed_samples = int(run_lengths.sum())
    missing = int(block_sizes.sum()) - observed_samples
    start_missing = len(block_sizes) if starts_missing else 0
    for field, value in {
        "source_blocks": len(block_sizes),
        "blocks_with_valid_samples": valid_blocks,
        "blocks_without_valid_samples": len(block_sizes) - valid_blocks,
        "observed_samples": observed_samples,
        "missing_samples": missing,
        "undefined_samples_at_block_start": start_missing,
        "other_undefined_samples": missing - start_missing,
        "valid_runs": len(run_lengths),
        "constant_runs": len(run_lengths) - len(lengths_varying),
        "nonconstant_runs": len(lengths_varying),
        "blocks_split_by_missing": int(np.count_nonzero(runs_per_block > 1)),
        "extra_runs_from_missing": len(run_lengths) - valid_blocks,
    }.items():
        counts[f"{key}/{field}"] += value
    _histogram(histograms, f"{key}/valid_run_lengths", run_lengths)
    _histogram(histograms, f"{key}/nonconstant_run_lengths", lengths_varying)

    sessions_by_threshold = _at_least(max_varying_by_session)
    varying_sessions = dict(zip(LENGTH_THRESHOLDS, map(int, sessions_by_threshold), strict=True))
    for field, threshold_counts in (
        ("structural_runs", _at_least(run_lengths)),
        ("nonconstant_runs", _at_least(lengths_varying)),
        ("structural_blocks", _at_least(max_by_block)),
        ("nonconstant_blocks", _at_least(max_varying_by_block)),
        ("structural_sessions", _at_least(max_by_session)),
        ("nonconstant_sessions", sessions_by_threshold),
    ):
        for minimum, qualifying in zip(LENGTH_THRESHOLDS, threshold_counts, strict=True):
            counts[f"{key}/{field}_ge_{minimum}"] += int(qualifying)
    for minimum in LENGTH_THRESHOLDS:
        ceiling = ((len(CHARACTERISTICS) - 2) * varying_sessions[minimum]
                   + varying_sessions[max(minimum, 40)] + varying_sessions[max(minimum, 79)])
        counts[f"{key}/finite_cell_ceiling_ge_{minimum}"] += ceiling
    return max_by_session, max_varying_by_session


def _accumulate_f2(counts, histograms, stakes, payouts, gaps, block_starts, starts, sizes,
                   fundings, sessions, n_sessions):
    funding_blocks = [np.flatnonzero(fundings == code) for code in _FUNDING_CODE.values()]
    per_funding_max = np.zeros((len(FUNDING), n_sessions), dtype=int)
    per_funding_varying = np.zeros_like(per_funding_max)
    for signal, values, valid, starts_missing in _f2_samples(stakes, payouts, gaps, block_starts):
        run_starts, lengths, varying = _f2_runs(values, valid, block_starts)
        run_blocks = np.searchsorted(starts, run_starts, side="right") - 1
        for code, blocks in enumerate(funding_blocks):
            if not len(blocks):
                continue
            include = fundings[run_blocks] == code
            selected_blocks = run_blocks[include]
            key = f"f2/{FUNDING[code]}/{signal}"
            max_by_session, max_varying_by_session = _f2_funding_signal(
                counts, histograms, key, sizes[blocks], lengths[include], varying[include],
                np.searchsorted(blocks, selected_blocks), sessions[selected_blocks], n_sessions,
                starts_missing,
            )
            np.maximum(per_funding_max[code], max_by_session, out=per_funding_max[code])
            np.maximum(per_funding_varying[code], max_varying_by_session, out=per_funding_varying[code])

    for funding, block_ids, maximum, varying in zip(
        (*FUNDING, "all"), (*funding_blocks, np.arange(len(starts))),
        (*per_funding_max, per_funding_max.max(axis=0)),
        (*per_funding_varying, per_funding_varying.max(axis=0)), strict=True,
    ):
        key = f"f2/{funding}"
        counts[f"{key}/sessions_with_rounds"] += len(np.unique(sessions[block_ids]))
        for minimum, structural, nonconstant in zip(
            LENGTH_THRESHOLDS, _at_least(maximum), _at_least(varying), strict=True,
        ):
            counts[f"{key}/any_structural_sessions_ge_{minimum}"] += int(structural)
            counts[f"{key}/any_nonconstant_sessions_ge_{minimum}"] += int(nonconstant)


def _accumulate_f4(counts, histograms, namespace, sizes, funds, sessions, n_sessions):
    for funding in (*FUNDING, "all"):
        key = f"{namespace}/{funding}"
        include = slice(None) if funding == "all" else funds == _FUNDING_CODE[funding]
        selected_sizes = sizes[include]
        selected_sessions = sessions[include]
        after_warmup = selected_sizes - 1
        modeled = after_warmup >= MIN_MODELED_ROUNDS
        modeled_sessions = selected_sessions[modeled]
        lengths = after_warmup[modeled]
        sequences = np.bincount(modeled_sessions, minlength=n_sessions)
        modeled_rounds = np.zeros(n_sessions, dtype=int)
        np.add.at(modeled_rounds, modeled_sessions, lengths)
        sessions_with_rounds = len(np.unique(selected_sessions))
        n_modeled_sessions = int(np.count_nonzero(sequences))
        for field, value in {
            "eligible_rounds": int(selected_sizes.sum()),
            "source_blocks": len(selected_sizes),
            "warmup_rounds": len(selected_sizes),
            "rounds_after_warmup": int(after_warmup.sum()),
            "short_fragments": len(selected_sizes) - len(lengths),
            "short_fragment_rounds": int(after_warmup[~modeled].sum()),
            "modeled_rounds": int(lengths.sum()),
            "sequences": len(lengths),
            "within_fragment_edges": int(lengths.sum()) - len(lengths),
            "sessions_with_rounds": sessions_with_rounds,
            "sessions_after_warmup": len(np.unique(selected_sessions[after_warmup > 0])),
            "modeled_sessions": n_modeled_sessions,
            "sessions_without_modeled_sequences": n_sessions - n_modeled_sessions,
        }.items():
            counts[f"{key}/{field}"] += value
        _histogram(histograms, f"{key}/sequences_per_session", sequences)
        _histogram(histograms, f"{key}/modeled_rounds_per_session", modeled_rounds)
        _histogram(histograms, f"{key}/modeled_sequence_lengths", lengths)


def accumulate_structural(counts, histograms, *, times_ns, stakes, payouts, blocks, n_sessions):
    """Accumulate structural metrics and return per-account F4 counts for currency grouping.

    Inputs use source-row positions within a single validated account. The
    topology owns all declared boundaries. Qualified amounts are integer cents
    within Float64's exact integer range and qualified times fit signed int64.
    F4 assumes a supported currency with finite positive scale. F2 upper bounds
    account for the known 40- and 79-sample prerequisites among otherwise
    evaluable runs. Finite catch22 values and HMM outputs require a later run.
    """
    sizes = np.fromiter((len(block.round_indices) for block in blocks), dtype=int, count=len(blocks))
    funds = np.fromiter((_FUNDING_CODE[block.funding] for block in blocks), dtype=int, count=len(blocks))
    sessions = np.fromiter((block.session for block in blocks), dtype=int, count=len(blocks))
    starts = np.cumsum(sizes) - sizes
    n_rounds = int(sizes.sum())
    gap_ns = np.zeros(n_rounds, dtype=np.int64)
    block_starts = np.zeros(n_rounds, dtype=bool)
    block_starts[starts] = True
    if n_rounds:
        indices = list(chain.from_iterable(block.round_indices for block in blocks))
        round_stakes = np.fromiter((stakes[i] for i in indices), dtype=np.int64, count=n_rounds)
        round_payouts = np.fromiter((payouts[i] for i in indices), dtype=np.int64, count=n_rounds)
        round_times = np.fromiter((times_ns[i] for i in indices), dtype=np.int64, count=n_rounds)
        np.subtract(round_times[1:], round_times[:-1], out=gap_ns[1:], where=~block_starts[1:])
        _accumulate_f2(counts, histograms, round_stakes, round_payouts, gap_ns, block_starts,
                       starts, sizes, funds, sessions, n_sessions)

    f4 = Counter()
    _accumulate_f4(f4, histograms, "f4", sizes, funds, sessions, n_sessions)
    pilot_starts = np.flatnonzero(block_starts | (gap_ns > GAP_MINUTES * 60 * _NS_PER_SECOND))
    if len(pilot_starts) == len(starts):
        _accumulate_f4(f4, histograms, "f4_30m", sizes, funds, sessions, n_sessions)
    else:
        pilot_to_block = np.searchsorted(starts, pilot_starts, side="right") - 1
        _accumulate_f4(f4, histograms, "f4_30m", np.diff(pilot_starts, append=n_rounds),
                       funds[pilot_to_block], sessions[pilot_to_block], n_sessions)
    counts.update(f4)
    return f4
