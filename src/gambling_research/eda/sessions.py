from datetime import datetime
from math import inf
import statistics
from .config import EDAConfig
from .coverage import PlayerView
from .financial import round_summary


def _elapsed_nanoseconds(start, end) -> int:
    # Subtract the datetime components first and add the fractional remainders
    # explicitly. This keeps comparisons exact without a float or ns-scale delta.
    elapsed = datetime.__sub__(end, start)
    whole_microseconds = (elapsed.days * 86400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds
    return whole_microseconds * 1000 + getattr(end, "nanosecond", 0) - getattr(start, "nanosecond", 0)


def round_session_ids(rounds, gap_minutes: float) -> list[int]:
    """Assign source-ordered complete rounds using the shared EDA session rule."""
    times = rounds.timestamp.tolist()
    segments = rounds["_segment"].tolist()
    gap_seconds = gap_minutes * 60
    gap_ns = None
    if gap_seconds != inf:
        numerator, denominator = gap_seconds.as_integer_ratio()
        gap_ns = numerator * 1_000_000_000 // denominator
    identifiers = []
    current = 0
    for i,t in enumerate(times):
        if (i == 0 or segments[i] != segments[i - 1]
                or (gap_ns is not None and _elapsed_nanoseconds(times[i - 1], t) > gap_ns)):
            current += 1
        identifiers.append(current)
    return identifiers


def session_tables(view: PlayerView, config: EDAConfig) -> tuple[list[dict], list[dict], list[dict]]:
    details, by_funding, sensitivity = [], [], []
    for gap in config.session_gap_minutes:
        groups = []
        for i,identifier in enumerate(round_session_ids(view.rounds,gap)):
            if identifier>len(groups):
                groups.append([])
            groups[-1].append(i)
        durations = []
        for number, indices in enumerate(groups, 1):
            group = view.rounds.iloc[indices]
            start, end = group.timestamp.iloc[0], group.timestamp.iloc[-1]
            duration = (end-start).total_seconds()
            durations.append(duration)
            keys = view.keys | dict(gap_minutes=gap, session_id=number)
            details.append(keys | dict(start_utc=start, end_utc=end, duration_seconds=duration,
                rounds=len(group), rounds_per_elapsed_minute=len(group)/(duration/60) if duration else None,
                funding_categories=";".join(sorted(set(group.funding_source))),
                boundary_censoring="possible at both ends"))
            for funding, subset in group.groupby("funding_source", sort=True):
                by_funding.append(keys | dict(funding_source=funding) | round_summary(subset))
        sensitivity.append(view.keys | dict(gap_minutes=gap, sessions=len(groups),
            median_duration_seconds=statistics.median(durations) if durations else None,
            total_elapsed_seconds=sum(durations),
            median_rounds=statistics.median([len(g) for g in groups]) if groups else None,
            singleton_sessions=sum(len(g)==1 for g in groups)))
    return details, by_funding, sensitivity
