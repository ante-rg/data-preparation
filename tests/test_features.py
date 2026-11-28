import csv,json,hashlib
from dataclasses import replace
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
import pytest
from gambling_research.features.config import FeatureConfig
from gambling_research.features.cutoffs import load_cutoffs
from gambling_research.features.extraction import prepare_window,extract_groups,observation_id,WindowValidationError
from gambling_research.features.export import export_features,write_cutoff_template
from gambling_research.loader import load_file
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.behavioral.config import BehavioralConfig
from test_validation import event,write_history

VC=ValidationConfig();EC=EDAConfig();BC=BehavioralConfig(loss_to_deposit_mode='next_deposit')
FC=FeatureConfig(history_mode="explicit_cutoff",window_days=(7,),session_gap_minutes=(30,))
CUTOFF=datetime(2026,1,2,tzinfo=timezone.utc)


def package(raw,name,player,filename=None,rows=None,currency='EUR'):
    root=raw/name;folder=root/'csv/154';folder.mkdir(parents=True,exist_ok=True)
    filename=filename or player+'.csv'
    path=write_history(folder,rows or [event(player_id=player,event_id=f'e{player}',timestamp='2026-01-01T00:00:00Z')],name=filename)
    (root/'account_currency.csv').write_text(f'file,net_id,player_id,currency,currency_basis\ncsv/154/{filename},154,{player},{currency},SOURCE_ALL_EVENTS\n')
    (root/'README.md').write_text('Provider fixture; full coverage not independently proven.\n')
    return path


def cutoffs(path,rows):
    with path.open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['source_package','player_id','cutoff_utc']);w.writerows(rows)
    return load_cutoffs(path)


def export(raw,path,out,items):return export_features(raw,['p1','p2'],items,path,out,FC,VC,EC,BC)


def groups(path,cutoff=CUTOFF):
    return extract_groups(prepare_window(load_file(path),'001','EUR',cutoff,7,VC,EC),30,FC,BC,VC,EC)


def test_four_sets_share_merged_rows_and_exact_union(tmp_path):
    raw=tmp_path/'raw'
    package(raw,'p1','001',filename='001SE.csv',currency='CAD')
    package(raw,'p2','002',currency='EUR')
    path=tmp_path/'cutoffs.csv';items=cutoffs(path,[['p1','001',CUTOFF.isoformat()],['p2','002',CUTOFF.isoformat()]])
    out=tmp_path/'features';p=export(raw,path,out,items)
    assert p['observations']==2 and p['accounts']==2
    def read(name):
        with (out/f'{name}.csv').open() as f:return list(csv.DictReader(f))
    sets={name:read(name) for name in ['baseline','loss_deposit','win_response','combined','observation_index']}
    ids=[r['observation_id'] for r in sets['combined']]
    assert all([r['observation_id'] for r in rows]==ids for rows in sets.values())
    assert [r['currency'] for r in sets['observation_index']]==['CAD','EUR']
    assert [r['player_id'] for r in sets['observation_index']]==['001','002']
    for i in range(2):
        union={}
        for group in ['baseline','loss_deposit','win_response']:union.update(sets[group][i])
        assert union==sets['combined'][i]
        for k,v in sets['combined'][i].items():
            if k!='observation_id' and v:assert Decimal(v).is_finite()
    assert Decimal(sets['baseline'][0]['baseline__REAL_total_wagered'])==Decimal('2.10')
    assert sets['baseline'][0]['baseline__BONUS_mean_stake']==''
    assert not {'source_package','player_id','currency','file','self_excluded','label'}&sets['combined'][0].keys()
    dictionary=json.loads((out/'feature_dictionary.json').read_text())
    assert dictionary['identifier']['use_as_predictor'] is False
    assert all(v['role']=='predictor' and v['definition'] for v in dictionary['features'].values())
    definitions = dictionary['features']
    for field in ['deposit_amount', 'withdrawal_amount', 'bonus_credit', 'bonus_debit', 'free_round_bonus_credit']:
        assert definitions[f'baseline__account_{field}']['unit'] == 'native_account_currency'
    for field in ['deposit_count', 'withdrawal_count', 'missing_bonus_amount_count']:
        assert definitions[f'baseline__account_{field}']['unit'] == 'count'
    for name,digest in p['artifacts_sha256'].items():assert hashlib.sha256((out/name).read_bytes()).hexdigest()==digest


