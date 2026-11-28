"""Eligibility and temporal coverage; never infer complete observation from endpoints."""
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import IntFlag, auto
import pandas as pd
from ..config import ValidationConfig
from ..loader import Dataset
from ..normalization import normalize, complete_round_mask, timestamp
from .config import EDAConfig


# A missing bonus adjustment amount affects bonus-flow totals, not complete ROUND observations.
NONBLOCKING_ERRORS = {"missing_or_invalid_UpdateBonusBalance_amount"}

def blocking_errors(report: dict) -> list[str]:
    return [f["code"] for f in report["findings"]
            if f["severity"] == "error" and f["code"] not in NONBLOCKING_ERRORS]


@dataclass
class PlayerView:
    file: str
    player_id: str
    currency: str
    events: pd.DataFrame
    rounds: pd.DataFrame
    observation_start: datetime | None = None
    observation_end: datetime | None = None

    @property
    def keys(self) -> dict:
        return dict(file=self.file, player_id=self.player_id, currency=self.currency)


class ContinuityBreak(IntFlag):
    ORDER_GAP = auto()
    RESIDUAL_GAME_ACTION = auto()
    UNKNOWN_EVENT_TYPE = auto()
    CONFIGURED_EVENT = auto()
    INELIGIBLE_ROUND = auto()


def prepare_player_view(file: str, player_id: str, currency: str, events: pd.DataFrame,
                        validation_config: ValidationConfig, config: EDAConfig, *,
                        record_numbers: Sequence[int] | None = None,
                        observation_start: datetime | None = None,
                        observation_end: datetime | None = None) -> PlayerView:
    """Mark shared eligibility and breaks on a validated, source-ordered observation."""
    events = events.copy(deep=False)
    if record_numbers is not None:
        events["_source_record"] = pd.Series(record_numbers, index=events.index, dtype=int)
    eligible = complete_round_mask(events, validation_config.funding_sources)
    orders = events.event_order.tolist()
    order_gap = pd.Series([i > 0 and order != orders[i - 1] + 1 for i, order in enumerate(orders)],
                          index=events.index, dtype=bool)
    residual = events.event_type.str.startswith("GameAction:")
    reasons = (
        order_gap.astype(int) * ContinuityBreak.ORDER_GAP.value
        + residual.astype(int) * ContinuityBreak.RESIDUAL_GAME_ACTION.value
        + (~events.event_type.isin(validation_config.known_event_types) & ~residual).astype(int)
        * ContinuityBreak.UNKNOWN_EVENT_TYPE.value
        + events.event_type.isin(config.additional_continuity_break_types).astype(int)
        * ContinuityBreak.CONFIGURED_EVENT.value
        + (events.event_type.eq("ROUND") & ~eligible).astype(int) * ContinuityBreak.INELIGIBLE_ROUND.value
    )
    events["_continuity_reasons"] = reasons
    events["_segment"] = reasons.ne(0).astype(int).cumsum()
    return PlayerView(file, player_id, currency, events, events.loc[eligible].copy(),
                      observation_start, observation_end)


def iter_prepared(dataset: Dataset, validation: dict, config: EDAConfig,
            validation_config: ValidationConfig):
    """Validation is supplied from the same in-memory dataset by the runner."""
    duplicates = validation["overall"]["duplicate_event_ids_across_dataset"]
    repeated_players = validation["overall"]["players_in_multiple_files"]
    reports = {p["file"]: p for p in validation["players"]}
    for source in dataset.files:
        exclusions = []
        report = reports[source.source_id]
        if source.sha256 != report["sha256"]:
            raise ValueError(f"Input changed after validation: {source.source_id}")
        reasons = blocking_errors(report)
        # Balance diagnostics do not prevent EDA of event amounts.
        reasons += list(validation.get("global_metadata_issues", validation["metadata_issues"]))
        reasons += report.get("metadata_issues", [])
        if any(x in repeated_players for x in report.get("player_ids", [])):
            reasons.append("player_in_multiple_files")
        if list(source.raw.columns).count("event_id")==1 and source.raw.event_id.isin(duplicates).any():
            reasons.append("duplicate_event_id_across_dataset")
        if reasons:
            exclusions.append(dict(file=source.source_id, scope="entire_history", count=report["rows"], reason="; ".join(reasons)))
            yield None, None, exclusions
            continue
        events = normalize(source.raw)
        start = timestamp(config.observation_start) if config.observation_start else None
        end = timestamp(config.observation_end) if config.observation_end else None
        mask = pd.Series(True, index=events.index)
        if start:
            mask &= events.timestamp.map(lambda t: t >= start)
        if end:
            mask &= events.timestamp.map(lambda t: t < end)
        selected = events.loc[mask]
        outside = len(events) - len(selected)
        if outside:
            exclusions.append(dict(file=source.source_id, scope="all_analyses", count=outside, reason="outside_observation_window"))
        missing_bonus = selected.event_type.eq("UpdateBonusBalance") & selected.amount.isna()
        if missing_bonus.any():
            exclusions.append(dict(file=source.source_id, scope="bonus_flow_totals", count=int(missing_bonus.sum()), reason="missing_bonus_adjustment_amount; full bonus totals unavailable"))
        records = source.record_numbers or range(2, len(events) + 2)
        player = report["player_ids"][0]
        view = prepare_player_view(source.source_id, player, report["currency"] or "UNKNOWN", selected,
                                   validation_config, config,
                                   record_numbers=[record for record, keep in zip(records, mask) if keep],
                                   observation_start=start, observation_end=end)
        selected, rounds = view.events, view.rounds
        reasons = selected["_continuity_reasons"]
        for label, flag in [("ambiguous_game_action", ContinuityBreak.RESIDUAL_GAME_ACTION),
                            ("unknown_event_type", ContinuityBreak.UNKNOWN_EVENT_TYPE),
                            ("ineligible_round", ContinuityBreak.INELIGIBLE_ROUND)]:
            count = int((reasons & flag.value).ne(0).sum())
            if count:
                exclusions.append(dict(file=source.source_id, scope="round_analyses", count=count, reason=label))
        first = selected.timestamp.iloc[0] if len(selected) else None
        last = selected.timestamp.iloc[-1] if len(selected) else None
        coverage = view.keys | dict(source_events=len(events), window_events=len(selected), eligible_rounds=len(rounds),
            first_event_utc=first, last_event_utc=last,
            observed_span_hours=(last-first).total_seconds()/3600 if first else None,
            calendar_days_spanned=(last.date()-first.date()).days+1 if first else 0,
            event_active_days=len({t.date() for t in selected.timestamp}),
            round_active_days=len({t.date() for t in rounds.timestamp}),
            continuity_breaks=int(reasons.ne(0).sum()), history_completeness="unverified")
        yield view, coverage, exclusions


def prepare(dataset: Dataset, validation: dict, config: EDAConfig,
            validation_config: ValidationConfig) -> tuple[list[PlayerView], list[dict], list[dict]]:
    """In-memory convenience API for small datasets and interactive use."""
    views, coverage, exclusions = [], [], []
    for view, record, excluded in iter_prepared(dataset, validation, config, validation_config):
        exclusions.extend(excluded)
        if view is not None:
            views.append(view)
            coverage.append(record)
    return views, coverage, exclusions
