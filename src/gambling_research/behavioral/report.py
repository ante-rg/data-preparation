from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path
import csv,hashlib,json
from ..eda.coverage import iter_prepared
from ..eda.report import safe_target,snapshot,serialize
from .analysis import behavioral_tables,_initial

KEYS=['file','player_id','currency','window_days','window_start_exclusive_utc','window_end_inclusive_utc','gap_minutes']
# Schema is fixed, including when no history is eligible.
def columns():
    from .analysis import analyze_context
    from ..eda.coverage import PlayerView
    from .config import BehavioralConfig
    import pandas as pd
    empty=pd.DataFrame(columns=['timestamp','funding_source','bet_amount','win_amount','event_type','amount','_segment'])
    rows,_=analyze_context(PlayerView('','','',empty,empty),30,BehavioralConfig())
    return KEYS+list(rows[0])

EXAMPLE_COLUMNS=KEYS+['case_type','funding_source','trigger_event_id','start_utc','end_utc','observed_rounds','observed_loss','left_censored','right_censored','close_reason','deposit_delay_seconds','gross_win_multiple']


def write_behavioral(dataset,validation,eda_config,config,out: Path,raw: Path,input_hashes: dict):
    targets=[out/'summary.csv',out/'examples.csv',out/'exclusions.csv',out/'summary.md',out/'provenance.json']
    for target in targets:safe_target(target,raw)
    if snapshot(raw)!=input_hashes:raise ValueError('Raw inputs changed before behavioral EDA')
    out.mkdir(parents=True,exist_ok=True)
    totals=defaultdict(Counter);analyzed=0;row_count=0;examples_count=0
    validation_config=validation_config_from_report(validation)
    with (out/'summary.csv').open('w',newline='') as sf,(out/'examples.csv').open('w',newline='') as ef,(out/'exclusions.csv').open('w',newline='') as xf:
        sw=csv.DictWriter(sf,fieldnames=columns());sw.writeheader()
        ew=csv.DictWriter(ef,fieldnames=EXAMPLE_COLUMNS);ew.writeheader()
        xw=csv.DictWriter(xf,fieldnames=['file','scope','count','reason']);xw.writeheader()
        def formatted(row):return {k:serialize(v) if hasattr(v,'isoformat') or hasattr(v,'as_tuple') else v for k,v in row.items()}
        for i,(view,coverage,exclusions) in enumerate(iter_prepared(dataset,validation,eda_config,validation_config),1):
            xw.writerows(exclusions)
            if view is not None:
                analyzed+=1
                rows,cases=behavioral_tables(view,eda_config,config,validation_config)
                for row in rows:
                    sw.writerow(formatted(row));row_count+=1
                    counts=totals[(row['window_days'],row['gap_minutes'])]
                    for key in ('rounds','losing_rounds','zero_stake_rounds','loss_runs','loss_deposit_links','loss_deposit_links_beyond_gap','continued_play_same_session','loss_complete','loss_truncated','win_triggers','win_complete','win_truncated'):
                        if row[key] is not None:counts[key]+=row[key]
                for case in cases[:max(0,config.max_examples-examples_count)]:
                    ew.writerow(formatted(case));examples_count+=1
            if len(dataset.files)>50 and (i%100==0 or i==len(dataset.files)):
                print(f'Behavioral EDA: {i}/{len(dataset.files)} histories',flush=True)
    if snapshot(raw)!=input_hashes:raise ValueError('Raw inputs changed during behavioral EDA')
    provenance=dict(report_version=1,created_at_utc=datetime.now(timezone.utc).isoformat(),
        scope='Descriptive behavioral EDA only; no predictive feature matrix, target labels, causal claims or clinical interpretation',
        raw_input_sha256=input_hashes,validation_configuration=validation['configuration'],
        eda_configuration=eda_config.to_dict(),behavioral_configuration=config.to_dict(),
        validation_runtime=validation['runtime'],source_histories=len(dataset.files),analyzed_histories=analyzed,
        summary_rows=row_count,example_rows=examples_count,
        source_readmes=validation.get('source_readmes',{}),currency_basis_counts=validation['overall'].get('currency_basis_counts',{}),
        example_selection='First bounded set of per-player/window/gap longest loss runs and highest-multiple wins in deterministic file order; not a representative sample',
        analysis_source_sha256={str(p.relative_to(Path(__file__).parents[1])):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(__file__).parents[1].rglob('*.py'))},
        artifacts=[p.name for p in targets])
    (out/'provenance.json').write_text(json.dumps(provenance,indent=2,default=serialize)+'\n')
    (out/'summary.md').write_text(render_summary(provenance,totals,config))
    return provenance