def test_future_invalid_money_ids_and_order_do_not_change_features(tmp_path):
    rows=[event(player_id='001',timestamp='2026-01-01T00:00:00Z',bet_amount='1',win_amount='10')]
    path=write_history(tmp_path,rows)
    before=groups(path)
    rows+=[event(player_id='other',event_id='e1',event_order='invalid',timestamp='2026-01-03T00:00:00Z',bet_amount='bad',win_amount='NaN',funding_source='BONUS')]
    write_history(tmp_path,rows)
    assert groups(path)==before
    assert before['win_response']['win_response__REAL_win_truncated']==1
    assert before['win_response']['win_response__REAL_win_mean_stake_change_complete'] is None


def test_future_rounds_cannot_complete_response_and_cutoff_is_exclusive(tmp_path):
    rows=[event(player_id='001',timestamp='2026-01-01T23:59:59Z',bet_amount='1',win_amount='10')]
    for i in range(10):rows.append(event(player_id='001',event_id=str(i),event_order=str(i+2),timestamp=f'2026-01-02T00:00:{i:02d}Z',bet_amount='100',win_amount='100'))
    path=write_history(tmp_path,rows);result=groups(path)
    assert result['baseline']['baseline__REAL_rounds']==1
    assert result['win_response']['win_response__REAL_win_complete']==0
    assert result['win_response']['win_response__REAL_win_zero_followup']==1


def test_left_boundary_inclusive_and_empty_observation_retained(tmp_path):
    rows=[event(player_id='001',timestamp='2025-12-25T23:59:59Z'),event(player_id='001',event_id='2',event_order='2',timestamp='2025-12-26T00:00:00Z')]
    result=groups(write_history(tmp_path,rows))
    assert result['baseline']['baseline__REAL_rounds']==1
    future=write_history(tmp_path,[event(player_id='001',timestamp='2026-01-03T00:00:00Z')])
    result=groups(future)
    assert result['baseline']['baseline__account_sessions']==0
    assert result['baseline']['baseline__REAL_rounds']==0
    assert result['baseline']['baseline__REAL_mean_stake'] is None
    assert result['loss_deposit']['loss_deposit__REAL_loss_runs']==0


def test_malformed_time_blocks_safe_window_assignment(tmp_path):
    path=write_history(tmp_path,[event(player_id='001',timestamp='bad')])
    with pytest.raises(WindowValidationError,match='timestamps'):groups(path)


def test_cutoff_table_duplicate_timezone_and_unfilled_errors(tmp_path):
    p=tmp_path/'cutoffs.csv'
    with pytest.raises(ValueError,match='missing'):cutoffs(p,[['p1','001','']])
    with pytest.raises(ValueError,match='timezone'):cutoffs(p,[['p1','001','2026-01-02']])
    with pytest.raises(ValueError,match='Duplicate'):cutoffs(p,[['p1','001','2026-01-02T00:00:00Z'],['p1','001','2026-01-02T02:00:00+02:00']])


def test_no_filename_label_or_future_target_feature(tmp_path):
    raw=tmp_path/'raw';path=package(raw,'p1','001',filename='001.csv')
    before=groups(path)
    renamed=path.with_name('001SE.csv');path.rename(renamed)
    assert groups(renamed)==before
    assert observation_id('p1','001',CUTOFF,7,30)==observation_id('p1','001',CUTOFF,7,30.0)


def test_template_has_no_guessed_cutoffs_and_does_not_overwrite(tmp_path):
    raw=tmp_path/'raw';package(raw,'p1','001');package(raw,'p2','002')
    target=tmp_path/'cutoffs.csv'
    assert write_cutoff_template(raw,['p1','p2'],target)==2
    with target.open() as f:rows=list(csv.DictReader(f))
    assert all(r['cutoff_utc']=='' for r in rows)
    with pytest.raises(ValueError,match='overwrite'):write_cutoff_template(raw,['p1','p2'],target)


