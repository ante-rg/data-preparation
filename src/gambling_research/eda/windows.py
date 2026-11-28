"""Retrospective descriptions anchored to the last selected recorded event.

These windows are (anchor - days, anchor], including all events tied at anchor.
The endpoint is outcome-dependent and must not silently become a prediction cutoff.
"""
from datetime import timedelta
from .coverage import PlayerView
from .config import EDAConfig
from .financial import round_summary


def window_tables(view: PlayerView, config: EDAConfig) -> tuple[list[dict],list[dict]]:
    coverage,financials = [],[]
    if view.events.empty:
        return coverage,financials
    anchor = view.events.timestamp.iloc[-1]
    history_start = view.events.timestamp.iloc[0]
    last_round = view.rounds.timestamp.iloc[-1] if len(view.rounds) else None
    for days in config.descriptive_window_days:
        start = anchor-timedelta(days=days)
        events = view.events.loc[view.events.timestamp.map(lambda t:t>start)]
        rounds = view.rounds.loc[view.rounds.timestamp.map(lambda t:t>start)]
        keys = view.keys | dict(window_days=days,window_start_exclusive_utc=start,window_end_inclusive_utc=anchor)
        coverage.append(keys | dict(anchor_policy="last_selected_recorded_event_retrospective",history_first_event_utc=history_start,
            history_span_reaches_window_start=history_start<=start,coverage_status="unverified",
            observed_events=len(events),eligible_rounds=len(rounds),
            event_active_days=len({t.date() for t in events.timestamp}),round_active_days=len({t.date() for t in rounds.timestamp}),
            days_since_last_recorded_round=(anchor-last_round).total_seconds()/86400 if last_round else None,
            anchor_event_types=";".join(sorted(set(view.events.loc[view.events.timestamp.eq(anchor),"event_type"])))))
        for funding,group in rounds.groupby("funding_source",sort=True):
            financials.append(keys | dict(funding_source=funding) | round_summary(group))
    return coverage,financials
