"""Independent CSV reconciliation. Run from the repository root with Python 3.12."""
import csv
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D
from hashlib import file_digest
import json
from pathlib import Path
import statistics
import tomllib

RAW = Path('data/raw')
FEATURES = Path('data/processed/features')
FUNDS = ('REAL', 'BONUS', 'MIXED')
V = tomllib.loads(Path('config/validation_v4.toml').read_text())
BREAKS = set(tomllib.loads(Path('config/eda_v4.toml').read_text())['additional_continuity_break_types'])


def rows(path):
    with path.open(newline='', encoding='utf-8-sig') as handle:
        yield from csv.DictReader(handle)


def digest(path):
    with path.open('rb') as handle:
        return file_digest(handle, 'sha256').hexdigest()


def time(raw):
    return datetime.fromisoformat(raw)


def same(expected, text):
    if expected is None:
        return text == ''
    if isinstance(expected, bool):
        return str(expected) == text
    if isinstance(expected, (int, float, D)):
        actual = D(str(text))
        return abs(actual - D(str(expected))) <= D('1e-12') * max(abs(actual), 1)
    return str(expected) == str(text)


def scan():
    prov = json.loads((FEATURES / 'provenance.json').read_text())
    for name, expected in prov['artifacts_sha256'].items():
        assert digest(FEATURES / name) == expected, name
    schema = json.loads((FEATURES / 'feature_dictionary.json').read_text())
    assert set(schema['features']) == set(schema['feature_sets']['combined'])
    index = list(rows(FEATURES / 'observation_index.csv'))
    assert len(index) == len({r['observation_id'] for r in index}) == 30000
    index_by = {(r['source_package'], r['player_id'], int(float(r['session_gap_minutes']))): r for r in index}
    baseline = {}
    import itertools
    names = ('combined', 'baseline', 'loss_deposit', 'win_response')
    streams = [rows(FEATURES / (name + '.csv')) for name in names]
    for meta, union, base, loss, win in itertools.zip_longest(index, *streams):
        assert union == (base | loss | win)
        assert meta['observation_id'] == union['observation_id']
        assert all(list(matrix)[1:] == schema['feature_sets'][name]
                   for name, matrix in zip(names, (union, base, loss, win)))
        baseline[meta['observation_id']] = (base, loss, win)
    player_sets = []
    code_different = [p for p, h in prov['source_code_sha256'].items()
                      if digest(Path('src/gambling_research') / p) != h]
    print('Feature provenance source hash differences:', code_different, flush=True)
    for package in ('p1', 'p2'):
        root = RAW / package
        stored = Path('reports/v4') / package
        val = json.loads((stored / 'validation.json').read_text())
        report = {r['file']: r for r in val['players']}
        tables = stored / 'eda/tables'
        fin = {(r['file'], r['funding_source']): r for r in rows(tables / 'round_financials.csv')}
        sess = {(r['file'], int(float(r['gap_minutes']))): r for r in rows(tables / 'session_sensitivity.csv')}
        trans = {r['file']: r for r in rows(tables / 'transactions.csv')}
        window = {(r['file'], int(r['window_days'])): r for r in rows(tables / 'window_coverage.csv')}
        cov = {r['file']: r for r in rows(tables / 'coverage.csv')}
        exclusions = {(r['file'], r['reason']): int(r['count']) for r in rows(tables / 'exclusions.csv')}
        cross = Counter()
        examples = []
        discrepancies = Counter()
        player_sets.append(set())
        meta = {r['file']: r for r in rows(root / 'account_currency.csv')}
        paths = sorted(root.glob('csv/*/*.csv'))
        assert set(meta) == set(report) == {p.relative_to(root).as_posix() for p in paths}
        for p in [root / 'README.md', root / 'account_currency.csv', *paths]:
            rel = p.relative_to(root).as_posix()
            sha = digest(p)
            assert prov['raw_input_sha256'][package + '/' + rel] == sha
            if rel not in report:
                continue
            assert report[rel]['sha256'] == sha
            player = meta[rel]['player_id']
            player_sets[-1].add(player)
            money = defaultdict(list)
            activity = []
            deposits = []
            types, funding, blanks = Counter(), Counter(), Counter()
            first = last = previous = None
            segment = 0
            seen = set()
            had_exclusion = False
            for row in rows(p):
                assert None not in row and None not in row.values()
                assert row['player_id'] == player and row['event_id'] not in seen
                seen.add(row['event_id'])
                for k, v in row.items():
                    if v == '':
                        blanks[k] += 1
                kind, fund = row['event_type'], row['funding_source']
                types[kind] += 1
                funding[fund] += 1
                t, order = time(row['timestamp']), int(row['event_order'])
                assert (last is None or last <= t) and (previous is None or previous < order)
                first = first or t
                if (kind.startswith('GameAction:') or kind in BREAKS
                        or kind not in V['known_event_types'] or (previous is not None and order != previous + 1)):
                    segment += 1
                last, previous = t, order
                if kind == 'ROUND':
                    b, w = D(row['bet_amount']), D(row['win_amount'])
                    assert fund in FUNDS and b >= 0 and w >= 0 and row['game_id']
                    activity.append((t, segment, fund, b, w, row['game_id']))
                elif kind == 'DepositWithdraw':
                    a = D(row['amount'])
                    money['deposit' if a > 0 else 'withdrawal' if a < 0 else 'zero_transaction'].append(abs(a))
                    if a > 0:
                        deposits.append(t)
                elif kind == 'UpdateBonusBalance':
                    a = D(row['amount'])
                    if a:
                        money['bonus_credit' if a > 0 else 'bonus_debit'].append(abs(a))
                elif kind == 'FreeRound':
                    money['free_round_bonus_credit'].append(D(row['win_amount']))
                elif kind in ('WithdrawalReserved', 'WithdrawalCancelled'):
                    money['withdrawal_reserved' if kind.endswith('Reserved') else 'withdrawal_cancelled'].append(abs(D(row['amount'])))
                elif kind == 'selfexclusevOn':
                    had_exclusion = True
                if kind == 'ROUND' and had_exclusion:
                    cross['post_exclusion_rounds'] += 1
                if kind.startswith('GameAction:'):
                    cross['standalone_actions'] += 1
                    cross['standalone_actions_with_money'] += bool(row['bet_amount'] or row['win_amount'])
            vrow = report[rel]
            assert vrow['event_types'] == types and vrow['funding_sources'] == funding
            assert all(blanks[k] == n for k, n in vrow['missing_values'].items())
            assert len(seen) == vrow['rows'] and len(activity) == vrow['complete_rounds']
            assert vrow['player_ids'] == [player] and meta[rel]['currency'] == vrow['currency']
            assert vrow['time_range_utc'] == [first.isoformat(), last.isoformat()]
            assert int(cov[rel]['eligible_rounds']) == len(activity)
            for days in (7, 14, 30):
                assert int(window[rel, days]['eligible_rounds']) == sum(t > last - timedelta(days=days) for t, *_ in activity)
            excluded = sum(n for k, n in types.items() if k.startswith('GameAction:'))
            assert exclusions.get((rel, 'ambiguous_game_action'), 0) == excluded
            tx = {'missing_bonus_amount_count': 0, 'zero_transaction_count': len(money['zero_transaction'])}
            for kind in ('deposit', 'withdrawal', 'withdrawal_reserved', 'withdrawal_cancelled'):
                tx.update({kind + '_count': len(money[kind]), kind + '_amount': sum(money[kind])})
            for kind in ('bonus_credit', 'bonus_debit', 'free_round_bonus_credit'):
                tx[kind] = sum(money[kind])
            tx.update(bonus_credit_observed=tx['bonus_credit'], bonus_debit_observed=tx['bonus_debit'])
            for field, expected in tx.items():
                assert same(expected, trans[rel][field]), (rel, field)
            by_fund = {f: [a for a in activity if a[2] == f] for f in FUNDS}
            aggregates = {}
            for f, part in by_fund.items():
                bets, wins = [a[3] for a in part], [a[4] for a in part]
                rnd = dict(rounds=len(bets), total_wagered=sum(bets), total_winnings=sum(wins),
                           net_gambling_result=sum(wins) - sum(bets),
                           mean_stake=statistics.mean(bets) if bets else None,
                           min_stake=min(bets, default=None), max_stake=max(bets, default=None),
                           std_stake_sample=statistics.stdev(bets) if len(bets) > 1 else None)
                if bets:
                    for field, expected in rnd.items():
                        assert same(expected, fin[rel, f][field]), (rel, f, field, expected)
                days = len({a[0].date() for a in part})
                aggregates.update({f'{f}_{k}': v for k, v in (rnd | dict(
                    recorded_active_days=days, observed_games=len({a[5] for a in part}),
                    losing_rounds=sum(w < b for b, w in zip(bets, wins)),
                    winning_rounds=sum(w > b for b, w in zip(bets, wins)),
                    break_even_rounds=sum(w == b for b, w in zip(bets, wins)),
                    rounds_per_recorded_active_day=len(bets) / days if days else None)).items()})
            for gap in (15, 30, 60):
                sessions = []
                for t, seg, *_ in activity:
                    if not sessions or seg != sessions[-1][3] or (t - sessions[-1][1]).total_seconds() > gap * 60:
                        sessions.append([t, t, 1, seg])
                    else:
                        sessions[-1][1] = t
                        sessions[-1][2] += 1
                durations = [(b-a).total_seconds() for a, b, *_ in sessions]
                s = sess[rel, gap]
                assert len(sessions) == int(s['sessions']) and same(sum(durations), s['total_elapsed_seconds'])
                cross[f'sessions_{gap}'] += len(sessions)
                m = index_by[package, player, gap]
                assert int(m['observed_event_count']) == len(seen) and int(m['observed_round_count']) == len(activity)
                assert time(m['observed_start_utc']) == first and time(m['observed_end_utc']) == last
                base, loss, win = baseline[m['observation_id']]
                acct = tx | dict(sessions=len(sessions), total_session_elapsed_seconds=sum(durations),
                                 mean_session_elapsed_seconds=statistics.mean(durations) if durations else None,
                                 median_session_elapsed_seconds=statistics.median(durations) if durations else None,
                                 deposit_active_days=len({t.date() for t in deposits}),
                                 mean_deposit_gap_seconds=statistics.mean((b-a).total_seconds() for a,b in zip(deposits,deposits[1:])) if len(deposits)>1 else None)
                baseline_expected = {f'account_{k}': v for k, v in acct.items()} | aggregates
                assert len(baseline_expected) == len(base)-1
                for field, expected in baseline_expected.items():
                    if not same(expected, base['baseline__'+field]):
                        discrepancies['baseline__'+field] += 1
                        if len(examples) < 8:
                            examples.append((rel, gap, field, str(expected), base['baseline__'+field]))
                for f, part in by_fund.items():
                    nloss = sum(w < b for _,_,_,b,w,_ in part)
                    nwins = sum(b > 0 and w >= b*10 for _,_,_,b,w,_ in part)
                    assert int(loss[f'loss_deposit__{f}_loss_run_rounds']) == nloss
                    assert int(win[f'win_response__{f}_win_triggers']) == nwins
            cross['histories'] += 1
            cross['events'] += len(seen)
            cross['rounds'] += len(activity)
            cross.update({f'rounds_{f}': len(a) for f,a in by_fund.items()})
            cross['exclusion_activations'] += types['selfexclusevOn']
            cross['exclusion_histories'] += had_exclusion
            cross['flagged_filenames'] += p.stem.endswith('SE')
            cross['flag_event_disagreements'] += p.stem.endswith('SE') != had_exclusion
            if cross['histories'] % 500 == 0:
                print(package, cross['histories'], flush=True)
        print(package, dict(cross), 'baseline differences:', dict(discrepancies), examples, flush=True)
    print('Player IDs shared across packages:', len(player_sets[0] & player_sets[1]), flush=True)


if __name__ == '__main__':
    scan()