def test_failed_window_does_not_replace_existing_bundle(tmp_path):
    raw=tmp_path/'raw';path=package(raw,'p1','001');package(raw,'p2','002')
    cp=tmp_path/'cutoffs.csv';items=cutoffs(cp,[['p1','001',CUTOFF.isoformat()],['p2','002',CUTOFF.isoformat()]])
    out=tmp_path/'features';result=export(raw,cp,out,items)
    names=[*result['artifacts_sha256'],'provenance.json']
    before={name:(out/name).read_bytes() for name in names}
    rows=[event(player_id='001',timestamp='2026-01-01T00:00:00Z',bet_amount='bad')]
    write_history(path.parent,rows,name=path.name)
    with pytest.raises(WindowValidationError):export(raw,cp,out,items)
    assert before=={name:(out/name).read_bytes() for name in names}


def test_feature_cli_requires_explicit_cutoffs(tmp_path,monkeypatch):
    from gambling_research.features.cli import main
    monkeypatch.setattr('sys.argv',['features','--mode','explicit_cutoff','--out',str(tmp_path/'out')])
    with pytest.raises(SystemExit) as exc:main()
    assert exc.value.code==2 and not (tmp_path/'out').exists()


def test_verified_reader_separates_metadata_and_detects_tampering(tmp_path):
    from gambling_research.features.io import load_feature_set
    raw=tmp_path/'raw';package(raw,'p1','001');package(raw,'p2','002')
    cp=tmp_path/'cutoffs.csv';items=cutoffs(cp,[['p1','001',CUTOFF.isoformat()],['p2','002',CUTOFF.isoformat()]])
    out=tmp_path/'features';export(raw,cp,out,items)
    X,metadata=load_feature_set(out)
    assert len(X)==len(metadata)==2
    assert 'observation_id' not in X and 'source_package' not in X and 'player_id' not in X
    assert metadata.player_id.tolist()==['001','002']
    with (out/'combined.csv').open('a') as f:f.write('\n')
    with pytest.raises(ValueError,match='hash mismatch'):load_feature_set(out)


def test_all_exported_matrices_are_invariant_to_future_target_and_invalid_amounts(tmp_path):
    raw=tmp_path/'raw';path=package(raw,'p1','001');package(raw,'p2','002')
    cp=tmp_path/'cutoffs.csv';items=cutoffs(cp,[['p1','001',CUTOFF.isoformat()],['p2','002',CUTOFF.isoformat()]])
    out=tmp_path/'features';first=export(raw,cp,out,items)
    old={name:(out/(name+'.csv')).read_bytes() for name in ['baseline','loss_deposit','win_response','combined','observation_index']}
    rows=[event(player_id='001',timestamp='2026-01-01T00:00:00Z'),event(player_id='other',event_id='e1',event_order='bad',timestamp='2026-01-02T00:00:00Z',event_type='selfexclusevOn',bet_amount='bad',win_amount='NaN')]
    write_history(path.parent,rows,name=path.name)
    second=export(raw,cp,out,items)
    assert first['raw_input_sha256']!=second['raw_input_sha256']
    assert old=={name:(out/(name+'.csv')).read_bytes() for name in old}


def test_full_history_includes_entire_period_and_last_timestamp(tmp_path):
    from gambling_research.features.extraction import prepare_history
    raw=tmp_path/'raw'
    rows=[event(player_id='001',timestamp='2024-01-01T00:00:00Z',bet_amount='1',win_amount='0'),
        event(player_id='001',event_id='2',event_order='2',timestamp='2026-11-23T12:00:00Z',funding_source='BONUS',bet_amount='5',win_amount='10'),
        event(player_id='001',event_id='3',event_order='3',timestamp='2026-11-23T12:00:00Z',bet_amount='2',win_amount='0')]
    path=package(raw,'p1','001',filename='001SE.csv',rows=rows)
    v=prepare_history(load_file(path),'001','EUR',VC,EC)
    assert len(v.events)==len(v.rounds)==3
    result=extract_groups(v,30,FeatureConfig(),BC,VC,EC)
    assert result['baseline']['baseline__REAL_rounds']==2
    assert result['baseline']['baseline__BONUS_rounds']==1
    assert result['baseline']['baseline__REAL_total_wagered']==Decimal(3)
    assert result['baseline']['baseline__BONUS_total_winnings']==Decimal(10)


