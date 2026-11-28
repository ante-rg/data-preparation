"""Exercise the real explicit-cutoff CLI on stratified copies of source histories."""
import csv
from datetime import timedelta
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from behavior_oracle import behavioral
from raw_reconciliation import RAW, rows, same, time


def write_rows(path, records):
    with path.open('w', newline='') as handle:
        writer = csv.DictWriter(handle, list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def run():
    with TemporaryDirectory(prefix='ante-audit-cutoffs-') as temporary:
        root = Path(temporary)
        cutoffs = []
        sources = {}
        for package in ('p1', 'p2'):
            source = RAW/package
            target = root/'raw'/package
            mapping = sorted(rows(source/'account_currency.csv'), key=lambda r: r['file'])
            selected = [r for r in mapping if r['file'].endswith('SE.csv')][:3]
            selected += [r for r in mapping if not r['file'].endswith('SE.csv')][:3]
            for record in selected:
                path = record['file']
                copied = target/path
                copied.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source/path,copied)
                player = record['player_id']
                sources[package,player] = list(rows(source/path))
                cutoffs.append(dict(source_package=package, player_id=player, cutoff_utc='2024-04-01T00:00:00Z'))
            write_rows(target/'account_currency.csv',selected)
        write_rows(root/'cutoffs.csv',cutoffs)
        subprocess.run([sys.executable,'-m','gambling_research.features.cli','--raw-root',str(root/'raw'),
                        '--mode','explicit_cutoff','--cutoffs',str(root/'cutoffs.csv'),'--out',str(root/'out')], check=True)
        end = time(cutoffs[0]['cutoff_utc'])
        cache = {}
        empty = cells = 0
        for m,r in zip(rows(root/'out/observation_index.csv'),rows(root/'out/combined.csv'),strict=True):
            package,player,days,gap = m['source_package'],m['player_id'],int(m['window_days']),int(float(m['session_gap_minutes']))
            key = package,player,days
            if key not in cache:
                cache[key] = [e for e in sources[package,player] if end-timedelta(days=days) <= time(e['timestamp']) < end]
            events = cache[key]
            empty += not events
            assert len(events) == int(m['observed_event_count'])
            assert sum(e['event_type']=='ROUND' for e in events)==int(m['observed_round_count'])
            assert m['observation_id']==r['observation_id']
            expected = behavioral(events,gap)
            for name,actual in r.items():
                if name.startswith(('loss_deposit__','win_response__')):
                    _,qualified = name.split('__')
                    fund,field = qualified.split('_',1)
                    value = expected.get(fund,{}).get(field,None if 'mean_' in field else 0)
                    assert same(value,actual), (name,m,value,actual)
                    cells += 1
        print('Real cutoff check:',len(cache),'account/window contexts,',empty,
              'empty index rows,',cells,'behavioral cells matched.')


if __name__ == '__main__':
    run()
