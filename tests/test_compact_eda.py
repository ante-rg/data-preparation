from datetime import datetime,timezone,timedelta
from pathlib import Path
import csv
import json
import pytest
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.report import build_tables
from gambling_research.loader import load_dataset
from gambling_research.validation import validate_dataset
from gambling_research.config import ValidationConfig
from test_validation import event,write_history
from test_eda import dataset,rounds_at


def analyze(ds, config=EDAConfig()):
    return build_tables(ds,validate_dataset(ds),config,ValidationConfig())[1]


def test_compact_gap_statistics_and_optional_details(tmp_path):
    _,ds=dataset(tmp_path,rounds_at([0,10,40]))
    compact=analyze(ds)
    assert 'round_intervals' not in compact and 'deposit_intervals' not in compact
    gap=next(r for r in compact['gap_summary'] if r['interval_type']=='round')
    assert gap['included_pairs']==gap['candidate_pairs']==2
    assert gap['median_seconds']==1200
    assert gap['p95_seconds']==pytest.approx(1740)
    assert gap['min_seconds']==600 and gap['max_seconds']==1800
    detail=analyze(ds,EDAConfig(export_event_intervals=True))
    assert [r['gap_seconds'] for r in detail['round_intervals']]==[600,1800]
    assert compact['gap_summary']==detail['gap_summary']


def test_gap_barriers_singletons_and_simultaneous_events(tmp_path):
    raw,ds=dataset(tmp_path,rounds_at([0,0,10]))
    rows=rounds_at([0,0,10]);rows[2]['event_order']='5';write_history(raw,rows)
    tables=analyze(load_dataset(raw))
    gap=tables['gap_summary'][0]
    assert gap['candidate_pairs']==2 and gap['included_pairs']==1
    assert gap['excluded_continuity_pairs']==1
    assert gap['zero_gap_pairs']==1 and gap['median_seconds']==0
    deposit=tables['gap_summary'][1]
    assert deposit['included_pairs']==0 and deposit['median_seconds'] is None
    write_history(raw,[event()]);gap=analyze(load_dataset(raw))['gap_summary'][0]
    assert gap['included_pairs']==0 and gap['max_seconds'] is None


def test_right_closed_windows_include_anchor_ties_exclude_left_boundary(tmp_path):
    anchor=datetime(2026,10,31,tzinfo=timezone.utc)
    times=[anchor-timedelta(days=30),anchor-timedelta(days=14),anchor-timedelta(days=7),anchor,anchor]
    rows=[event(event_id=str(i),event_order=str(i+1),timestamp=t.isoformat()) for i,t in enumerate(times)]
    rows[-1].update(event_type='selfexclusevOn',bet_amount='',win_amount='')
    _,ds=dataset(tmp_path,rows)
    tables=analyze(ds)
    windows={r['window_days']:r for r in tables['window_coverage']}
    assert [windows[d]['eligible_rounds'] for d in [7,14,30]]==[1,2,3]
    assert windows[7]['observed_events']==2
    assert windows[7]['anchor_event_types']=='ROUND;selfexclusevOn'
    assert all(r['coverage_status']=='unverified' for r in windows.values())
    assert all(r['history_span_reaches_window_start'] for r in windows.values())
    assert sum(r['rounds'] for r in tables['window_financials'] if r['window_days']==7)==1


def test_late_nonround_anchor_does_not_imply_recent_play(tmp_path):
    rows=[event(timestamp='2026-01-01T00:00:00Z'),event(event_id='2',event_order='2',timestamp='2026-10-31T00:00:00Z',event_type='selfexclusevOn',bet_amount='',win_amount='')]
    _,ds=dataset(tmp_path,rows)
    tables=analyze(ds)
    assert all(r['eligible_rounds']==0 for r in tables['window_coverage'])
    assert all(r['anchor_event_types']=='selfexclusevOn' for r in tables['window_coverage'])
    assert not tables['window_financials']


def test_short_recorded_span_is_not_complete_window(tmp_path):
    _,ds=dataset(tmp_path,[event()])
    tables=analyze(ds)
    assert all(not r['history_span_reaches_window_start'] for r in tables['window_coverage'])
    assert all(r['coverage_status']=='unverified' for r in tables['window_coverage'])
    assert EDAConfig().primary_session_gap_minutes is None


@pytest.mark.parametrize('kwargs',[{'export_event_intervals':'false'},{'descriptive_window_days':(0,)},{'descriptive_window_days':(7,7)},{'descriptive_window_days':(True,)}])
def test_invalid_compact_configuration(kwargs):
    with pytest.raises(ValueError): EDAConfig(**kwargs)


def test_stale_detail_files_not_linked_or_claimed_by_compact_run(tmp_path,monkeypatch):
    from gambling_research.cli import main
    raw,_=dataset(tmp_path,rounds_at([0,10]))
    out=tmp_path/'reports';tables=out/'eda/tables';tables.mkdir(parents=True)
    stale=tables/'round_intervals.csv';stale.write_text('old detail export\n')
    config=tmp_path/'eda.toml';config.write_text('max_player_plots=0\n')
    monkeypatch.setattr('sys.argv',['validate','all','--raw',str(raw),'--out',str(out),'--eda-config',str(config)])
    main()
    assert stale.read_text()=='old detail export\n'
    p=json.loads((out/'eda/provenance.json').read_text())
    assert not p['detail_exports_enabled']
    assert 'tables/round_intervals.csv' not in p['artifacts']
    summary=(out/'eda/summary.md').read_text()
    assert '(tables/round_intervals.csv)' not in summary
    assert not (tables/'deposit_intervals.csv').exists()
    assert (tables/'gap_summary.csv').exists()
