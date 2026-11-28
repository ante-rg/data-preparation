"""Direct event scan and bounded round slicing, independent of project modules."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal as D
import statistics

from raw_reconciliation import BREAKS, V, RAW, FEATURES, rows, same, time


def mean(values):
    return statistics.mean(values) if values else None


def behavioral(events, gap, horizon=10):
    """Produce independent per-funding checks using a forward event scan."""
    types = set(V['known_event_types'])
    rounds, deposits, barriers = [], [], set()
    prev_order = None
    block, session = -1, 0
    boundary = False
    for pos, e in enumerate(events):
        kind, stamp, order = e['event_type'], time(e['timestamp']), int(e['event_order'])
        fund = e['funding_source']
        if kind.startswith('GameAction:') or kind in BREAKS or kind not in types or (
                prev_order is not None and order != prev_order + 1):
            barriers.add(pos)
            boundary = True
        prev_order = order
        if kind == 'DepositWithdraw' and D(e['amount']) > 0:
            deposits.append((pos, stamp))
        if kind != 'ROUND':
            continue
        if not rounds or boundary or (stamp-rounds[-1][1]).total_seconds() > gap*60:
            session += 1
            block += 1
        elif rounds[-1][2] != fund:
            block += 1
        rounds.append((pos, stamp, fund, D(e['bet_amount']), D(e['win_amount']), session, block))
        boundary = False
    dep = dict(deposits)
    round_map = {r[0]: r for r in rounds}
    next_round = {}
    future = None
    for pos in range(len(events)-1, -1, -1):
        if pos in dep:
            next_round[pos] = future
        if pos in round_map:
            future = round_map[pos]
    runs = defaultdict(list)
    pending = []
    known_reset = False
    left = False

    def close(right=False, deposit=None):
        if pending:
            runs[pending[0][2]].append((pending[:], left, right, deposit))
            pending.clear()

    for pos in range(len(events)):
        if pos in barriers:
            close()
            known_reset = True
        elif pos in dep:
            close(deposit=pos)
            known_reset = True
        if pos in round_map:
            r = round_map[pos]
            if pending and r[5:] != pending[-1][5:]:
                close()
                known_reset = True
            if r[4] >= r[3]:
                close()
                known_reset = True
            else:
                if not pending:
                    left = not known_reset
                pending.append(r)
    close(right=True)
    blocks = defaultdict(list)
    for r in rounds:
        blocks[r[-1]].append(r)
    out = {}
    groups = defaultdict(list)
    for r in rounds:
        groups[r[2]].append(r)
    for fund in (*groups, *(['NO_OBSERVED_ROUNDS'] if not groups else [])):
        rr = runs[fund]
        losses = [r for seq, *_ in rr for r in seq]
        links = [(seq[-1], d) for seq, _, _, d in rr if d is not None]
        delays = [(dep[d]-r[1]).total_seconds() for r,d in links]
        continued = [(r, next_round[d]) for r,d in links
                     if next_round[d] is not None and (r[2], r[5]) == (next_round[d][2], next_round[d][5])]
        metrics = dict(rounds=len(groups[fund]), losing_rounds=len(losses), zero_stake_rounds=sum(r[3] == 0 for r in groups[fund]),
                       loss_runs=len(rr), loss_run_rounds=len(losses), max_observed_loss_run=max((len(seq) for seq,*_ in rr), default=0),
                       left_censored_loss_runs=sum(a for _,a,_,_ in rr), right_censored_loss_runs=sum(b for _,_,b,_ in rr),
                       observed_run_losses=sum(r[3]-r[4] for r in losses), loss_deposit_links=len(links),
                       loss_deposit_links_beyond_gap=sum(d>gap*60 for d in delays), continued_play_same_session=len(continued),
                       mean_observed_loss_run_length=mean([len(seq) for seq,*_ in rr]), mean_loss_to_deposit_seconds=mean(delays),
                       mean_first_stake_change_after_deposit=mean([b[3]/a[3]-1 for a,b in continued]))
        for trigger in ('loss', 'win'):
            complete, partial, prepost, intensity, deposit_delays = [], [], [], [], []
            zero = 0
            for block in blocks.values():
                if block[0][2] != fund:
                    continue
                for i, r in enumerate(block):
                    pos, t, _, bet, win, *_ = r
                    if bet == 0 or (win >= bet if trigger == 'loss' else win < bet*10):
                        continue
                    after = block[i+1:i+1+horizon]
                    if not after:
                        zero += 1
                        continue
                    stakes = [j[3] for j in after]
                    change = mean(stakes)/bet - 1
                    if len(after) < horizon:
                        partial.append(change)
                        continue
                    complete.append(change)
                    candidates = [stamp for p,stamp in deposits if pos < p <= after[-1][0]]
                    if candidates:
                        deposit_delays.append((candidates[0]-t).total_seconds())
                    if i >= horizon:
                        before = block[i-horizon:i]
                        prev_total = sum(j[3] for j in before)
                        if prev_total > 0:
                            prepost.append(sum(stakes)/prev_total - 1)
                        a,b = (t-before[0][1]).total_seconds(), (after[-1][1]-t).total_seconds()
                        if a > 0 and b > 0:
                            intensity.append(a/b-1)
            fields = dict(triggers=len(complete)+len(partial)+zero, complete=len(complete),
                          truncated=len(partial)+zero, zero_followup=zero, truncated_observed=len(partial),
                          prepost_pairs=len(prepost), intensity_pairs=len(intensity),
                          deposit_in_complete_response=len(deposit_delays), mean_stake_change_complete=mean(complete),
                          mean_stake_change_truncated=mean(partial), mean_prepost_stake_change=mean(prepost),
                          mean_prepost_intensity_change=mean(intensity), mean_seconds_to_deposit_complete=mean(deposit_delays))
            metrics.update({trigger + '_' + k: v for k,v in fields.items()})
        out[fund] = metrics
    return out


def differential():
    from pathlib import Path
    meta = list(rows(FEATURES / 'observation_index.csv'))
    for pkg in ('p1', 'p2'):
        root = RAW / pkg
        mapping = list(rows(root / 'account_currency.csv'))
        earliest = sorted(mapping, key=lambda r: r['file'])
        # Three ordinary and three SE-flagged histories in each package.
        selected = [r for r in earliest if r['file'].endswith('SE.csv')][:3]
        selected += [r for r in earliest if not r['file'].endswith('SE.csv')][:3]
        files = {r['file'] for r in selected}
        ids = {r['player_id'] for r in selected}
        ref = {(r['file'], int(r['window_days']), int(float(r['gap_minutes'])), r['funding_source']): r
               for r in rows(Path('reports/v4') / pkg / 'behavioral/summary.csv') if r['file'] in files}
        obs = {(r['player_id'], int(float(r['session_gap_minutes']))): r['observation_id'] for r in meta
               if r['source_package'] == pkg and r['player_id'] in ids}
        combined = {r['observation_id']: r for r in rows(FEATURES / 'combined.csv') if r['observation_id'] in set(obs.values())}
        count = ecount = 0
        mismatches = []
        for item in selected:
            p = item['file']
            events = list(rows(root / p))
            anchor = time(events[-1]['timestamp'])
            for gap in (15,30,60):
                actual = combined[obs[item['player_id'], gap]]
                result = behavioral(events, gap)
                for key, value in actual.items():
                    if key.startswith(('loss_deposit__','win_response__')):
                        _, suffix = key.split('__')
                        fund, field = suffix.split('_',1)
                        expected = result.get(fund, {}).get(field, None if 'mean_' in field else 0)
                        if not same(expected, value):
                            mismatches.append((p,gap,key,expected,value))
                        count += 1
                for days in (7,14,30):
                    selected_events = [e for e in events if time(e['timestamp']) > anchor-timedelta(days=days)]
                    for f, fields in behavioral(selected_events, gap).items():
                        actual = ref[p,days,gap,f]
                        for field, expected in fields.items():
                            if not same(expected, actual[field]):
                                mismatches.append((p,gap,days,f,field,expected,actual[field]))
                            ecount += 1
        print(pkg, sorted(files), 'feature values', count, 'EDA values',ecount,
              'mismatches', len(mismatches), mismatches[:12], flush=True)


if __name__ == '__main__':
    differential()
