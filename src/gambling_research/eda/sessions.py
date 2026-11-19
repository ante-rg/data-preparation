import statistics
from .config import EDAConfig
from .coverage import PlayerView
from .financial import round_summary


def session_tables(view: PlayerView, config: EDAConfig) -> tuple[list[dict], list[dict], list[dict]]:
    details, by_funding, sensitivity = [], [], []
    rows = view.rounds.to_dict("records")
    for gap in config.session_gap_minutes:
        groups = []
        for i, row in enumerate(rows):
            if i == 0 or row["_segment"] != rows[i-1]["_segment"] or (row["timestamp"]-rows[i-1]["timestamp"]).total_seconds() > gap*60:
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
