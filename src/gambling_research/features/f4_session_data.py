"""Prepare round-indexed F4 emissions on the authenticated common session topology."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import (
    Context, Decimal, DecimalException, DefaultContext, Inexact, MAX_EMAX, MIN_EMIN, Underflow,
)
from itertools import pairwise

import numpy as np

from ..eda.coverage import PlayerView
from .f2_session_signals import SECOND_NS, iter_blocks
from .f4_data import (
    ANNOTATION_FIELDS, FUNDING, MIN_CURRENCY_ACCOUNTS, MIN_MODELED_ROUNDS, Batch, ModeledSequence,
    _as_float_or_missing, _between_round_annotations, _empty_counts, _stake_median, fit_currency_scales,
)
from .fixed_fx import FixedFXSnapshot


# This accommodates the v4 amounts and fixed FX coefficients by a wide margin,
# while bounding the memory cost of malformed, highly disparate Decimal exponents.
MAX_EXACT_MONEY_DIGITS = 2048
_ZERO = Decimal(0)
_TWO = Decimal(2)
_EXTRA_COUNTS = (
    "compatible_pairs", "game_switches", "game_boundaries", "policy_fragments", "valid_fragments",
    "missing_emission_boundaries", "unusable_fx_rounds",
)


@dataclass(frozen=True, slots=True)
class SessionBlock:
    session_id: str
    block_id: str
    funding: str
    round_positions: np.ndarray
    source_positions: np.ndarray
    time_ns: np.ndarray
    elapsed_seconds: np.ndarray
    game_boundaries: tuple[int, ...]
    annotations: np.ndarray
    native_stakes: tuple[Decimal | None, ...]
    native_net: tuple[Decimal | None, ...]
    eur_stakes: tuple[Decimal | None, ...]
    eur_net: tuple[Decimal | None, ...]
    fx_status: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SessionAccount:
    key: str
    currency: str
    stratum: tuple[str, int]
    source_event_count: int
    round_count: int
    positive_stake_median: Decimal | None
    eur_positive_stake_median: Decimal | None
    fx_currency_status: str
    sessions: tuple[str, ...]
    blocks: tuple[SessionBlock, ...]


@dataclass(frozen=True, slots=True)
class SessionSequence(ModeledSequence):
    session_id: str
    block_id: str


def _exact_context() -> Context:
    context = DefaultContext.copy()
    context.prec = 34
    context.Emax = MAX_EMAX
    context.Emin = MIN_EMIN
    context.traps[Inexact] = True
    return context


def _money_precision(a: Decimal, b: Decimal) -> int:
    a_exp, b_exp = a.as_tuple().exponent, b.as_tuple().exponent
    return max(34, max(a.adjusted(), b.adjusted()) - min(a_exp, b_exp) + 2)


def _exact_net(stake: Decimal, payout: Decimal, context: Context) -> Decimal | None:
    if stake == payout:
        return _ZERO
    if not stake:
        return payout
    if not payout:
        return stake.copy_negate()
    precision = _money_precision(stake, payout)
    if precision > MAX_EXACT_MONEY_DIGITS:
        return None
    context.prec = precision
    try:
        return context.subtract(payout, stake)
    except DecimalException:
        return None


def _money_is_valid(value) -> bool:
    return isinstance(value, Decimal) and value.is_finite() and value >= 0


def _exact_median(values: Sequence[Decimal]) -> Decimal | None:
    if not values:
        return None
    ranked = sorted(values)
    size = len(ranked)
    if size % 2:
        return ranked[size // 2]
    a, b = ranked[size // 2 - 1:size // 2 + 1]
    if a == b:
        return a
    context = _exact_context()
    # Add one digit for an exact half when the sum has an odd coefficient.
    context.prec = _money_precision(a, b) + 1
    if context.prec > MAX_EXACT_MONEY_DIGITS:
        return None
    try:
        return context.divide(context.add(a, b), _TWO)
    except DecimalException:
        return None


def prepare_account(
    view: PlayerView,
    key: str,
    stratum: tuple[str, int],
    sessions: Sequence[Mapping],
    gaming_blocks: Sequence[Mapping],
    fx: FixedFXSnapshot,
) -> SessionAccount:
    """Resolve common references, keep exact money and annotate between-round context."""
    if any(row["player_id"] != key for row in sessions):
        raise ValueError("F4 account key differs from common session ownership")
    currency = view.currency
    fx_status = fx.convert(_ZERO, currency).status
    round_event_positions = tuple(view.events.index.get_indexer(view.rounds.index).tolist())
    annotations = _between_round_annotations(view, round_event_positions)
    records = view.events.get("_source_record")
    source_records = np.array(
        [position + 2 if records is None else records.iloc[position] for position in round_event_positions],
        dtype=np.int64,
    )
    source_count = len(view.events)
    if any(a >= b for a, b in pairwise(source_records)):
        raise ValueError("F4 source records must be strictly increasing within each history")

    native_positive, eur_positive = [], []
    converted = {}
    net_by_amount = {}
    exact = _exact_context()

    def convert(value):
        if value not in converted:
            converted[value] = fx.convert(value, currency)
        return converted[value]

    blocks = []
    cursor = 0
    for block, rounds in iter_blocks(view, sessions, gaming_blocks):
        times = np.asarray([round_.timestamp_ns for round_ in rounds], dtype=np.int64)
        pace = np.fromiter(
            (0.0 if index == 0 else (round_.timestamp_ns - rounds[index - 1].timestamp_ns) / SECOND_NS
             for index, round_ in enumerate(rounds)), dtype=np.float64, count=len(rounds),
        )
        starts = tuple(index for index, (previous, current) in enumerate(pairwise(rounds), 1)
                       if previous.game_id != current.game_id)
        stakes, net, eur_stakes, eur_net, statuses = [], [], [], [], []
        for round_ in rounds:
            stake = round_.stake if _money_is_valid(round_.stake) else None
            payout = round_.payout if _money_is_valid(round_.payout) else None
            result = None
            if stake is not None and payout is not None:
                pair = (stake, payout)
                if pair not in net_by_amount:
                    net_by_amount[pair] = _exact_net(stake, payout, exact)
                result = net_by_amount[pair]
            eur_stake, eur_result = convert(stake), convert(result)
            status = eur_stake.status if eur_stake.status != "converted" else eur_result.status
            if result is None and stake is not None and payout is not None and fx_status == "converted":
                status = "unrepresentable_amount"
            stakes.append(stake)
            net.append(result)
            eur_stakes.append(eur_stake.eur_amount)
            eur_net.append(eur_result.eur_amount)
            statuses.append(status)
            if stake is not None and stake > 0:
                native_positive.append(stake)
            if eur_stake.eur_amount is not None and eur_stake.eur_amount > 0:
                eur_positive.append(eur_stake.eur_amount)
        end = cursor + len(rounds)
        # Block beginnings have no compatible predecessor, hence no annotations.
        annotations[cursor] = 0
        blocks.append(SessionBlock(
            block["session_id"], block["block_id"], block["funding_source"],
            np.arange(cursor, end, dtype=np.int64), source_records[cursor:end], times, pace, starts,
            annotations[cursor:end], tuple(stakes), tuple(net), tuple(eur_stakes), tuple(eur_net), tuple(statuses),
        ))
        cursor = end
    return SessionAccount(
        key, currency, stratum, source_count, len(view.rounds), _stake_median(native_positive),
        _exact_median(eur_positive), fx_status, tuple(row["session_id"] for row in sessions), tuple(blocks),
    )


def _check_monetary(monetary: str) -> None:
    if monetary not in ("native", "eur"):
        raise ValueError("Unknown F4 session monetary representation")


def reference_support(accounts: Sequence[SessionAccount], monetary: str) -> dict[str, int]:
    """Count fitting accounts contributing positive stakes to each reference."""
    _check_monetary(monetary)
    if len({account.key for account in accounts}) != len(accounts):
        raise ValueError("F4 reference fitting accounts must be unique")
    if monetary == "eur":
        return {"EUR": sum(a.eur_positive_stake_median is not None for a in accounts)}
    counts = {account.currency: 0 for account in accounts}
    for account in accounts:
        if account.currency and account.currency.upper() != "UNKNOWN" and account.positive_stake_median is not None:
            counts[account.currency] += 1
    return dict(sorted(counts.items()))


def fit_references(accounts: Sequence[SessionAccount], monetary: str) -> dict[str, Decimal]:
    """Estimate references exclusively from the fitting accounts supplied by the caller."""
    support = reference_support(accounts, monetary)
    if monetary == "native":
        return fit_currency_scales(accounts)
    if support["EUR"] < MIN_CURRENCY_ACCOUNTS:
        return {}
    median = _exact_median([a.eur_positive_stake_median for a in accounts if a.eur_positive_stake_median is not None])
    return {"EUR": median} if median is not None else {}


def _group_counts() -> dict:
    return _empty_counts() | dict.fromkeys(_EXTRA_COUNTS, 0)


def _totals(by_funding) -> dict:
    return {field: sum(row[field] for row in by_funding.values()) for field in _group_counts()}


def _sequence_values(stakes, net, scale, elapsed_seconds, cache, context):
    values = np.full((len(stakes), 3), np.nan, dtype=np.float64)
    for index, (stake, result) in enumerate(zip(stakes, net, strict=True)):
        if stake is None or result is None:
            continue
        pair = (stake, result)
        if pair not in cache:
            try:
                cache[pair] = (_as_float_or_missing(context.divide(stake, scale)),
                               _as_float_or_missing(context.divide(result, scale)))
            except DecimalException:
                cache[pair] = (np.nan, np.nan)
        values[index, :2] = cache[pair]
    values[:, 0] = np.log1p(values[:, 0])
    values[:, 1] = np.arcsinh(values[:, 1])
    elapsed_valid = np.isfinite(elapsed_seconds) & (elapsed_seconds >= 0)
    np.log1p(elapsed_seconds, out=values[:, 2], where=elapsed_valid)
    return values


def _partition_block(account, block, scale, policy, monetary, counts, cache, context):
    size = len(block.round_positions)
    boundaries = block.game_boundaries if policy == "B" else ()
    counts["eligible_rounds"] += size
    counts["source_blocks"] += 1
    counts["compatible_pairs"] += size - 1
    counts["game_switches"] += len(block.game_boundaries)
    counts["game_boundaries"] += len(boundaries)
    counts["policy_fragments"] += 1 + len(boundaries)
    if monetary == "eur" and account.fx_currency_status != "converted":
        counts["unusable_fx_rounds"] += size
        return
    if scale is None:
        counts["unsupported_currency_rounds"] += size
        return

    stakes, net = ((block.native_stakes, block.native_net) if monetary == "native"
                   else (block.eur_stakes, block.eur_net))
    values = _sequence_values(stakes, net, scale, block.elapsed_seconds, cache, context)
    for start, stop in pairwise((0, *boundaries, size)):
        # An undefined predecessor at a policy boundary is handled by dropping
        # the warm-up observation below. Its elapsed value is never modeled.
        values[start, 2] = 0.0
        valid = np.isfinite(values[start:stop]).all(axis=1)
        invalid = len(valid) - int(np.count_nonzero(valid))
        if monetary == "eur":
            unusable_fx = sum(status != "converted" and stake is not None and result is not None
                              for status, stake, result in zip(
                                  block.fx_status[start:stop], block.native_stakes[start:stop],
                                  block.native_net[start:stop], strict=True,
                              ))
            counts["unusable_fx_rounds"] += unusable_fx
            invalid -= unusable_fx
        counts["unscorable_rounds"] += invalid
        edges = np.flatnonzero(np.diff(valid, prepend=False, append=False))
        valid_fragments = len(edges) // 2
        counts["valid_fragments"] += valid_fragments
        counts["missing_emission_boundaries"] += max(valid_fragments - 1, 0)
        for first, end in zip(edges[::2] + start, edges[1::2] + start, strict=True):
            counts["warmup_rounds"] += 1
            n = int(end - first - 1)
            if n < MIN_MODELED_ROUNDS:
                counts["short_fragments"] += 1
                counts["short_fragment_rounds"] += n
                continue
            span = slice(first + 1, end)
            annotations = block.annotations[span]
            counts["modeled_rounds"] += n
            counts["sequences"] += 1
            for field, number in zip(ANNOTATION_FIELDS, annotations.sum(axis=0), strict=True):
                counts[field] += int(number)
            yield SessionSequence(
                account.key, block.funding, values[span], block.round_positions[span], block.source_positions[span],
                block.time_ns[span], annotations, block.session_id, block.block_id,
            )


def _session_coverage(currency):
    return {
        "currency": currency, "by_funding": {funding: _group_counts() for funding in FUNDING},
        "fx_status_counts": Counter(), "last_eligible_round_position": None,
        "last_eligible_source_position": None, "last_eligible_time_ns": None,
    }


def build_batch(
    accounts: Sequence[SessionAccount],
    references: Mapping[str, Decimal],
    *,
    policy: str,
    monetary: str,
) -> tuple[Batch, dict[str, dict]]:
    """Apply frozen references and produce legacy model batches and keyed session coverage."""
    _check_monetary(monetary)
    if policy not in ("A", "B"):
        raise ValueError("Unknown F4 session segmentation policy")
    if monetary == "eur" and set(references) - {"EUR"}:
        raise ValueError("The common nominal EUR transformation has a single reference")
    if any(not _money_is_valid(scale) or not scale for scale in references.values()):
        raise ValueError("F4 references must be finite and positive")
    coverage = {}
    sessions = {}
    sequences = []
    context = _exact_context()
    context.traps[Inexact] = False  # The verified nonlinear transform first rounds the Decimal ratio.
    context.traps[Underflow] = True
    for account in accounts:
        if account.key in coverage or len(set(account.sessions)) != len(account.sessions) or set(account.sessions) & sessions.keys():
            raise ValueError("F4 batches require unique accounts and session identities")
        rows = {session: _session_coverage(account.currency) for session in account.sessions}
        scale = references.get(account.currency if monetary == "native" else "EUR")
        cache = {}
        for block in account.blocks:
            row = rows[block.session_id]
            counts = row["by_funding"][block.funding]
            sequences.extend(_partition_block(account, block, scale, policy, monetary, counts, cache, context))
            if monetary == "eur":
                row["fx_status_counts"].update(block.fx_status)
            row.update(last_eligible_round_position=int(block.round_positions[-1]),
                       last_eligible_source_position=int(block.source_positions[-1]),
                       last_eligible_time_ns=int(block.time_ns[-1]))
        by_funding = {funding: Counter(_group_counts()) for funding in FUNDING}
        fx_status = Counter()
        for row in rows.values():
            row.update(_totals(row["by_funding"]))
            for funding, counts in row["by_funding"].items():
                by_funding[funding].update(counts)
            fx_status.update(row["fx_status_counts"])
            row["fx_status_counts"] = dict(row["fx_status_counts"])
        coverage[account.key] = {
            "currency": account.currency, "by_funding": {funding: dict(counts) for funding, counts in by_funding.items()},
            "fx_currency_status": account.fx_currency_status, "fx_status_counts": dict(fx_status),
            **_totals(by_funding),
        }
        sessions.update(rows)
    return Batch(tuple(sequences), coverage), sessions
