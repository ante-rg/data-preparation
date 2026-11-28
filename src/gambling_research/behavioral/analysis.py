"""Observed loss runs and bounded responses, independent of future target labels."""
from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal
from datetime import timedelta
from ..eda.coverage import PlayerView
from ..eda.sessions import round_session_ids
from .config import BehavioralConfig

ZERO=Decimal(0)
RESPONSE_FIELDS=("triggers","complete","truncated","zero_followup","prepost_pairs","intensity_pairs","deposit_in_complete_response")


def _initial():
    row=dict(rounds=0,losing_rounds=0,zero_stake_rounds=0,loss_runs=0,loss_run_rounds=0,
        max_observed_loss_run=0,left_censored_loss_runs=0,right_censored_loss_runs=0,observed_run_losses=ZERO,
        loss_deposit_links=0,loss_deposit_links_beyond_gap=0,continued_play_same_session=0,
        _deposit_delay_sum=0.,_deposit_stake_change_sum=0.)
    for kind in ('loss','win'):
        for field in RESPONSE_FIELDS:row[f'{kind}_{field}']=0
        row.update({f'_{kind}_{field}':0. for field in ('complete_change_sum','truncated_change_sum','prepost_change_sum','intensity_change_sum','deposit_delay_sum')})
        row[f'{kind}_truncated_observed']=0
    return row