def test_full_history_exports_merged_rows_without_cutoffs_or_windows(tmp_path):
    from gambling_research.features.io import load_feature_set
    raw=tmp_path/'raw';package(raw,'p1','001');package(raw,'p2','002')
    out=tmp_path/'features'
    config=FeatureConfig(window_days=(1,),session_gap_minutes=(15,30,60))
    p=export_features(raw,['p1','p2'],None,None,out,config,VC,EC,BC)
    X,metadata=load_feature_set(out)
    assert len(X)==6 and p['accounts']==2 and p['observations_by_package']=={'p1':3,'p2':3}
    assert p['history_mode']=='full_history' and p['cutoff_file_sha256'] is None and p['cutoff_source'] is None
    assert metadata.history_mode.tolist()==['full_history']*6
    assert metadata.cutoff_utc.isna().all() and metadata.window_days.isna().all()
    assert metadata.window_start_inclusive_utc.isna().all() and metadata.window_end_exclusive_utc.isna().all()
    assert metadata.observed_start_utc.notna().all() and metadata.observed_end_utc.notna().all()
    assert set(metadata.session_gap_minutes)=={'15','30','60'}
    for name in ['baseline','loss_deposit','win_response','combined']:
        with (out/f'{name}.csv').open() as f:rows=list(csv.DictReader(f))
        assert [r['observation_id'] for r in rows]==metadata.observation_id.tolist()
    assert 'not prospective prediction snapshots' in (out/'README.md').read_text()


def test_full_history_cli_needs_no_cutoff_input(tmp_path,monkeypatch):
    from gambling_research.features.cli import main
    raw=tmp_path/'raw';package(raw,'p1','001');package(raw,'p2','002')
    out=tmp_path/'features'
    monkeypatch.setattr('sys.argv',['features','--raw-root',str(raw),'--out',str(out)])
    main()
    p=json.loads((out/'provenance.json').read_text())
    assert p['history_mode']=='full_history' and p['observations']==6


def test_full_history_rejects_invalid_last_record_and_mixed_cutoff_options(tmp_path):
    from gambling_research.features.extraction import prepare_history
    path=write_history(tmp_path,[event(player_id='001',timestamp='2026-01-01T00:00:00Z'),event(player_id='001',event_id='2',event_order='2',timestamp='2026-11-23T00:00:00Z',bet_amount='bad')])
    with pytest.raises(WindowValidationError):prepare_history(load_file(path),'001','EUR',VC,EC)
    raw=tmp_path/'raw';package(raw,'p1','001');package(raw,'p2','002')
    with pytest.raises(ValueError,match='Cutoffs do not apply'):
        export_features(raw,['p1','p2'],None,tmp_path/'unused.csv',tmp_path/'out',FeatureConfig(),VC,EC,BC)


def test_full_history_mode_configuration_loading():
    assert FeatureConfig.load(Path('config/features.toml')).history_mode=='full_history'
    with pytest.raises(ValueError,match='history_mode'):FeatureConfig(history_mode='invented')


def test_cross_package_reused_event_id_rejects_export(tmp_path):
    raw = tmp_path / 'raw'
    package(raw, 'p1', '001', rows=[event(player_id='001', event_id='shared')])
    package(raw, 'p2', '002', rows=[event(player_id='002', event_id='shared')])
    out = tmp_path / 'features'
    with pytest.raises(ValueError, match='Duplicate event_id'):
        export_features(raw, ['p1', 'p2'], None, None, out, FeatureConfig(), VC, EC, BC)
    assert not (out / 'provenance.json').exists()


def test_cross_package_repeated_account_rejects_export(tmp_path):
    raw = tmp_path / 'raw'
    package(raw, 'p1', '001', rows=[event(player_id='001', event_id='first')])
    package(raw, 'p2', '001', rows=[event(player_id='001', event_id='second')])
    with pytest.raises(ValueError, match='appears in multiple histories'):
        export_features(raw, ['p1', 'p2'], None, None, tmp_path / 'features', FeatureConfig(), VC, EC, BC)


