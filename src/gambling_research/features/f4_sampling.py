"""Deterministically retain whole modeled sequences from F4 fitting accounts."""

from collections import Counter, defaultdict, deque
from collections.abc import Sequence
from copy import deepcopy
from hashlib import sha256
import json

from .f4_data import ANNOTATION_FIELDS, EMISSION_LIMIT, FUNDING, AccountSequences, Batch, ModeledSequence


_NAMESPACE = "f4-fit-whole-sequence-v1"
_GROUPS = ("by_observation", "by_currency", "by_funding", "by_sequence_length")

SequenceKey = tuple[str, str, int, int]
GroupKey = tuple[str, str]


def _encode(value) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def _rank(kind: str, identity) -> bytes:
    return sha256(_encode((_NAMESPACE, kind, identity))).digest()


def _key(sequence: ModeledSequence) -> SequenceKey:
    size = len(sequence.X)
    if not size or len(sequence.source_positions) != size:
        raise ValueError("Every modeled sequence must have a source position for each emission")
    return sequence.key, sequence.funding, int(sequence.source_positions[0]), int(sequence.source_positions[-1])


def _select(batch: Batch, identities: tuple[SequenceKey, ...], limit: int) -> set[int]:
    sizes = batch.lengths
    if sum(sizes) <= limit:
        return set(range(len(sizes)))

    indices_by_account: dict[str, list[int]] = defaultdict(list)
    for index, identity in enumerate(identities):
        indices_by_account[identity[0]].append(index)
    accounts = sorted(indices_by_account, key=lambda key: (_rank("account", key), key))
    queues = {
        key: deque(sorted(
            indices_by_account[key],
            key=lambda index: (_rank("sequence", identities[index]), identities[index]),
        ))
        for key in accounts
    }
    selected: set[int] = set()
    remaining = limit
    while remaining and queues:
        next_queues = {}
        for key, queue in queues.items():
            # Capacity only decreases, so a currently infeasible sequence
            # cannot become feasible in a later pass.
            while queue and sizes[queue[0]] > remaining:
                queue.popleft()
            if queue:
                index = queue.popleft()
                selected.add(index)
                remaining -= sizes[index]
            if queue:
                next_queues[key] = queue
        queues = next_queues
    return selected


def _coverage_after_sampling(batch: Batch, retained: tuple[ModeledSequence, ...]) -> dict[str, dict]:
    coverage = deepcopy(batch.coverage)
    fitted: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for sequence in retained:
        counts = fitted[(sequence.key, sequence.funding)]
        counts["modeled_rounds"] += len(sequence.X)
        counts["sequences"] += 1
        for field, value in zip(ANNOTATION_FIELDS, sequence.annotations.sum(axis=0), strict=True):
            counts[field] += int(value)
    for key, record in coverage.items():
        for funding, before in record["by_funding"].items():
            after = fitted[(key, funding)]
            before["subsampled_out_rounds"] = before["modeled_rounds"] - after["modeled_rounds"]
            before["subsampled_out_sequences"] = before["sequences"] - after["sequences"]
            for field in ("modeled_rounds", "sequences", *ANNOTATION_FIELDS):
                before[field] = after[field]
        for field in (
            "modeled_rounds", "sequences", "subsampled_out_rounds", "subsampled_out_sequences",
            *ANNOTATION_FIELDS,
        ):
            record[field] = sum(counts[field] for counts in record["by_funding"].values())
    return coverage


def _counts(
    group: GroupKey, available_rounds: Counter[GroupKey], retained_rounds: Counter[GroupKey],
    available_sequences: Counter[GroupKey], retained_sequences: Counter[GroupKey],
) -> dict:
    rounds, sequences = available_rounds[group], available_sequences[group]
    return {
        "available_rounds": rounds,
        "retained_rounds": retained_rounds[group],
        "retained_round_fraction": retained_rounds[group] / rounds if rounds else None,
        "available_sequences": sequences,
        "retained_sequences": retained_sequences[group],
        "retained_sequence_fraction": retained_sequences[group] / sequences if sequences else None,
    }


def _sampling_summary(
    batch: Batch, currencies: dict[str, str], identities: tuple[SequenceKey, ...],
    selected: set[int], limit: int,
) -> dict:
    available_rounds: Counter[GroupKey] = Counter()
    retained_rounds: Counter[GroupKey] = Counter()
    available_sequences: Counter[GroupKey] = Counter()
    retained_sequences: Counter[GroupKey] = Counter()
    total = ("totals", "")
    for index, (sequence, size) in enumerate(zip(batch.sequences, batch.lengths, strict=True)):
        groups = (
            total, ("by_observation", sequence.key), ("by_currency", currencies[sequence.key]),
            ("by_funding", sequence.funding), ("by_sequence_length", str(size)),
        )
        for group in groups:
            available_rounds[group] += size
            available_sequences[group] += 1
            if index in selected:
                retained_rounds[group] += size
                retained_sequences[group] += 1
    labels = {
        "by_observation": sorted(currencies),
        "by_currency": sorted(set(currencies.values())),
        "by_funding": FUNDING,
        "by_sequence_length": [str(size) for size in sorted(set(batch.lengths))],
    }
    summary = {
        "sampling_policy": _NAMESPACE,
        "emission_limit": limit,
        "subsampling_used": available_rounds[total] > limit,
        "selection_sha256": sha256(_encode((_NAMESPACE, sorted(identities[i] for i in selected)))).hexdigest(),
        "available_accounts": sum(
            bool(available_sequences[("by_observation", key)]) for key in currencies
        ),
        "retained_accounts": sum(bool(retained_sequences[("by_observation", key)]) for key in currencies),
        "totals": _counts(total, available_rounds, retained_rounds, available_sequences, retained_sequences),
    }
    for category in _GROUPS:
        summary[category] = {
            key: _counts(
                (category, key), available_rounds, retained_rounds, available_sequences, retained_sequences,
            )
            for key in labels[category]
        }
    return summary


def sample_fit_batch(
    batch: Batch, accounts: Sequence[AccountSequences], limit: int = EMISSION_LIMIT,
) -> tuple[Batch, dict]:
    """Apply the approved whole-sequence cap to fitting inputs and summarize retention."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("The F4 emission limit must be a positive integer")
    currencies = {account.key: account.currency for account in accounts}
    if len(currencies) != len(accounts) or set(currencies) != set(batch.coverage):
        raise ValueError("The F4 batch and fitting accounts must have identical unique observation keys")
    identities = tuple(_key(sequence) for sequence in batch.sequences)
    if len(set(identities)) != len(identities):
        raise ValueError("Duplicate modeled sequence identity")
    if any(key not in currencies or funding not in FUNDING for key, funding, _, _ in identities):
        raise ValueError("A modeled sequence falls outside the declared fitting accounts or funding categories")

    selected = _select(batch, identities, limit)
    summary = _sampling_summary(batch, currencies, identities, selected, limit)
    if len(selected) == len(identities):
        return batch, summary
    retained = tuple(sequence for index, sequence in enumerate(batch.sequences) if index in selected)
    return Batch(retained, _coverage_after_sampling(batch, retained), batch.signals), summary
