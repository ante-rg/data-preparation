from .coverage import PlayerView
from .gaps import round_gaps


def activity_tables(view: PlayerView, include_intervals: bool = False) -> tuple[list[dict], list[dict], list[dict]]:
    daily = {}
    for row in view.events.itertuples():
        date = row.timestamp.date().isoformat()
        record = daily.setdefault(date, view.keys | dict(date_utc=date, events=0, rounds=0, deposits=0, withdrawals=0))
        record["events"] += 1
        if row.event_type == "DepositWithdraw":
            record["deposits"] += int(row.amount > 0)
            record["withdrawals"] += int(row.amount < 0)
    for t in view.rounds.timestamp:
        daily[t.date().isoformat()]["rounds"] += 1
    hourly = []
    for hour in range(24):
        hourly.append(view.keys | dict(hour_utc=hour, rounds=sum(t.hour == hour for t in view.rounds.timestamp)))
    intervals = []
    if include_intervals:
        ids = view.rounds.event_id.tolist()
        intervals = [view.keys | dict(previous_event_id=ids[a],event_id=ids[b],gap_seconds=gap)
                     for a,b,gap in round_gaps(view)]
    return list(daily.values()), hourly, intervals
