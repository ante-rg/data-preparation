from dataclasses import replace
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
import json,csv
import pytest
from gambling_research.behavioral.config import BehavioralConfig
from gambling_research.behavioral.analysis import analyze_context,behavioral_tables
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.coverage import prepare
from gambling_research.loader import load_dataset
from gambling_research.validation import validate_dataset
from test_validation import event,write_history

CFG=BehavioralConfig(loss_to_deposit_mode='next_deposit')


def view(tmp_path,rows,eda=EDAConfig()):
    write_history(tmp_path,rows)
    ds=load_dataset(tmp_path);r=validate_dataset(ds)
    views,_,_=prepare(ds,r,eda,ValidationConfig())
    assert len(views)==1
    return views[0]


def sequence(spec):
    base=datetime(2026,1,1,tzinfo=timezone.utc)
    rows=[]
    for i,changes in enumerate(spec):
        changes=dict(changes)
        seconds=changes.pop('seconds',i)
        rows.append(event(event_id=f'e{i}',event_order=str(i+1),timestamp=(base+timedelta(seconds=seconds)).isoformat(),**changes))
    return rows


def funding(rows,name='REAL'):return next(r for r in rows if r['funding_source']==name)


def test_loss_runs_deposit_funding_nonloss_and_ambiguity_resets(tmp_path):
    rows=sequence([{}, {},dict(event_type='DepositWithdraw',amount='5',bet_amount='',win_amount=''),{},dict(win_amount='2.10'),dict(funding_source='BONUS'),{},dict(event_type='mystery',bet_amount='',win_amount=''),{}])
    result,cases=analyze_context(view(tmp_path,rows),30,CFG)
    real=funding(result);bonus=funding(result,'BONUS')
    assert real['loss_runs']==4 and real['max_observed_loss_run']==2
    assert real['losing_rounds']==5 and bonus['loss_runs']==1
    assert real['loss_deposit_links']==1 and real['continued_play_same_session']==1
    assert real['left_censored_loss_runs']==real['right_censored_loss_runs']==1
    assert real['observed_run_losses']==Decimal('10.50')


def test_deposit_link_can_span_days_but_not_be_same_session_cycle(tmp_path):
    rows=sequence([{},dict(seconds=2*86400,event_type='DepositWithdraw',amount='5',bet_amount='',win_amount=''),dict(seconds=2*86400+10)])
    result,_=analyze_context(view(tmp_path,rows),30,CFG)
    real=funding(result)
    assert real['loss_deposit_links']==real['loss_deposit_links_beyond_gap']==1
    assert real['mean_loss_to_deposit_seconds']==2*86400
    assert real['continued_play_same_session']==0
    limited,_=analyze_context(view(tmp_path,rows),30,replace(CFG,loss_to_deposit_mode='session_gap'))
    assert funding(limited)['loss_deposit_links']==0


def test_ambiguous_event_before_deposit_breaks_link(tmp_path):
    rows=sequence([{},dict(event_type='GameAction:bet',bet_amount='',win_amount=''),dict(event_type='DepositWithdraw',amount='10',bet_amount='',win_amount='')])
    result,_=analyze_context(view(tmp_path,rows),30,CFG)
    assert funding(result)['loss_deposit_links']==0


def test_complete_and_zero_followup_win_responses_are_separate(tmp_path):
    rows=sequence([dict(bet_amount='1',win_amount='10')]+[dict(bet_amount='2',win_amount='2') for _ in range(10)]+[dict(bet_amount='1',win_amount='10')])
    result,_=analyze_context(view(tmp_path,rows),30,CFG)
    real=funding(result)
    assert real['win_triggers']==2 and real['win_complete']==real['win_truncated']==1
    assert real['win_zero_followup']==1
    assert real['win_mean_stake_change_complete']==1
    assert real['win_mean_stake_change_truncated'] is None
    assert real['win_prepost_pairs']==0


def test_response_does_not_skip_funding_switch_and_resume(tmp_path):
    rows=sequence([dict(bet_amount='1',win_amount='10'),dict(funding_source='BONUS',win_amount='2.10')]+[dict(win_amount='2.10') for _ in range(12)])
    result,_=analyze_context(view(tmp_path,rows),30,CFG)
    real=funding(result)
    assert real['win_truncated']==real['win_zero_followup']==1
    assert real['win_complete']==0


def test_response_session_thresholds_share_eda_semantics(tmp_path):
    rows=sequence([dict(bet_amount='1',win_amount='10')]+[dict(seconds=31*60+i,win_amount='2.10') for i in range(10)])
    v=view(tmp_path,rows)
    thirty,_=analyze_context(v,30,CFG);sixty,_=analyze_context(v,60,CFG)
    assert funding(thirty)['win_zero_followup']==1
    assert funding(sixty)['win_complete']==1


def test_zero_stakes_and_simultaneous_rounds_have_no_infinite_rates(tmp_path):
    rows=sequence([dict(seconds=0,bet_amount='0',win_amount='100')]+[dict(seconds=0,bet_amount='1',win_amount='1') for _ in range(10)]+[dict(seconds=0,bet_amount='1',win_amount='10')]+[dict(seconds=0,bet_amount='2',win_amount='2') for _ in range(10)])
    result,_=analyze_context(view(tmp_path,rows),30,CFG)
    real=funding(result)
    assert real['zero_stake_rounds']==1 and real['win_triggers']==1
    assert real['win_intensity_pairs']==0 and real['win_mean_prepost_intensity_change'] is None
    assert real['win_prepost_pairs']==1


