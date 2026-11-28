"""Reconcile all descriptive EDA table families on a deterministic raw subset."""
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal as D
from math import ceil, floor
from pathlib import Path
import json
from statistics import mean, median, stdev

from raw_reconciliation import BREAKS, RAW, V, rows, same, time

SAMPLE_SIZE = 3


def baseline(rounds):
    bets, wins = [r[3] for r in rounds], [r[4] for r in rounds]
    return dict(rounds=len(bets), total_wagered=sum(bets), total_winnings=sum(wins),
                net_gambling_result=sum(wins)-sum(bets), mean_stake=mean(bets),
                min_stake=min(bets), max_stake=max(bets),
                std_stake_sample=stdev(bets) if len(bets)>1 else None)


def percentiles(values):
    values = sorted(values)
    def quantile(q):
        i = (len(values)-1)*q
        return values[floor(i)]+(i-floor(i))*(values[ceil(i)]-values[floor(i)])
    if not values:
        return dict.fromkeys(['min_seconds','mean_seconds','median_seconds','p90_seconds','p95_seconds','p99_seconds','max_seconds'])
    return dict(min_seconds=values[0],mean_seconds=mean(values),median_seconds=median(values),
                p90_seconds=quantile(.9),p95_seconds=quantile(.95),p99_seconds=quantile(.99),max_seconds=values[-1])


def calculate(events):
    out = defaultdict(dict)
    times = [time(e['timestamp']) for e in events]
    first,last = times[0],times[-1]
    hours = Counter()
    day = defaultdict(Counter)
    gameplay, deposits = [], []
    segment = before = 0
    for t,e in zip(times,events):
        kind, fund, order = e['event_type'],e['funding_source'],int(e['event_order'])
        segment += bool((before and order!=before+1) or kind.startswith('GameAction:')
                        or kind in BREAKS or kind not in V['known_event_types'])
        before = order
        day[t.date().isoformat()]['events'] += 1
        if kind == 'ROUND':
            gameplay.append((t,segment,fund,D(e['bet_amount']),D(e['win_amount'])))
            hours[t.hour] += 1
            day[t.date().isoformat()]['rounds'] += 1
        if kind == 'DepositWithdraw':
            a = D(e['amount'])
            if a > 0:
                day[t.date().isoformat()]['deposits'] += 1
                deposits.append(t)
            if a < 0:
                day[t.date().isoformat()]['withdrawals'] += 1
    out['coverage'][()] = dict(source_events=len(events), window_events=len(events), eligible_rounds=len(gameplay),
                              first_event_utc=first.isoformat(), last_event_utc=last.isoformat(),
                              observed_span_hours=(last-first).total_seconds()/3600,
                              calendar_days_spanned=(last.date()-first.date()).days+1,
                              event_active_days=len(day), round_active_days=len({r[0].date() for r in gameplay}),
                              continuity_breaks=segment, history_completeness='unverified')
    out['daily_activity'] = {(t,): {k:v[k] for k in ('events','rounds','deposits','withdrawals')} for t,v in day.items()}
    out['hourly_activity'] = {(str(h),): dict(rounds=hours[h]) for h in range(24)}
    r_gap = [(b[0]-a[0]).total_seconds() for a,b in zip(gameplay,gameplay[1:]) if a[1]==b[1]]
    d_gap = [(b-a).total_seconds() for a,b in zip(deposits,deposits[1:])]
    for name, values, n in [('round',r_gap,len(gameplay)),('deposit',d_gap,len(deposits))]:
        out['gap_summary'][name,] = dict(candidate_pairs=max(0,n-1), included_pairs=len(values),
                                        excluded_continuity_pairs=max(0,n-1)-len(values),
                                        zero_gap_pairs=values.count(0)) | percentiles(values)
    for n in (7,14,30):
        start = last-timedelta(days=n)
        selected = [r for r in gameplay if r[0]>start]
        et = [t for t in times if t>start]
        out['window_coverage'][str(n),] = dict(observed_events=len(et), eligible_rounds=len(selected),
                history_span_reaches_window_start=first<=start, event_active_days=len({t.date() for t in et}),
                round_active_days=len({r[0].date() for r in selected}),
                days_since_last_recorded_round=(last-gameplay[-1][0]).total_seconds()/86400 if gameplay else None,
                anchor_event_types=';'.join(sorted({e['event_type'] for e,t in zip(events,times) if t==last})),
                window_start_exclusive_utc=start.isoformat(), window_end_inclusive_utc=last.isoformat())
        for f in {r[2] for r in selected}:
            out['window_financials'][str(n),f] = baseline([r for r in selected if r[2]==f])
    for gap in (15,30,60):
        sessions = []
        for r in gameplay:
            if not sessions or r[1]!=sessions[-1][-1][1] or (r[0]-sessions[-1][-1][0]).total_seconds()>60*gap:
                sessions.append([r])
            else:
                sessions[-1].append(r)
        spans = []
        for i,part in enumerate(sessions,1):
            a,b = part[0][0],part[-1][0]
            span = (b-a).total_seconds()
            spans.append(span)
            funds = sorted({r[2] for r in part})
            out['sessions'][str(gap),str(i)] = dict(start_utc=a.isoformat(),end_utc=b.isoformat(),
                duration_seconds=span, rounds=len(part), rounds_per_elapsed_minute=60*len(part)/span if span else None,
                funding_categories=';'.join(funds))
            for f in funds:
                out['session_financials'][str(gap),str(i),f] = baseline([r for r in part if r[2]==f])
        out['session_sensitivity'][str(gap),] = dict(sessions=len(spans), median_duration_seconds=median(spans) if spans else None,
                total_elapsed_seconds=sum(spans), median_rounds=median([len(s) for s in sessions]) if sessions else None,
                singleton_sessions=sum(len(s)==1 for s in sessions))
    return out


