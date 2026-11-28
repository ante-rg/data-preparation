"""Prepare frozen-panel round emissions and coverage for descriptive F4."""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import MAX_EMAX, MIN_EMIN, Decimal, DecimalException, Underflow, localcontext
from functools import cached_property
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import numpy as np

from ..config import ValidationConfig
from ..eda.config import EDAConfig
from ..eda.coverage import PlayerView
from ..eda.report import safe_target
from ..eda.sessions import _elapsed_nanoseconds
from ..identity import EventIdentityRegistry
from ..loader import load_file
from .extraction import full_history_observation_id, prepare_history
from .f3_v2_pilot import Account, _frozen_files, _frozen_panel, _metadata_hashes_match
from .publication import file_sha256
from .sequences import prepare_sequences


GAP_MINUTES = 30
N_FOLDS = 3
MIN_CURRENCY_ACCOUNTS = 5
MIN_MODELED_ROUNDS = 5
EMISSION_LIMIT = 200_000
FUNDING = ("REAL", "BONUS", "MIXED")
SIGNALS = ("log_stake", "asinh_net", "log_elapsed_seconds")
SENSITIVITY_SIGNAL = "adjacent_log_stake_difference"
ANNOTATION_FIELDS = (
    "deposit_events", "withdrawal_events", "bonus_credit_events", "bonus_debit_events",
    "free_spin_payout_events", "deposit_withdrawal_zero_events", "bonus_zero_events",
    "free_spin_zero_events", "deposit_withdrawal_missing_events", "bonus_missing_events",
    "free_spin_missing_events",
)
_FINANCE_FIELDS = {
    "DepositWithdraw": (0, 1, 5, 8),
    "UpdateBonusBalance": (2, 3, 6, 9),
    "FreeRound": (4, 10, 7, 10),
}
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_NS_PER_SECOND = 1_000_000_000
_FOLD_NAMESPACE = "f4-discovery-fold-v1"
_COUNTS = (
    "eligible_rounds", "source_blocks", "unsupported_currency_rounds", "unscorable_rounds",
    "warmup_rounds", "short_fragment_rounds", "short_fragments", "modeled_rounds", "sequences",
)


@dataclass(frozen=True, slots=True)
class Panel:
    discovery: tuple[Account, ...]
    application: tuple[Account, ...]
    manifest: dict
    manifest_sha256: str


@dataclass(frozen=True, slots=True)
class RawBlock:
    funding: str
    stakes: tuple[Decimal, ...]
    payouts: tuple[Decimal, ...]
    round_positions: np.ndarray
    source_positions: np.ndarray
    time_ns: np.ndarray
    annotations: np.ndarray


@dataclass(frozen=True, slots=True)
class AccountSequences:
    key: str
    currency: str
    stratum: tuple[str, int]
    round_count: int
    positive_stake_median: Decimal | None
    blocks: tuple[RawBlock, ...]


@dataclass(frozen=True, slots=True)
class ModeledSequence:
    key: str
    funding: str
    X: np.ndarray
    round_positions: np.ndarray
    source_positions: np.ndarray
    time_ns: np.ndarray
    annotations: np.ndarray


@dataclass(frozen=True)
class Batch:
    sequences: tuple[ModeledSequence, ...]
    coverage: dict[str, dict]
    signals: tuple[str, ...] = SIGNALS

    @cached_property
    def X(self) -> np.ndarray:
        if not self.sequences:
            return np.empty((0, len(self.signals)), dtype=np.float64)
        return np.concatenate([sequence.X for sequence in self.sequences])

    @cached_property
    def lengths(self) -> tuple[int, ...]:
        return tuple(len(sequence.X) for sequence in self.sequences)


@dataclass(frozen=True, slots=True)
class Scaler:
    center: np.ndarray
    scale: np.ndarray
    zero_iqr: np.ndarray