def render_summary(provenance,totals,config):
    analyzed=provenance['analyzed_histories']
    row_count=provenance['summary_rows']
    examples_count=provenance['example_rows']
    source_count=provenance['source_histories']
    deposit_definition='- Deposit links: the first subsequent observed deposit while the loss run remains uninterrupted, regardless of elapsed time. Links beyond the inactivity threshold are counted separately and are not called same-session cycles. Continued-play cycles require the first round after the deposit to retain the prior round session and funding.'
    if config.loss_to_deposit_mode=='session_gap':
        deposit_definition='- Deposit links require an uninterrupted preceding loss run and a delay no greater than the configured inactivity threshold. Continued-play cycles additionally require the prior round session and funding.'
    elif config.loss_to_deposit_mode=='unconfigured':
        deposit_definition='- Deposit linking is unconfigured; association statistics are unavailable, not zero.'
    lines=['# Behavioral EDA','',f'Analyzed {analyzed:,} of {source_count:,} histories; {row_count:,} summary rows and {examples_count} bounded examples.','',
        'All monetary values stay per account/currency/funding. This report describes observed patterns, not harmful gambling, causation or a diagnosis. Validation and provider accounting limitations still apply. Residual standalone game actions are excluded from ROUND metrics.','',
        '## Definitions','',
        '- Losing round: win_amount < bet_amount. Break-even rounds are non-losing. Loss runs reset at non-losses, positive DepositWithdraw events, funding changes, session boundaries, and continuity breaks.',
        deposit_definition,
        f'- Significant win: gross winnings ≥ {config.large_win_gross_stake_multiple}× a positive stake (provisional). Zero-stake rounds are counted separately.',
        f'- Responses: next {config.response_horizon_rounds} eligible rounds in the same contiguous funding block and session, stopping at continuity breaks. A deposit resets a loss run but does not independently stop a response window.',
        '- Complete and truncated responses have separate counts and separate stake-change statistics. Zero-follow-up triggers are truncated, with undefined response means, never zero-change responses.',
        '- Stake change versus trigger = mean subsequent stake / trigger stake − 1. Pre/post comparisons require exactly the configured number of preceding and subsequent rounds in the same block; stake change = subsequent stake sum / preceding stake sum − 1. Zero preceding stake sums are undefined.',
        '- Pre/post intensity change = preceding elapsed time / subsequent elapsed time − 1 for equal round counts, requiring positive durations. Simultaneous events are retained but do not define a finite intensity.',
        '- Time to deposit is measured only within a complete next-round response span, by original event order. No observed deposit in that span is not proof of no later deposit.',
        '- Run lengths are observed lengths. Runs beginning without a witnessed reset are left-censored; open runs at the observation end are right-censored. Censored lengths are not interpreted as complete runs.',
        '- Windows are the established retrospective (last selected event − days, last selected event] intervals. Computations use only events inside each window. Their outcome-dependent anchors are unsuitable as prospective prediction cutoffs; observation completeness is unverified.',
        '- No primary session threshold is selected. Triggers and windows overlap; do not add results across window/gap settings or treat overlapping responses as independent samples.','',
        '## Counts by window and session gap','',
        f'| Days | Gap min | Rounds | Loss runs | Deposit links | Links beyond gap | Same-session play cycles | {config.large_win_gross_stake_multiple}× wins | Complete win responses | Truncated win responses |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for (days,gap),c in sorted(totals.items()):
        lines.append(f"| {days} | {gap:g} | {c['rounds']} | {c['loss_runs']} | {c['loss_deposit_links'] if config.loss_to_deposit_mode!='unconfigured' else '—'} | {c['loss_deposit_links_beyond_gap'] if config.loss_to_deposit_mode!='unconfigured' else '—'} | {c['continued_play_same_session'] if config.loss_to_deposit_mode!='unconfigured' else '—'} | {c['win_triggers']} | {c['win_complete']} | {c['win_truncated']} |")
    lines+=['','## Outputs','',
        '- [summary.csv](summary.csv): one row per account/window/gap/funding, including complete/truncated denominators and undefined means as blanks.',
        '- [examples.csv](examples.csv): bounded illustrative runs and wins with event IDs for manual inspection; selected examples are not representative.',
        '- [exclusions.csv](exclusions.csv): inherited history/event/bonus accounting exclusions.',
        '- [provenance.json](provenance.json): all configurations, raw hashes, source documentation and analysis source hashes.','',
        'Review the definitions and example sequences before creating reusable feature modules. Feature extraction and predictive models remain deferred.','']
    return '\n'.join(lines)



def validation_config_from_report(report):
    from ..config import ValidationConfig
    from decimal import Decimal
    values=dict(report['configuration'])
    for name in ('required_columns','known_event_types','funding_sources'):values[name]=tuple(values[name])
    values['balance_tolerance']=Decimal(values['balance_tolerance'])
    return ValidationConfig(**values)