def wallet_check(events, reported):
    comparable = mismatches = 0
    for previous, current in zip(events, events[1:]):
        a,b = previous['balance_after'],current['balance_after']
        if not a or not b or int(current['event_order']) != int(previous['event_order'])+1:
            continue
        kind = current['event_type']
        if kind=='ROUND':
            delta = D(current['win_amount'])-D(current['bet_amount'])
        elif kind=='FreeRound':
            delta = D(current['win_amount'])
        elif kind in ('DepositWithdraw', 'UpdateBonusBalance'):
            delta = D(current['amount'])
        else:
            continue
        comparable += 1
        mismatches += abs(D(b)-D(a)-delta)>D(V['balance_tolerance'])
    flags = {value['code']:value['count'] for value in reported['findings']}
    assert (comparable,mismatches)==(reported['balance_comparable_transitions'],flags.get('balance_transition_mismatch',0))
    return comparable,mismatches


def run():
    keys = dict(coverage=(),daily_activity=('date_utc',),hourly_activity=('hour_utc',),
                gap_summary=('interval_type',),window_coverage=('window_days',),
                window_financials=('window_days','funding_source'),sessions=('gap_minutes','session_id'),
                session_financials=('gap_minutes','session_id','funding_source'),session_sensitivity=('gap_minutes',))
    for package in ('p1','p2'):
        root = RAW/package
        mapping = sorted(rows(root/'account_currency.csv'),key=lambda r:r['file'])
        selected = [r['file'] for r in mapping if r['file'].endswith('SE.csv')][:SAMPLE_SIZE]
        selected += [r['file'] for r in mapping if not r['file'].endswith('SE.csv')][:SAMPLE_SIZE]
        tables = Path('reports/v4')/package/'eda/tables'
        validation = json.loads((tables.parent.parent/'validation.json').read_text())
        summaries = {record['file']:record for record in validation['players']}
        data = {}
        wallet = [0,0]
        for p in selected:
            events = list(rows(root/p))
            data[p] = calculate(events)
            for i,n in enumerate(wallet_check(events,summaries[p])):
                wallet[i] += n
        print(package, 'wallet diagnostic comparable/mismatch:',wallet)
        counts = Counter()
        for name,fields in keys.items():
            observed = defaultdict(dict)
            for row in rows(tables/(name+'.csv')):
                if row['file'] in data:
                    k = tuple(str(int(float(row[f]))) if f=='gap_minutes' else row[f] for f in fields)
                    observed[row['file']][k] = row
            for p,expected in data.items():
                assert set(expected[name]) == set(observed[p]), (package,p,name)
                for k,record in expected[name].items():
                    for field,value in record.items():
                        actual = observed[p][k][field]
                        assert same(value,actual), (package,p,name,k,field,value,actual)
                        counts[name] += 1
        print(package, 'compared fields by table:',dict(counts),flush=True)


if __name__=='__main__':
    run()
