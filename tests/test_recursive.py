import csv
import json
from decimal import Decimal
from pathlib import Path
import pytest
from gambling_research.loader import load_dataset
from gambling_research.config import ValidationConfig
from gambling_research.validation import validate_dataset
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.report import build_tables, snapshot, select_plot_files
from test_validation import event, write_history


def test_recursive_paths_and_missing_currency_are_not_invented(tmp_path):
    a,b=tmp_path/'a',tmp_path/'b'
    a.mkdir();b.mkdir()
    write_history(a,[event()],name='same.csv')
    write_history(b,[event(player_id='002',event_id='e2')],name='same.csv')
    ds=load_dataset(tmp_path)
    assert [f.source_id for f in ds.files]==['a/same.csv','b/same.csv']
    report=validate_dataset(ds)
    assert report['overall']['accounts_by_currency']=={'UNKNOWN':2}
    assert not report['metadata_issues']
    views,tables=build_tables(ds,report,EDAConfig(),ValidationConfig())
    assert len(views)==2
    assert all(r['currency']=='UNKNOWN' for r in tables['round_financials'])
    assert set(snapshot(tmp_path))=={'a/same.csv','b/same.csv'}


def test_manifests_and_currency_paths_are_scoped_to_owner(tmp_path):
    sub=tmp_path/'new';sub.mkdir()
    write_history(tmp_path,[event()])
    write_history(sub,[event(player_id='002',event_id='2')])
    (tmp_path/'manifest.json').write_text(json.dumps({'accounts':1,'events':1,'files':[{'file':'p.csv','events':1}]}))
    (tmp_path/'account_currency.csv').write_text('file,player_id,currency\np.csv,001,EUR\n')
    ds=load_dataset(tmp_path);report=validate_dataset(ds)
    assert not report['metadata_issues']
    assert report['manifest_total_checks']['.']=={'accounts':True,'events':True}
    byfile={r['file']:r for r in report['players']}
    assert byfile['p.csv']['currency']=='EUR'
    assert byfile['new/p.csv']['currency'] is None
    (sub/'account_currency.csv').write_text('file,player_id,currency\np.csv,002,BRL\n')
    report=validate_dataset(load_dataset(tmp_path))
    assert next(r for r in report['players'] if r['file']=='new/p.csv')['currency']=='BRL'


def test_local_metadata_error_does_not_block_other_cohorts(tmp_path):
    a,b=tmp_path/'a',tmp_path/'b';a.mkdir();b.mkdir()
    write_history(a,[event()]);write_history(b,[event(player_id='002',event_id='2')])
    (a/'account_currency.csv').write_text('file,player_id,currency\np.csv,001,EUR\np.csv,001,BRL\n')
    ds=load_dataset(tmp_path);r=validate_dataset(ds)
    views,tables=build_tables(ds,r,EDAConfig(),ValidationConfig())
    assert [v.file for v in views]==['b/p.csv']
    assert 'currency mapping' in tables['exclusions'][0]['reason']


def test_cross_folder_duplicates_are_detected(tmp_path):
    for name in ['a','b']:
        folder=tmp_path/name;folder.mkdir();write_history(folder,[event()])
    ds=load_dataset(tmp_path);r=validate_dataset(ds)
    assert r['overall']['duplicate_event_ids_across_dataset']=={'e1':2}
    assert r['overall']['players_in_multiple_files']=={'001':2}
    assert not build_tables(ds,r,EDAConfig(),ValidationConfig())[0]