def read_panel(raw_root: Path, baseline: Path, validation: ValidationConfig, eda: EDAConfig) -> Panel:
    """Verify the original frozen F3 panel files and load metadata only."""
    manifest_path = baseline / "provenance.json"
    manifest_sha256 = file_sha256(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    _frozen_files(baseline, manifest)
    accounts = _frozen_panel(raw_root, baseline, manifest, validation, eda)
    if file_sha256(manifest_path) != manifest_sha256:
        raise ValueError("Frozen panel provenance changed during admission")
    if Counter(account.split for account in accounts) != {"discovery": 192, "application": 48}:
        raise ValueError("F4 requires the frozen 192/48 account-disjoint panel")
    return Panel(
        tuple(account for account in accounts if account.split == "discovery"),
        tuple(account for account in accounts if account.split == "application"),
        manifest,
        manifest_sha256,
    )


def _between_round_annotations(view: PlayerView, positions: tuple[int, ...]) -> np.ndarray:
    annotations = np.zeros((len(positions), len(ANNOTATION_FIELDS)), dtype=np.int32)
    for position, (event, amount, payout) in enumerate(
        zip(view.events.event_type, view.events.amount, view.events.win_amount, strict=True)
    ):
        if event not in _FINANCE_FIELDS:
            continue
        following = bisect_right(positions, position)
        if following == 0 or following == len(positions):
            continue
        pos, neg, zero, missing = _FINANCE_FIELDS[event]
        money = payout if event == "FreeRound" else amount
        column = missing if money is None else pos if money > 0 else neg if money < 0 else zero
        annotations[following, column] += 1
    return annotations


def _stake_median(values: Sequence[Decimal]) -> Decimal | None:
    if not values:
        return None
    # Positive stake values at the v4 precision are retained as Decimals, even
    # when an even account count yields a half-cent median.
    with localcontext() as context:
        context.prec = max(34, context.prec)
        context.Emax = MAX_EMAX
        context.Emin = MIN_EMIN
        return median(values)


def prepare_account(view: PlayerView, key: str, stratum: tuple[str, int]) -> AccountSequences:
    topology = prepare_sequences(view, GAP_MINUTES)
    stakes = tuple(view.rounds.bet_amount)
    payouts = tuple(view.rounds.win_amount)
    times = np.fromiter(
        (_elapsed_nanoseconds(_EPOCH, time) for time in view.rounds.timestamp), dtype=np.int64, count=len(stakes)
    )
    source_records = view.events.get("_source_record")
    positions = np.array([
        position + 2 if source_records is None else source_records.iloc[position]
        for position in topology.round_event_positions
    ], dtype=np.int64)
    annotations = _between_round_annotations(view, topology.round_event_positions)
    blocks = []
    for block in topology.blocks:
        span = block.round_slice
        annotations[span.start] = 0
        blocks.append(RawBlock(
            block.funding_source, stakes[span], payouts[span], np.arange(span.start, span.stop, dtype=np.int64),
            positions[span], times[span], annotations[span],
        ))
    positive = tuple(stake for stake in stakes if stake > 0)
    return AccountSequences(key, view.currency, stratum, len(stakes), _stake_median(positive), tuple(blocks))


def load_sequences(
    refs: Sequence[Account], validation: ValidationConfig, eda: EDAConfig, identity: EventIdentityRegistry,
) -> tuple[AccountSequences, ...]:
    """Admit only the requested histories and reconstruct each frozen observation."""
    accounts = []
    for ref in refs:
        source = load_file(ref.path)
        source.relative_path = ref.raw_key
        if source.sha256 != ref.input_hash:
            raise ValueError("A frozen F4 source history changed")
        index = ref.index
        view = prepare_history(source, index["player_id"], index["currency"], validation, eda)
        identity.add_account(index["player_id"], ref.raw_key)
        identity.add_events(ref.raw_key, zip(view.events.event_id, view.events["_source_record"], strict=True))
        first, last = view.events.timestamp.iloc[0], view.events.timestamp.iloc[-1]
        if (
            full_history_observation_id(index["source_package"], index["player_id"], first, last, GAP_MINUTES) != ref.key
            or len(view.events) != int(index["observed_event_count"])
            or len(view.rounds) != int(index["observed_round_count"])
        ):
            raise ValueError("F4 reconstructed observations differ from the frozen observation index")
        accounts.append(prepare_account(view, ref.key, ref.stratum))
    return tuple(accounts)


def make_folds(accounts: Sequence[AccountSequences] | Sequence[Account]) -> tuple[tuple[str, ...], ...]:
    """Assign accounts to three equally sized folds, balancing each frozen stratum."""
    strata: dict[tuple[str, int], list[str]] = defaultdict(list)
    keys = set()
    for account in accounts:
        if account.key in keys:
            raise ValueError("A discovery account is duplicated")
        strata[account.stratum].append(account.key)
        keys.add(account.key)
    folds: list[list[str]] = [[] for _ in range(N_FOLDS)]
    offset = 0
    for _, stratum in sorted(strata.items()):
        ranked = sorted(stratum, key=lambda key: (sha256(f"{_FOLD_NAMESPACE}:{key}".encode()).digest(), key))
        for position, key in enumerate(ranked):
            folds[(offset + position) % N_FOLDS].append(key)
        offset += len(ranked)
    return tuple(tuple(fold) for fold in folds)


def fit_currency_scales(accounts: Sequence[AccountSequences]) -> dict[str, Decimal]:
    medians: dict[str, list[Decimal]] = defaultdict(list)
    for account in accounts:
        if account.currency and account.currency.upper() != "UNKNOWN" and account.positive_stake_median is not None:
            medians[account.currency].append(account.positive_stake_median)
    return {
        currency: value for currency, stakes in sorted(medians.items())
        if len(stakes) >= MIN_CURRENCY_ACCOUNTS and (value := _stake_median(stakes)) is not None
    }


def _as_float_or_missing(value: Decimal) -> float:
    number = float(value)
    if not isfinite(number) or (number == 0 and value != 0):
        return np.nan
    return number


def _unscaled_emissions(block: RawBlock, scale: Decimal) -> np.ndarray:
    raw = np.full((len(block.stakes), len(SIGNALS)), np.nan, dtype=np.float64)
    with localcontext() as context:
        context.prec = max(34, context.prec)
        context.Emax = MAX_EMAX
        context.Emin = MIN_EMIN
        context.traps[Underflow] = True
        for idx, (stake, payout) in enumerate(zip(block.stakes, block.payouts, strict=True)):
            try:
                raw[idx, 0] = _as_float_or_missing(stake / scale)
                raw[idx, 1] = _as_float_or_missing((payout - stake) / scale)
            except DecimalException:
                continue
    raw[:, 0] = np.log1p(raw[:, 0])
    raw[:, 1] = np.arcsinh(raw[:, 1])
    raw[0, 2] = 0.0
    raw[1:, 2] = np.log1p(np.diff(block.time_ns) / _NS_PER_SECOND)
    return raw


def _empty_counts() -> dict[str, int]:
    return dict.fromkeys(_COUNTS, 0) | dict.fromkeys(ANNOTATION_FIELDS, 0)


def build_batch(
    accounts: Sequence[AccountSequences], currency_scales: Mapping[str, Decimal], *, sensitivity: bool = False,
) -> Batch:
    """Apply frozen currency scales, make modeled fragments, and report exclusions."""
    signals = (*SIGNALS, SENSITIVITY_SIGNAL) if sensitivity else SIGNALS
    sequences: list[ModeledSequence] = []
    coverage: dict[str, dict] = {}
    for account in accounts:
        if account.key in coverage:
            raise ValueError("A batch cannot include an account more than once")
        by_funding = {funding: _empty_counts() for funding in FUNDING}
        scale = currency_scales.get(account.currency)
        if scale is not None and (not scale.is_finite() or scale <= 0):
            raise ValueError("F4 currency scales must be finite and positive")
        for block in account.blocks:
            counts = by_funding[block.funding]
            counts["eligible_rounds"] += len(block.stakes)
            counts["source_blocks"] += 1
            if scale is None:
                counts["unsupported_currency_rounds"] += len(block.stakes)
                continue
            raw = _unscaled_emissions(block, scale)
            valid = np.isfinite(raw).all(axis=1)
            counts["unscorable_rounds"] += int(np.count_nonzero(~valid))
            changes = np.flatnonzero(np.diff(valid, prepend=False, append=False))
            for start, stop in zip(changes[::2], changes[1::2], strict=True):
                counts["warmup_rounds"] += 1
                n = stop - start - 1
                if n < MIN_MODELED_ROUNDS:
                    counts["short_fragments"] += 1
                    counts["short_fragment_rounds"] += int(n)
                    continue
                span = slice(start + 1, stop)
                features = raw[span]
                if sensitivity:
                    features = np.column_stack((features, np.diff(raw[start:stop, 0])))
                extra = block.annotations[span]
                sequences.append(ModeledSequence(
                    account.key, block.funding, features, block.round_positions[span], block.source_positions[span],
                    block.time_ns[span], extra,
                ))
                counts["modeled_rounds"] += int(n)
                counts["sequences"] += 1
                for field, number in zip(ANNOTATION_FIELDS, extra.sum(axis=0), strict=True):
                    counts[field] += int(number)
        total = {field: sum(funding[field] for funding in by_funding.values()) for field in _empty_counts()}
        coverage[account.key] = {"currency": account.currency, **total, "by_funding": by_funding}
    return Batch(tuple(sequences), coverage, signals)


def fit_scaler(batch: Batch) -> Scaler:
    """Fit pooled robust transforms using only the supplied fit emissions."""
    if not len(batch.X):
        raise ValueError("No fit emissions are eligible for robust scaling")
    q1, center, q3 = np.quantile(batch.X, (0.25, 0.50, 0.75), axis=0)
    scale = q3 - q1
    zero_iqr = scale == 0
    return Scaler(center, np.where(zero_iqr, 1.0, scale), zero_iqr)


def apply_scaler(batch: Batch, scaler: Scaler) -> Batch:
    if (
        scaler.center.shape != (len(batch.signals),) or scaler.scale.shape != scaler.center.shape
        or not np.isfinite(scaler.center).all() or not np.isfinite(scaler.scale).all() or (scaler.scale <= 0).any()
    ):
        raise ValueError("F4 scaler does not match the emission definition")
    scaled = tuple(replace(sequence, X=(sequence.X - scaler.center) / scaler.scale) for sequence in batch.sequences)
    if any(not np.isfinite(sequence.X).all() for sequence in scaled):
        raise ValueError("F4 robust scaling produced a nonfinite emission")
    return Batch(scaled, batch.coverage, batch.signals)


def coverage_summary(batch: Batch) -> dict:
    """Return only aggregates, with exclusion reason and currency/funding counts."""
    total: Counter = Counter()
    currencies: dict[str, Counter] = defaultdict(Counter)
    funding = {value: Counter() for value in FUNDING}
    for row in batch.coverage.values():
        values = {field: row[field] for field in _empty_counts()}
        total.update(values)
        currencies[row["currency"]].update(values)
        currencies[row["currency"]]["accounts"] += 1
        currencies[row["currency"]]["accounts_with_modeled_rounds"] += bool(row["modeled_rounds"])
        for name, counts in row["by_funding"].items():
            funding[name].update(counts)
    return {
        "accounts": len(batch.coverage),
        "accounts_with_modeled_rounds": sum(bool(row["modeled_rounds"]) for row in batch.coverage.values()),
        "totals": dict(total),
        "by_currency": {key: dict(value) for key, value in sorted(currencies.items())},
        "by_funding": {key: dict(value) for key, value in funding.items()},
    }


def count_fit_emissions(accounts: Sequence[AccountSequences]) -> dict:
    """Count exact prospective fit inputs without fitting a scaler or estimator."""
    folds = make_folds(accounts)
    counts = []
    for fold_number, validation in enumerate(folds, start=1):
        validation_keys = set(validation)
        fit_accounts = tuple(account for account in accounts if account.key not in validation_keys)
        scales = fit_currency_scales(fit_accounts)
        summary = coverage_summary(build_batch(fit_accounts, scales))
        counts.append({
            "fold": fold_number,
            "validation_accounts": len(validation_keys),
            "supported_currencies": list(scales),
            "exceeds_fit_limit": summary["totals"]["modeled_rounds"] > EMISSION_LIMIT,
            **summary,
        })
    scales = fit_currency_scales(accounts)
    summary = coverage_summary(build_batch(accounts, scales))
    memberships = json.dumps(folds, separators=(",", ":")).encode()
    return {
        "modeled_emissions_per_fit_limit": EMISSION_LIMIT,
        "fold_membership_sha256": sha256(memberships).hexdigest(),
        "folds": counts,
        "final_discovery": {
            "supported_currencies": list(scales),
            "exceeds_fit_limit": summary["totals"]["modeled_rounds"] > EMISSION_LIMIT,
            **summary,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Count exact F4 fit emissions on the frozen discovery accounts")
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--baseline", type=Path, default=Path("data/processed/f3_pilot"))
    parser.add_argument("--validation-config", type=Path, default=Path("config/validation_v4.toml"))
    parser.add_argument("--eda-config", type=Path, default=Path("config/eda_v4.toml"))
    parser.add_argument("--out", type=Path, required=True, help="New JSON file for aggregate-only counts")
    args = parser.parse_args()
    for protected in (
        args.raw_root, args.baseline, Path("data/processed/features"),
        Path("data/processed/f3_v2"), Path("data/processed/f3_v2_profile"),
    ):
        safe_target(args.out, protected)
    validation = ValidationConfig.load(args.validation_config)
    eda = EDAConfig.load(args.eda_config)
    panel = read_panel(args.raw_root, args.baseline, validation, eda)
    with TemporaryDirectory(prefix="f4-preflight-") as tmp:
        with EventIdentityRegistry(Path(tmp) / "identity.sqlite3") as identity:
            accounts = load_sequences(panel.discovery, validation, eda, identity)
        result = count_fit_emissions(accounts)
    _metadata_hashes_match(args.raw_root, panel.manifest)
    result["frozen_v1_manifest_sha256"] = panel.manifest_sha256
    args.out.parent.mkdir(exist_ok=True, parents=True)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2, sort_keys=True)
        output.write("\n")
    print(json.dumps({
        "fit_limit": EMISSION_LIMIT,
        "discovery_accounts": len(accounts),
        "fold_fit_emissions": [fold["totals"]["modeled_rounds"] for fold in result["folds"]],
        "final_discovery_fit_emissions": result["final_discovery"]["totals"]["modeled_rounds"],
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
