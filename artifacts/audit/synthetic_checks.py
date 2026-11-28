"""Hand-calculated stress histories against the real pipeline entry points."""
import csv
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os

from gambling_research.behavioral.analysis import analyze_context
from gambling_research.behavioral.config import BehavioralConfig
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.coverage import prepare
from gambling_research.eda.report import snapshot, write_eda
from gambling_research.features.config import FeatureConfig
from gambling_research.features.extraction import prepare_history, prepare_window, extract_groups, WindowValidationError
from gambling_research.features.export import export_features
from gambling_research.features.io import load_feature_set
from gambling_research.loader import load_file, load_dataset
from gambling_research.validation import validate_dataset, validate_file

V = ValidationConfig.load(Path('config/validation_v4.toml'))
E = EDAConfig.load(Path('config/eda_v4.toml'))
B = BehavioralConfig.load(Path('config/behavioral.toml'))
F = FeatureConfig.load(Path('config/features.toml'))
T = datetime(2026, 1, 1, tzinfo=timezone.utc)


def event(i, minute, kind='ROUND', bet='', win='', amount='', funding='REAL', player='p', **override):
    return dict(player_id=player, event_id=f'e{i}', event_order=i, timestamp=(T+timedelta(minutes=minute)).isoformat(),
                event_type=kind, game_id='g' if kind == 'ROUND' else '', bet_amount=bet, win_amount=win,
                amount=amount, balance_after='', funding_source=funding if kind == 'ROUND' else '') | override


def write(p, events):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('w', newline='') as f:
        w = csv.DictWriter(f, list(V.required_columns))
        w.writeheader()
        w.writerows(events)
    return load_file(p)


def outcome(name, expected, actual):
    print(f'{name} | {expected} | {actual} | {"MATCH" if actual == expected else "DIFF"}')