def test_missing_bonus_amount_does_not_discard_valid_rounds(tmp_path):
    write_history(tmp_path,[event(),event(event_id='2',event_order='2',event_type='UpdateBonusBalance',bet_amount='',win_amount='',amount=''),event(event_id='3',event_order='3',event_type='UpdateBonusBalance',bet_amount='',win_amount='',amount='7')])
    ds=load_dataset(tmp_path);r=validate_dataset(ds)
    assert r['overall']['findings']['missing_or_invalid_UpdateBonusBalance_amount']==1
    views,tables=build_tables(ds,r,EDAConfig(),ValidationConfig())
    assert len(views)==1
    assert tables['round_financials'][0]['rounds']==1
    tx=tables['transactions'][0]
    assert tx['bonus_credit'] is None and tx['bonus_debit'] is None
    assert tx['bonus_credit_observed']==Decimal(7)
    assert tx['missing_bonus_amount_count']==1
    assert tables['exclusions'][0]['scope']=='bonus_flow_totals'


def test_hidden_files_ignored_symlinks_rejected(tmp_path):
    write_history(tmp_path,[event()])
    hidden=tmp_path/'.hidden';hidden.mkdir();(hidden/'bad.csv').write_text('bad')
    (tmp_path/'.~lock.p.csv#').write_text('locked')
    assert len(load_dataset(tmp_path).files)==1
    (tmp_path/'alias.csv').symlink_to(tmp_path/'p.csv')
    with pytest.raises(ValueError,match='Symlink'):
        load_dataset(tmp_path)


def test_streamed_eda_cli_nested_unknown_currency(tmp_path,monkeypatch):
    from gambling_research.cli import main
    raw=tmp_path/'raw';folder=raw/'nested';folder.mkdir(parents=True)
    write_history(folder,[event()])
    out=tmp_path/'reports'
    before=snapshot(raw)
    monkeypatch.setattr('sys.argv',['validate','all','--raw',str(raw),'--out',str(out)])
    main()
    p=json.loads((out/'eda/provenance.json').read_text())
    assert p['analyzed_histories']==1 and p['unknown_currency_histories']==1
    assert p['raw_input_sha256']==before==snapshot(raw)
    with (out/'eda/tables/round_financials.csv').open() as f:
        row=next(csv.DictReader(f))
    assert row['file']=='nested/p.csv' and row['currency']=='UNKNOWN'
    assert p['plotted_histories']==['nested/p.csv']


def test_streamed_tables_match_small_dataset_reference(tmp_path,monkeypatch):
    from gambling_research.cli import main
    from gambling_research.eda.report import serialize
    from datetime import datetime,date
    raw=tmp_path/'raw';a=raw/'a';b=raw/'b';a.mkdir(parents=True);b.mkdir()
    write_history(a,[event(),event(event_id='e2',event_order='2',funding_source='BONUS',bet_amount='3',win_amount='8'),event(event_id='e3',event_order='3',event_type='UpdateBonusBalance',bet_amount='',win_amount='',amount='')])
    write_history(b,[event(player_id='002',event_id='other')])
    config=tmp_path/'eda.toml';config.write_text('max_player_plots = 0\nreport_row_limit = 1\n')
    ds=load_dataset(raw);validation=validate_dataset(ds)
    _,reference=build_tables(ds,validation,EDAConfig(max_player_plots=0,report_row_limit=1),ValidationConfig())
    out=tmp_path/'reports'
    monkeypatch.setattr('sys.argv',['validate','all','--raw',str(raw),'--out',str(out),'--eda-config',str(config)])
    main()
    for name,expected in reference.items():
        with (out/'eda/tables'/f'{name}.csv').open() as handle:
            actual=list(csv.DictReader(handle))
        normalized=[{k: '' if v is None else serialize(v) if isinstance(v,(Decimal,date,datetime)) else str(v) for k,v in row.items()} for row in expected]
        assert actual==normalized,name
    p=json.loads((out/'eda/provenance.json').read_text())
    assert p['plotted_histories']==[]
    assert p['incomplete_bonus_histories']==1


def test_snapshot_change_after_validation_is_rejected(tmp_path):
    write_history(tmp_path,[event()])
    ds=load_dataset(tmp_path);r=validate_dataset(ds)
    write_history(tmp_path,[event(bet_amount='100')])
    with pytest.raises(ValueError,match='Input changed'):
        build_tables(ds,r,EDAConfig(),ValidationConfig())