def analyze_context(view: PlayerView, gap_minutes: float, config: BehavioralConfig, known_event_types=None, additional_break_types=()):
    """One observation context; never read events outside the supplied view."""
    summary=defaultdict(_initial)
    examples={}
    rounds=view.rounds.to_dict('records')
    positions=view.rounds.index.tolist()
    identifiers=round_session_ids(view.rounds,gap_minutes)
    for i,row in enumerate(rounds):
        row['_position']=positions[i];row['_session']=identifiers[i]
    events=view.events
    deposits=events.loc[events.event_type.eq('DepositWithdraw') & events.amount.map(lambda a:a is not None and a>0)]
    deposit_positions=deposits.index.tolist()
    deposit_times=deposits.timestamp.tolist()
    event_positions=events.index.tolist()
    segments=events['_segment'].tolist()
    barriers=[event_positions[i] for i in range(1,len(events)) if segments[i]!=segments[i-1]]
    if len(events):
        if known_event_types is None:
            from ..config import ValidationConfig
            known_event_types=ValidationConfig().known_event_types
        first_type=events.event_type.iloc[0]
        if first_type.startswith("GameAction:") or first_type not in known_event_types or first_type in additional_break_types:
            barriers.insert(0,event_positions[0])
    horizon=config.response_horizon_rounds

    # Loss runs are scanned in event order. Positive DepositWithdraw rows reset
    # runs; cancellation/reconciliation rows are never mistaken for deposits.
    run=None
    boundary_known=False
    def close(reason,right_censored=False,deposit_index=None):
        nonlocal run,boundary_known
        if run is None:
            boundary_known=True
            return
        target=summary[run['funding']]
        target['loss_runs']+=1;target['loss_run_rounds']+=run['length']
        target['max_observed_loss_run']=max(target['max_observed_loss_run'],run['length'])
        target['left_censored_loss_runs']+=int(run['left_censored'])
        target['right_censored_loss_runs']+=int(right_censored)
        target['observed_run_losses']+=run['loss']
        key=('loss_run',run['funding'])
        case=dict(case_type='loss_run',funding_source=run['funding'],trigger_event_id=run['last']['event_id'],
            start_utc=run['first']['timestamp'],end_utc=run['last']['timestamp'],observed_rounds=run['length'],
            observed_loss=run['loss'],left_censored=run['left_censored'],right_censored=right_censored,
            close_reason=reason,deposit_delay_seconds=None)
        if deposit_index is not None and config.loss_to_deposit_mode!='unconfigured':
            delay=(deposit_times[deposit_index]-run['last']['timestamp']).total_seconds()
            linked=config.loss_to_deposit_mode=='next_deposit' or delay<=gap_minutes*60
            if linked:
                target['loss_deposit_links']+=1
                target['loss_deposit_links_beyond_gap']+=int(delay>gap_minutes*60)
                target['_deposit_delay_sum']+=delay
                case['deposit_delay_seconds']=delay
                j=bisect_right(positions,deposit_positions[deposit_index])
                if j<len(rounds) and rounds[j]['funding_source']==run['funding'] and rounds[j]['_session']==run['last']['_session']:
                    target['continued_play_same_session']+=1
                    target['_deposit_stake_change_sum']+=float(rounds[j]['bet_amount']/run['last']['bet_amount']-1)
        if key not in examples or case['observed_rounds']>examples[key]['observed_rounds']:
            examples[key]=case
        run=None;boundary_known=True

    def before(position):
        if run is None:return
        d=bisect_right(deposit_positions,run['last']['_position'])
        b=bisect_right(barriers,run['last']['_position'])
        deposit_pos=deposit_positions[d] if d<len(deposit_positions) else None
        barrier_pos=barriers[b] if b<len(barriers) else None
        if barrier_pos is not None and barrier_pos<=position and (deposit_pos is None or barrier_pos<=deposit_pos):
            close('continuity_break')
        elif deposit_pos is not None and deposit_pos<position:
            close('deposit',deposit_index=d)

    for i,row in enumerate(rounds):
        before(row['_position'])
        if run and (row['_session']!=run['last']['_session'] or row['funding_source']!=run['funding']):
            close('session_or_funding_boundary')
        target=summary[row['funding_source']]
        target['rounds']+=1
        target['zero_stake_rounds']+=int(row['bet_amount']==0)
        losing=row['win_amount']<row['bet_amount']
        target['losing_rounds']+=int(losing)
        if losing:
            if run is None:
                if i==0:
                    # A witnessed order gap is attached to the first row
                    # after the gap, so a barrier on this round precedes play.
                    boundary_known=bool((deposit_positions and deposit_positions[0]<row['_position']) or (barriers and barriers[0]<=row['_position']))
                run=dict(funding=row['funding_source'],first=row,last=row,length=0,loss=ZERO,left_censored=not boundary_known)
            run['length']+=1;run['loss']+=row['bet_amount']-row['win_amount'];run['last']=row
        else:close('non_losing_round')
    if run:
        before((event_positions[-1]+1) if event_positions else 0)
        if run:close('observation_end',right_censored=True)

    # Response blocks are contiguous funding runs inside round sessions, not
    # group-by-funding pools that could skip a funding switch and resume later.
    blocks=[]
    for row in rounds:
        if not blocks or (row['_session'],row['funding_source'])!=(blocks[-1][-1]['_session'],blocks[-1][-1]['funding_source']):blocks.append([])
        blocks[-1].append(row)
    for block in blocks:
        prefix=[ZERO]
        for row in block:prefix.append(prefix[-1]+row['bet_amount'])
        for i,row in enumerate(block):
            bet=row['bet_amount']
            if bet<=0:continue
            kind='loss' if row['win_amount']<bet else 'win' if row['win_amount']>=config.large_win_gross_stake_multiple*bet else None
            if kind is None:continue
            target=summary[row['funding_source']]
            target[f'{kind}_triggers']+=1
            n=min(horizon,len(block)-i-1)
            complete=n==horizon
            target[f'{kind}_{"complete" if complete else "truncated"}']+=1
            target[f'{kind}_zero_followup']+=int(n==0)
            if n:
                post=prefix[i+n+1]-prefix[i+1]
                change=float(post/(Decimal(n)*bet)-1)
                target[f'_{kind}_{"complete" if complete else "truncated"}_change_sum']+=change
                if not complete:target[f'{kind}_truncated_observed']+=1
                if complete:
                    d=bisect_right(deposit_positions,row['_position'])
                    if d<len(deposit_positions) and deposit_positions[d]<=block[i+n]['_position']:
                        target[f'{kind}_deposit_in_complete_response']+=1
                        target[f'_{kind}_deposit_delay_sum']+=(deposit_times[d]-row['timestamp']).total_seconds()
                    if i>=horizon:
                        pre=prefix[i]-prefix[i-horizon]
                        if pre>0:
                            target[f'{kind}_prepost_pairs']+=1
                            target[f'_{kind}_prepost_change_sum']+=float(post/pre-1)
                        pre_seconds=(row['timestamp']-block[i-horizon]['timestamp']).total_seconds()
                        post_seconds=(block[i+horizon]['timestamp']-row['timestamp']).total_seconds()
                        if pre_seconds>0 and post_seconds>0:
                            target[f'{kind}_intensity_pairs']+=1
                            target[f'_{kind}_intensity_change_sum']+=pre_seconds/post_seconds-1
            if kind=='win':
                key=('large_win',row['funding_source'])
                multiple=float(row['win_amount']/bet)
                case=dict(case_type='large_win',funding_source=row['funding_source'],trigger_event_id=row['event_id'],
                    start_utc=row['timestamp'],end_utc=block[i+n]['timestamp'],observed_rounds=n,
                    observed_loss=None,left_censored=False,right_censored=not complete,
                    close_reason='complete_horizon' if complete else 'boundary_or_observation_end',deposit_delay_seconds=None,
                    gross_win_multiple=multiple)
                if key not in examples or multiple>examples[key]['gross_win_multiple']:examples[key]=case
    if not summary:summary['NO_OBSERVED_ROUNDS']
    result=[]
    for funding,values in sorted(summary.items()):
        row=dict(funding_source=funding,**{k:v for k,v in values.items() if not k.startswith('_')})
        row['mean_observed_loss_run_length']=values['loss_run_rounds']/values['loss_runs'] if values['loss_runs'] else None
        row['mean_loss_to_deposit_seconds']=values['_deposit_delay_sum']/values['loss_deposit_links'] if values['loss_deposit_links'] else None
        row['mean_first_stake_change_after_deposit']=values['_deposit_stake_change_sum']/values['continued_play_same_session'] if values['continued_play_same_session'] else None
        if config.loss_to_deposit_mode=='unconfigured':
            for k in ('loss_deposit_links','loss_deposit_links_beyond_gap','continued_play_same_session'):row[k]=None
        for kind in ('loss','win'):
            for name,numerator,denominator in [
                ('mean_stake_change_complete','complete_change_sum','complete'),
                ('mean_stake_change_truncated','truncated_change_sum','truncated_observed'),
                ('mean_prepost_stake_change','prepost_change_sum','prepost_pairs'),
                ('mean_prepost_intensity_change','intensity_change_sum','intensity_pairs'),
                ('mean_seconds_to_deposit_complete','deposit_delay_sum','deposit_in_complete_response')]:
                count=values[f'{kind}_{denominator}']
                row[f'{kind}_{name}']=values[f'_{kind}_{numerator}']/count if count else None
        result.append(row)
    return result,list(examples.values())


def behavioral_tables(view: PlayerView, eda_config, config: BehavioralConfig, validation_config=None):
    """Trailing contexts share the established retrospective EDA window convention."""
    if view.events.empty:return [],[]
    anchor=view.events.timestamp.iloc[-1]
    summaries,examples=[],[]
    for days in eda_config.descriptive_window_days:
        start=anchor-timedelta(days=days)
        selected=PlayerView(view.file,view.player_id,view.currency,
            view.events.loc[view.events.timestamp.map(lambda t:t>start)],
            view.rounds.loc[view.rounds.timestamp.map(lambda t:t>start)])
        for gap in eda_config.session_gap_minutes:
            keys=view.keys | dict(window_days=days,window_start_exclusive_utc=start,window_end_inclusive_utc=anchor,gap_minutes=gap)
            rows,cases=analyze_context(selected,gap,config,
                validation_config.known_event_types if validation_config else None,
                eda_config.additional_continuity_break_types)
            summaries.extend(keys | row for row in rows)
            examples.extend(keys | case for case in cases)
    return summaries,examples