def test_cutoff_identity_checks_only_admitted_rows_and_deduplicates_overlapping_windows(tmp_path):
    raw = tmp_path / 'raw'
    package(raw, 'p1', '001', rows=[
        event(player_id='001', event_id='first', timestamp='2026-01-01T00:00:00Z'),
        event(player_id='001', event_id='shared', event_order='2', timestamp='2026-01-02T00:00:00Z'),
    ])
    package(raw, 'p2', '002', rows=[
        event(player_id='002', event_id='shared', timestamp='2026-01-01T00:00:00Z'),
    ])
    config = replace(FC, window_days=(1, 7))
    out = tmp_path / 'features'
    path = tmp_path / 'cutoffs.csv'
    items = cutoffs(path, [['p1', '001', CUTOFF.isoformat()], ['p2', '002', CUTOFF.isoformat()]])
    params = (raw, ['p1', 'p2'], items, path, out, config, VC, EC, BC)
    first = export_features(*params)
    assert first['observations'] == 4
    old_manifest = (out / 'provenance.json').read_bytes()
    items = cutoffs(path, [['p1', '001', '2026-01-03T00:00:00Z'], ['p2', '002', CUTOFF.isoformat()]])
    with pytest.raises(ValueError, match='Duplicate event_id'):
        export_features(raw, ['p1', 'p2'], items, path, out, config, VC, EC, BC)
    assert (out / 'provenance.json').read_bytes() == old_manifest


def test_pointer_switch_failure_preserves_prior_feature_generation(tmp_path, monkeypatch):
    from gambling_research.features import publication
    from gambling_research.features.io import load_feature_set

    raw = tmp_path / 'raw'
    source = package(raw, 'p1', '001')
    out = tmp_path / 'features'
    parameters = (raw, ['p1'], None, None, out, FeatureConfig(), VC, EC, BC)
    first = export_features(*parameters)
    before = publication.feature_bundle_directory(out)
    write_history(source.parent, [event(player_id='001', bet_amount='12.50')], name=source.name)
    real_replace = publication.os.replace

    def fail_pointer_switch(origin, destination):
        if destination == out / publication.CURRENT:
            raise OSError('synthetic pointer switch failure')
        return real_replace(origin, destination)

    with monkeypatch.context() as injected:
        injected.setattr(publication.os, 'replace', fail_pointer_switch)
        with pytest.raises(OSError, match='synthetic pointer switch failure'):
            export_features(*parameters)
    assert publication.feature_bundle_directory(out) == before
    assert list((out / publication.GENERATIONS).iterdir()) == [before]
    for name, digest in first['artifacts_sha256'].items():
        assert publication.file_sha256(out / name) == digest
    old, _ = load_feature_set(out)
    assert old['baseline__REAL_total_wagered'].tolist() == [2.1, 2.1, 2.1]
    export_features(*parameters)
    new, _ = load_feature_set(out)
    assert new['baseline__REAL_total_wagered'].tolist() == [12.5, 12.5, 12.5]


def test_reader_pins_legacy_and_pointer_generations(tmp_path, monkeypatch):
    from gambling_research.features import io, publication

    raw = tmp_path / 'raw'
    source = package(raw, 'p1', '001')
    original = tmp_path / 'original'
    first = export_features(raw, ['p1'], None, None, original, FeatureConfig(), VC, EC, BC)
    flat = tmp_path / 'flat'
    flat.mkdir()
    for name in [*first['artifacts_sha256'], 'provenance.json']:
        (flat / name).write_bytes((original / name).read_bytes())
    before, _ = io.load_feature_set(flat)
    assert before['baseline__REAL_total_wagered'].tolist() == [2.1, 2.1, 2.1]
    params = (raw, ['p1'], None, None, flat, FeatureConfig(), VC, EC, BC)
    write_history(source.parent, [event(player_id='001', bet_amount='5')], name=source.name)
    verify = io._verified
    legacy_calls = []

    def migrate_during_read(directory, *args):
        if not legacy_calls:
            export_features(*params)
        legacy_calls.append(directory)
        return verify(directory, *args)

    with monkeypatch.context() as injected:
        injected.setattr(io, '_verified', migrate_during_read)
        migrated, _ = io.load_feature_set(flat)
    assert legacy_calls[0] == flat
    assert migrated['baseline__REAL_total_wagered'].tolist() == [5, 5, 5]
    prior = publication.feature_bundle_directory(flat)
    assert len(list((flat / publication.GENERATIONS).iterdir())) == 2
    write_history(source.parent, [event(player_id='001', bet_amount='7')], name=source.name)
    pinned_directories = set()

    def publish_during_read(directory, *args):
        if not pinned_directories:
            export_features(*params)
        pinned_directories.add(directory)
        return verify(directory, *args)

    with monkeypatch.context() as injected:
        injected.setattr(io, '_verified', publish_during_read)
        during, _ = io.load_feature_set(flat)
    assert pinned_directories == {prior}
    assert during.equals(migrated)
    after, _ = io.load_feature_set(flat)
    assert after['baseline__REAL_total_wagered'].tolist() == [7, 7, 7]


