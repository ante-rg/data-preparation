"""Provider-v4 layout and accounting safeguards, using synthetic fixtures."""
from pathlib import Path
from decimal import Decimal
import pytest
from gambling_research.config import ValidationConfig
from gambling_research.loader import load_dataset
from gambling_research.validation import validate_dataset
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.report import build_tables
from test_validation import event,write_history


def package(tmp_path):
    root=tmp_path/'p1';folder=root/'csv'/'154';folder.mkdir(parents=True)
    write_history(folder,[event(player_id='123')],name='123SE.csv')
    (root/'account_currency.csv').write_text('file,net_id,player_id,currency,currency_basis\ncsv/154/123SE.csv,154,123,CAD,SOURCE_ALL_EVENTS\n')
    (root/'README.md').write_text('# v4 provider notes\nBalances can alternate across wallets.\n')
    return root


def test_v4_parent_currency_map_se_filename_and_readme(tmp_path):
    root=package(tmp_path)
    ds=load_dataset(tmp_path)
    report=validate_dataset(ds)
    assert len(ds.files)==1
    assert ds.files[0].source_id=='p1/csv/154/123SE.csv'
    assert ds.currencies[0]['file']=='p1/csv/154/123SE.csv'
    assert report['source_readmes']['p1/README.md'].startswith('# v4')
    row=report['players'][0]
    assert row['currency']=='CAD' and row['currency_basis']=='SOURCE_ALL_EVENTS'
    assert row['source_net_id']=='154'
    assert not row['metadata_issues']
    assert 'label' not in row and 'self_excluded' not in row
    views,tables=build_tables(ds,report,EDAConfig(),ValidationConfig())
    assert tables['round_financials'][0]['currency']=='CAD'
    assert 'self_excluded' not in tables['round_financials'][0]


def test_net_id_mismatch_blocks_only_affected_file(tmp_path):
    root=package(tmp_path)
    path=root/'account_currency.csv'
    path.write_text(path.read_text().replace(',154,123,',',999,123,'))
    ds=load_dataset(root);report=validate_dataset(ds)
    assert 'net_id disagrees' in report['players'][0]['metadata_issues'][0]
    assert not build_tables(ds,report,EDAConfig(),ValidationConfig())[0]


def test_v4_reservations_separate_from_completed_withdrawals(tmp_path):
    root=package(tmp_path);folder=root/'csv/154'
    rows=[event(player_id='123'),event(player_id='123',event_id='reserve',event_order='2',event_type='WithdrawalReserved',amount='-12',bet_amount='',win_amount=''),event(player_id='123',event_id='cancel',event_order='3',event_type='WithdrawalCancelled',amount='12',bet_amount='',win_amount=''),event(player_id='123',event_id='out',event_order='4',event_type='DepositWithdraw',amount='-5',bet_amount='',win_amount='')]
    write_history(folder,rows,name='123SE.csv')
    config=ValidationConfig.load(Path('config/validation_v4.toml'))
    ds=load_dataset(root);report=validate_dataset(ds,config)
    assert not any(f['severity']=='error' for f in report['players'][0]['findings'])
    views,tables=build_tables(ds,report,EDAConfig.load(Path('config/eda_v4.toml')),config)
    tx=tables['transactions'][0]
    assert tx['withdrawal_count']==1 and tx['withdrawal_amount']==Decimal(5)
    assert tx['deposit_count']==0
    assert tx['withdrawal_reserved_count']==tx['withdrawal_cancelled_count']==1
    assert tx['withdrawal_reserved_amount']==tx['withdrawal_cancelled_amount']==Decimal(12)


def test_v4_invalid_reserve_sign_reported(tmp_path):
    root=package(tmp_path)
    write_history(root/'csv/154',[event(player_id='123',event_type='WithdrawalReserved',amount='5',bet_amount='',win_amount='')],name='123SE.csv')
    report=validate_dataset(load_dataset(root),ValidationConfig.load(Path('config/validation_v4.toml')))
    assert 'invalid_sign_WithdrawalReserved' in {f['code'] for f in report['players'][0]['findings']}


def test_recognized_reconciliation_still_breaks_continuity(tmp_path):
    root=package(tmp_path)
    rows=[event(player_id='123'),event(player_id='123',event_id='recon',event_order='2',event_type='balance_reconciliation',amount='5',bet_amount='',win_amount=''),event(player_id='123',event_id='next',event_order='3')]
    write_history(root/'csv/154',rows,name='123SE.csv')
    config=ValidationConfig.load(Path('config/validation_v4.toml'))
    ds=load_dataset(root);report=validate_dataset(ds,config)
    assert 'unknown_event_type' not in report['overall']['findings']
    _,tables=build_tables(ds,report,EDAConfig.load(Path('config/eda_v4.toml')),config)
    assert all(r['sessions']==2 for r in tables['session_sensitivity'])
    assert tables['transactions'][0]['deposit_count']==0


def test_duplicate_headers_are_excluded_without_eda_crash(tmp_path):
    (tmp_path/'broken.csv').write_text('event_id,event_id\na,a\n')
    ds=load_dataset(tmp_path);report=validate_dataset(ds)
    assert not build_tables(ds,report,EDAConfig(),ValidationConfig())[0]