def test_bounded_windows_and_future_events_with_explicit_cutoff(tmp_path):
    rows=sequence([dict(bet_amount='1',win_amount='10')]+[dict(bet_amount='2',win_amount='2') for _ in range(10)])
    config=EDAConfig(observation_end='2026-01-01T00:00:11Z')
    v=view(tmp_path,rows,config)
    before=behavioral_tables(v,config,CFG)
    extra=sequence([dict(seconds=100,bet_amount='500',win_amount='500')])[0]|dict(event_id='future',event_order='12')
    after=behavioral_tables(view(tmp_path,rows+[extra],config),config,CFG)
    assert before==after
    # No response is allowed to use source events outside a trailing window.
    clipped=replace(v,events=v.events.iloc[:5],rounds=v.rounds.iloc[:5])
    result,_=analyze_context(clipped,30,CFG)
    assert funding(result)['win_complete']==0
    assert funding(result)['win_truncated']==1


def test_behavioral_cli_exports_compact_and_bounded_examples(tmp_path,monkeypatch):
    from gambling_research.cli import main
    raw=tmp_path/'raw';raw.mkdir()
    write_history(raw,sequence([dict(bet_amount='1',win_amount='10')]+[dict(win_amount='2.10') for _ in range(10)]))
    config=tmp_path/'behavioral.toml';config.write_text('loss_to_deposit_mode="next_deposit"\nmax_examples=1\n')
    out=tmp_path/'reports'
    monkeypatch.setattr('sys.argv',['validate','behavioral','--raw',str(raw),'--out',str(out),'--behavioral-config',str(config)])
    main()
    p=json.loads((out/'behavioral/provenance.json').read_text())
    assert p['analyzed_histories']==1 and p['example_rows']==1
    with (out/'behavioral/summary.csv').open() as f:rows=list(csv.DictReader(f))
    assert len(rows)==9
    assert all(int(r['win_complete'])==1 for r in rows)
    assert all((out/'behavioral'/name).is_file() for name in p['artifacts'])


@pytest.mark.parametrize('kwargs',[{'response_horizon_rounds':0},{'response_horizon_rounds':True},{'response_stop_on_funding_change':False},{'large_win_gross_stake_multiple':Decimal('NaN')},{'loss_to_deposit_mode':'invented'}])
def test_invalid_behavioral_configuration(kwargs):
    with pytest.raises(ValueError):BehavioralConfig(**kwargs)


def test_paired_stakes_intensity_and_deposit_during_win_response(tmp_path):
    specs=[dict(seconds=i,bet_amount='1',win_amount='1') for i in range(10)]
    specs+=[dict(seconds=10,bet_amount='2',win_amount='20'),dict(seconds=10.5,event_type='DepositWithdraw',amount='10',bet_amount='',win_amount='')]
    specs+=[dict(seconds=11+i,bet_amount='4',win_amount='4') for i in range(10)]
    result,_=analyze_context(view(tmp_path,sequence(specs)),30,CFG)
    real=funding(result)
    assert real['win_complete']==1 and real['win_prepost_pairs']==1
    assert real['win_mean_stake_change_complete']==1
    assert real['win_mean_prepost_stake_change']==3
    assert real['win_mean_prepost_intensity_change']==0
    assert real['win_deposit_in_complete_response']==1
    assert real['win_mean_seconds_to_deposit_complete']==.5


def test_witnessed_ambiguity_at_left_boundary_is_a_known_reset(tmp_path):
    rows=sequence([dict(event_type='GameAction:bet',bet_amount='',win_amount=''),{}])
    result,_=analyze_context(view(tmp_path,rows),30,CFG)
    assert funding(result)['left_censored_loss_runs']==0
    assert funding(result)['right_censored_loss_runs']==1


@pytest.mark.parametrize("preceding_order, first_round_order, expected_left", [
    ("1", "3", 0),
    ("2", "3", 1),
    (None, "3", 1),
])
def test_first_loss_is_left_censored_only_without_witnessed_order_gap(
    tmp_path, preceding_order, first_round_order, expected_left
):
    status, first_loss = sequence([dict(event_type="selfexclusevOn", bet_amount="", win_amount=""), {}])
    rows = [first_loss | {"event_order": first_round_order}]
    if preceding_order is not None:
        rows.insert(0, status | {"event_order": preceding_order})
    result, cases = analyze_context(view(tmp_path, rows), 30, CFG)
    real = funding(result)
    assert real["loss_runs"] == real["losing_rounds"] == real["right_censored_loss_runs"] == 1
    assert real["left_censored_loss_runs"] == expected_left
    assert real["observed_run_losses"] == Decimal("2.10")
    assert next(case for case in cases if case["case_type"] == "loss_run")["left_censored"] == bool(expected_left)


def test_report_respects_configured_win_multiple_and_disabled_deposit_links():
    from collections import defaultdict,Counter
    from gambling_research.behavioral.report import render_summary
    config=replace(CFG,large_win_gross_stake_multiple=Decimal(5),loss_to_deposit_mode='unconfigured')
    text=render_summary(dict(analyzed_histories=1,source_histories=1,summary_rows=1,example_rows=0),{(7,30):Counter()},config)
    assert '5× wins' in text and '10× wins' not in text
    assert 'association statistics are unavailable, not zero' in text
    assert '| — | — | — |' in text
