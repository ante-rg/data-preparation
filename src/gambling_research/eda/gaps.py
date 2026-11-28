"""Compact interval statistics; event-level identifiers are optional audit output."""
import numpy as np
from .coverage import PlayerView

STATS = ["min_seconds", "mean_seconds", "median_seconds", "p90_seconds", "p95_seconds", "p99_seconds", "max_seconds"]


def round_gaps(view: PlayerView):
    timestamps = view.rounds.timestamp.tolist()
    segments = view.rounds["_segment"].tolist()
    for i in range(1, len(timestamps)):
        if segments[i] == segments[i-1]:
            yield i-1, i, (timestamps[i]-timestamps[i-1]).total_seconds()


def gap_summary(view: PlayerView) -> list[dict]:
    round_values = [gap for _,_,gap in round_gaps(view)]
    deposits = view.events.loc[view.events.event_type.eq("DepositWithdraw") & view.events.amount.map(lambda a: a is not None and a > 0)]
    times = deposits.timestamp.tolist()
    deposit_values = [(b-a).total_seconds() for a,b in zip(times,times[1:])]
    result = []
    for kind, values, candidates in [("round",round_values,max(0,len(view.rounds)-1)), ("deposit",deposit_values,max(0,len(times)-1))]:
        stats = dict.fromkeys(STATS)
        if values:
            data = np.asarray(values, dtype=float)
            q = np.quantile(data,[.5,.9,.95,.99],method="linear")
            stats = dict(min_seconds=float(data.min()),mean_seconds=float(data.mean()),median_seconds=float(q[0]),
                         p90_seconds=float(q[1]),p95_seconds=float(q[2]),p99_seconds=float(q[3]),max_seconds=float(data.max()))
        result.append(view.keys | dict(interval_type=kind,candidate_pairs=candidates,included_pairs=len(values),
            excluded_continuity_pairs=candidates-len(values),zero_gap_pairs=sum(v==0 for v in values)) | stats)
    return result
