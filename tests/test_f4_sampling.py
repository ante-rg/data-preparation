from dataclasses import replace
from decimal import Decimal

import numpy as np
import pytest

from gambling_research.features.f4_data import ANNOTATION_FIELDS, AccountSequences, RawBlock, build_batch
from gambling_research.features.f4_sampling import sample_fit_batch


def _account(key, currency, *blocks):
    raw_blocks = []
    first_round = 0
    for funding, first_source, modeled_size, deposits in blocks:
        size = modeled_size + 1
        annotations = np.zeros((size, len(ANNOTATION_FIELDS)), dtype=int)
        annotations[:, ANNOTATION_FIELDS.index("deposit_events")] = deposits
        raw_blocks.append(RawBlock(
            funding,
            (Decimal(2),) * size,
            (Decimal(0),) * size,
            np.arange(first_round, first_round + size),
            np.arange(first_source, first_source + size),
            np.arange(size) * 1_000_000_000,
            annotations,
        ))
        first_round += size
    return AccountSequences(key, currency, ("p1", 1), first_round, Decimal(2), tuple(raw_blocks))


def _panel():
    accounts = (
        _account("A", "EUR", ("REAL", 10, 5, 1), ("BONUS", 30, 5, 2)),
        _account("B", "USD", ("REAL", 50, 5, 3), ("MIXED", 70, 5, 4)),
        _account("no-scale", "GBP", ("REAL", 90, 5, 0)),
    )
    return accounts, build_batch(accounts, {"EUR": Decimal(2), "USD": Decimal(2)})


def test_whole_sequence_round_robin_and_coverage_are_exact():
    accounts, batch = _panel()
    sampled, summary = sample_fit_batch(batch, accounts, limit=15)
    # SHA-256 ranks B before A. In the first pass B takes REAL and A
    # takes BONUS. B takes MIXED in the second pass. Original output
    # order puts A's selection before either of B's sequences.
    expected = [("A", "BONUS", 31), ("B", "REAL", 51), ("B", "MIXED", 71)]
    assert [(row.key, row.funding, row.source_positions[0]) for row in sampled.sequences] == expected
    assert sampled.lengths == (5, 5, 5)
    for part, original in zip(sampled.sequences, batch.sequences[1:], strict=True):
        assert part is original
    assert summary["subsampling_used"]
    assert summary["available_accounts"] == summary["retained_accounts"] == 2
    assert summary["totals"] == {
        "available_rounds": 20,
        "retained_rounds": 15,
        "retained_round_fraction": 0.75,
        "available_sequences": 4,
        "retained_sequences": 3,
        "retained_sequence_fraction": 0.75,
    }
    assert summary["by_observation"]["A"]["retained_round_fraction"] == 0.5
    assert summary["by_currency"]["GBP"]["retained_round_fraction"] is None
    assert summary["by_funding"]["MIXED"]["retained_rounds"] == 5
    assert summary["by_sequence_length"]["5"] == summary["totals"]
    assert sampled.coverage["A"]["modeled_rounds"] == 5
    assert sampled.coverage["A"]["subsampled_out_rounds"] == 5
    assert sampled.coverage["A"]["subsampled_out_sequences"] == 1
    assert sampled.coverage["A"]["eligible_rounds"] == 12
    assert sampled.coverage["A"]["deposit_events"] == 10
    assert sampled.coverage["A"]["by_funding"]["REAL"]["deposit_events"] == 0
    assert sampled.coverage["A"]["by_funding"]["BONUS"]["subsampled_out_rounds"] == 0
    assert sampled.coverage["no-scale"]["unsupported_currency_rounds"] == 6
    assert batch.coverage["A"]["modeled_rounds"] == 10
    assert batch.coverage["A"]["deposit_events"] == 15


def test_rank_and_digest_are_independent_of_input_order():
    accounts, batch = _panel()
    forward, first = sample_fit_batch(batch, accounts, limit=15)
    reverse_batch = replace(batch, sequences=batch.sequences[::-1])
    reverse, second = sample_fit_batch(reverse_batch, accounts[::-1], limit=15)
    assert all(left is right for left, right in zip(forward.sequences, reverse.sequences[::-1], strict=True))
    assert first == second
    assert len(first["selection_sha256"]) == 64


def test_does_not_cut_a_sequence_to_fill_the_cap():
    accounts = (_account("account", "EUR", ("REAL", 1, 8, 0), ("REAL", 20, 5, 0)),)
    batch = build_batch(accounts, {"EUR": Decimal(2)})
    sampled, stats = sample_fit_batch(batch, accounts, limit=6)
    assert sampled.lengths == (5,)
    assert sampled.sequences[0] is batch.sequences[1]
    assert stats["by_sequence_length"]["8"]["retained_sequences"] == 0
    assert stats["by_sequence_length"]["5"]["retained_sequences"] == 1
    empty, stats = sample_fit_batch(batch, accounts, limit=4)
    assert empty.lengths == ()
    assert stats["totals"]["retained_rounds"] == 0


def test_below_cap_preserves_batch_identity_without_rebuilding_coverage():
    accounts, batch = _panel()
    same, summary = sample_fit_batch(batch, accounts, limit=20)
    assert same is batch
    assert not summary["subsampling_used"]
    assert summary["totals"]["retained_round_fraction"] == 1


def test_rejects_duplicate_selections_and_misaligned_accounts():
    accounts, batch = _panel()
    with pytest.raises(ValueError, match="identical unique observation keys"):
        sample_fit_batch(batch, accounts[:-1])
    duplicated = replace(batch, sequences=(batch.sequences[0], *batch.sequences))
    with pytest.raises(ValueError, match="Duplicate modeled sequence identity"):
        sample_fit_batch(duplicated, accounts)
    with pytest.raises(ValueError, match="positive integer"):
        sample_fit_batch(batch, accounts, limit=True)