def main():
    with TemporaryDirectory(prefix='ante-audit-fixtures-') as temp:
        root = Path(temp)
        path = root/'single.csv'
        single = write(path, [event(1, 0, bet=2, win=0)])
        view = prepare_history(single, 'p', 'EUR', V, E)
        groups = extract_groups(view, 15, F, B, V, E)
        base = groups['baseline']
        outcome('Single round: count, deposits, deposit gap, sample SD, session elapsed',
                (1, 0, None, None, 0), tuple(base['baseline__'+k] for k in
                    ['REAL_rounds','account_deposit_count','account_mean_deposit_gap_seconds',
                     'REAL_std_stake_sample','account_total_session_elapsed_seconds']))
        events = [
            event(1, 0, bet=2, win=0),
            event(2, 1, bet=3, win=1),
            event(3, 1, 'DepositWithdraw', amount=20),
            event(4, 1, bet=6, win=6),
            event(5, 2, bet=2, win=20),
            event(6, 3, bet=4, win=4),
            event(7, 4, 'GameAction:bet', bet=40),
            event(8, 4, 'GameAction:bet', bet=50),
            event(9, 4, 'GameAction:win', win=60),
            event(10, 4, bet=1, win=0, funding='BONUS'),
            event(11, 5, 'selfexclusevOn'),
            event(12, 20, bet=1, win=1),
            event(13, 20, 'UpdateBonusBalance', amount=7),
            event(14, 20, 'UpdateBonusBalance', amount=-2),
            event(15, 20, 'FreeRound', win=3),
            event(16, 20, 'DepositWithdraw', amount=-5),
        ]
        s = write(path, events)
        v = prepare_history(s, 'p', 'EUR', V, E)
        g = extract_groups(v, 15, F, B, V, E)
        base, loss, win = g['baseline'], g['loss_deposit'], g['win_response']
        outcome('REAL and BONUS round count, wager, net and break-even',
                (6, 18, 14, 3, 1, 1, -1), tuple(base['baseline__'+k] for k in
                    ['REAL_rounds','REAL_total_wagered','REAL_net_gambling_result','REAL_break_even_rounds',
                     'BONUS_rounds','BONUS_total_wagered','BONUS_net_gambling_result']))
        outcome('Deposit/withdrawal, bonus credit/debit and free-round credit', (20,5,7,2,3),
                tuple(base['baseline__account_'+k] for k in
                      ['deposit_amount','withdrawal_amount','bonus_credit','bonus_debit','free_round_bonus_credit']))
        outcome('REAL loss-run length, total loss, deposit links, delay and stake change', (2,4,1,0,1),
                tuple(loss['loss_deposit__REAL_'+k] for k in ['max_observed_loss_run','observed_run_losses',
                    'loss_deposit_links','mean_loss_to_deposit_seconds','mean_first_stake_change_after_deposit']))
        outcome('Significant win with one next round, stake increases from 2 to 4', (1,0,1,1),
                tuple(win['win_response__REAL_'+k] for k in ['win_triggers','win_complete','win_truncated',
                    'win_mean_stake_change_truncated']))
        fall = [event(1,0,bet=10,win=100)] + [
            event(i,i-1,bet=5,win=5) for i in range(2,12)]
        fall_view = prepare_history(write(root/'fall.csv',fall),'p','EUR',V,E)
        fall_features = extract_groups(fall_view,15,F,B,V,E)['win_response']
        outcome('Complete positive-stake win response with a stake decrease', (1,0,-0.5),
                tuple(fall_features['win_response__REAL_'+k] for k in
                      ('win_complete','win_truncated','win_mean_stake_change_complete')))
        vr = validate_file(s,V)
        findings = {r['code']:r['count'] for r in vr['findings']}
        outcome('Unpaired standalone rows and retained post-exclusion play', (3,1),
                (findings['ambiguous_game_action'],sum(v.rounds.event_order>11)))
        outcome('15 vs 30 minute session count (ambiguity and 16-minute gap)', (3,2), tuple(
            extract_groups(v, gap, F, B, V, E)['baseline']['baseline__account_sessions'] for gap in (15,30)))
        outside = event(1,-1,bet=9,win=0)
        boundary = [outside, event(2,0,bet=1,win=0), event(3,0,bet=2,win=0),
                    event(4,7*1440,bet=3,win=0), event(5,7*1440,bet=4,win=0)]
        window = prepare_window(write(path,boundary),'p','EUR',T+timedelta(days=7),7,V,E)
        outcome('Half-open 7-day window retains both left ties and excludes both right ties',
                [2,3], window.rounds.event_order.tolist())
        bad = write(path, [event(1,0,bet=2,win=0,balance_after='corrupted')])
        def usable(s):
            try:
                return len(prepare_history(s,'p','EUR',V,E).rounds)
            except WindowValidationError as exc:
                return str(exc).split(':')[-1].strip()
        outcome('Valid round with invalid optional balance', 1, usable(bad))
        whitespace = write(path, [event(1,0,bet='2',win='0',game_id=' ',event_id=' ')])
        outcome('Whitespace-only required event/game identifiers flagged', True,
                any(f['severity']=='error' for f in validate_file(whitespace,V)['findings']))
        order_gap = write(path, [event(1,-1,'selfexclusevOn'),event(3,0,bet=1,win=0)])
        v = prepare_history(order_gap,'p','EUR',V,E)
        outcome('Left-censoring when a continuity barrier is recorded on first losing round', 0,
                analyze_context(v,15,B)[0][0]['left_censored_loss_runs'])
        package_root = root/'duplicate-root'
        package = package_root/'p1'
        mapping = []
        for player in ('p','q'):
            file = f'{player}.csv'
            write(package/file,[event(1,0,bet=1,win=0,player=player)])
            mapping.append(dict(player_id=player,file=file,currency='EUR'))
        with (package/'account_currency.csv').open('w', newline='') as f:
            writer = csv.DictWriter(f, ['player_id','file','currency'])
            writer.writeheader()
            writer.writerows(mapping)
        dataset = load_dataset(package)
        quality = validate_dataset(dataset,V)
        edi = len(prepare(dataset,quality,E,V)[0])
        out = root/'feature-out'
        exported = export_features(package_root,['p1'],None,None,out,F,V,E,B)
        outcome('Histories admitted despite a repeated event ID (EDA, features)', (0,0),
                (edi,exported['accounts']))
        write(package/'p.csv', [event(1,0,bet=9,win=0)])
        replace_file = os.replace

        def fail_on_combined(source, target):
            if Path(target).name == 'combined.csv':
                raise OSError('simulated failed rename')
            return replace_file(source, target)

        try:
            with patch('gambling_research.features.export.os.replace', side_effect=fail_on_combined):
                export_features(package_root,['p1'],None,None,out,F,V,E,B)
        except OSError as exc:
            assert str(exc) == 'simulated failed rename'
        else:
            raise AssertionError('Expected publication to fail')
        try:
            load_feature_set(out,'baseline')
        except ValueError as exc:
            current = 'baseline rejected by old manifest' if 'hash mismatch' in str(exc) else str(exc)
        else:
            current = 'prior baseline readable'
        outcome('Feature interruption during publication', 'prior baseline readable', current)
        clean_root = root/'eda-input'
        write(clean_root/'p.csv',[event(1,0,bet=1,win=0)])
        clean_data = load_dataset(clean_root)
        clean_validation = validate_dataset(clean_data,V)
        target = root/'eda-out'
        settings = replace(E,max_player_plots=0)
        write_eda(clean_data,clean_validation,settings,V,target,clean_root,snapshot(clean_root))
        provenance = (target/'provenance.json').read_bytes()
        financials = target/'tables'/'round_financials.csv'
        before = financials.read_bytes()
        with patch('gambling_research.eda.report.player_tables',side_effect=ValueError('simulated EDA failure')):
            try:
                write_eda(clean_data,clean_validation,settings,V,target,clean_root,snapshot(clean_root))
            except ValueError as exc:
                assert str(exc)=='simulated EDA failure'
            else:
                raise AssertionError('Expected EDA rerun to fail')
        outcome('EDA interruption after opening output tables', (True,True),
                ((target/'provenance.json').read_bytes()==provenance,financials.read_bytes()==before))



if __name__ == '__main__':
    main()
