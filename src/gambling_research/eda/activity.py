from .coverage import PlayerView


def activity_tables(view: PlayerView) -> tuple[list[dict], list[dict], list[dict]]:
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
    previous = None
    # itertuples renames underscore-prefixed columns, so use records here.
    for row in view.rounds.to_dict("records"):
        if previous and row["_segment"] == previous["_segment"]:
            intervals.append(view.keys | dict(previous_event_id=previous["event_id"], event_id=row["event_id"],
                gap_seconds=(row["timestamp"]-previous["timestamp"]).total_seconds()))
        previous = row
    return list(daily.values()), hourly, intervals