def test_time_series_cli_exports_aligned_exact_union_and_separate_coverage(tmp_path, monkeypatch):
    from gambling_research.features.cli import main
    from gambling_research.features.io import load_feature_set, load_time_series_coverage

    pytest.importorskip('pycatch22')
    raw = tmp_path / 'raw'
    rows = [
        event(player_id='001', event_id=f'a{i}', event_order=str(i),
              timestamp=f'2026-01-01T00:00:{i:02d}Z', bet_amount=str(1 if i % 2 else 3), win_amount='0')
        for i in range(1, 25)
    ]
    package(raw, 'p1', '001', rows=rows)
    package(raw, 'p2', '002')
    old = tmp_path / 'without_time_series'
    export_features(raw, ['p1', 'p2'], None, None, old, FeatureConfig(), VC, EC, BC)
    config = tmp_path / 'features.toml'
    config.write_text('session_gap_minutes = [15, 30, 60]\n')
    out = tmp_path / 'features'
    monkeypatch.setattr('sys.argv', ['features', '--raw-root', str(raw), '--out', str(out),
                                    '--feature-config', str(config), '--time-series', '--catch22-min-length', '24'])
    main()
    series, index = load_feature_set(out, 'time_series')
    all_features, all_index = load_feature_set(out)
    coverage = load_time_series_coverage(out)
    assert series.shape == (6, 330)
    assert all_features.shape == (6, 513)
    assert index.equals(all_index)
    assert coverage.observation_id.equals(index.observation_id)
    assert set(coverage.columns).isdisjoint(all_features.columns)
    # The two equally frequent extreme bins are symmetric after z-scoring.
    assert series['time_series__REAL_stake__DN_HistogramMode_5__median'].iloc[:3].tolist() == pytest.approx([0, 0, 0], abs=1e-6)
    assert series.iloc[3:].isna().all().all()
    for name in ['baseline', 'loss_deposit', 'win_response', 'observation_index']:
        assert (out / f'{name}.csv').read_bytes() == (old / f'{name}.csv').read_bytes()
    assert all_features[series.columns].equals(series)
    manifest = json.loads((out / 'provenance.json').read_text())
    assert manifest['feature_counts']['time_series'] == 330 and 'time_series' in manifest
    assert {'python', 'pandas', 'numpy'} <= set(manifest['runtime_versions'])
    assert 'time_series_coverage.csv' in manifest['artifacts_sha256']
    export_features(raw, ['p1', 'p2'], None, None, out, FeatureConfig(), VC, EC, BC)
    assert not list(out.glob('time_series*.csv'))
    with pytest.raises(ValueError, match='unavailable'):
        load_feature_set(out, 'time_series')


@pytest.mark.parametrize('validation,eda', [
    (replace(VC, known_event_types=tuple(name for name in VC.known_event_types if name != 'selfexclusevOn')), EC),
    (VC, replace(EC, additional_continuity_break_types=('selfexclusevOn',))),
])
def test_time_series_rejects_status_as_barrier_even_when_no_status_events(tmp_path, validation, eda):
    raw = tmp_path / 'raw'
    package(raw, 'p1', '001')
    out = tmp_path / 'features'
    with pytest.raises(ValueError, match='Catch22 requires recognizing selfexclusevOn'):
        export_features(raw, ['p1'], None, None, out, replace(FeatureConfig(), time_series_enabled=True), validation, eda, BC)
    assert not out.exists()
