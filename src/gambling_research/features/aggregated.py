"""Conventional aggregates. Native-currency money remains per account/funding."""
from decimal import Decimal
import statistics
from ..eda.financial import round_summary,financial_tables
from ..eda.sessions import round_session_ids

TRANSACTION_FIELDS=('deposit_count','deposit_amount','withdrawal_count','withdrawal_amount',
    'zero_transaction_count','bonus_credit','bonus_debit','bonus_credit_observed','bonus_debit_observed',
    'missing_bonus_amount_count','free_round_bonus_credit','withdrawal_reserved_count','withdrawal_reserved_amount',
    'withdrawal_cancelled_count','withdrawal_cancelled_amount')
ROUND_FIELDS=('rounds','total_wagered','total_winnings','net_gambling_result','mean_stake','min_stake','max_stake','std_stake_sample')


def prepare_gap_independent(view, funding_sources: tuple[str, ...]) -> tuple[dict, dict]:
    transactions=financial_tables(view)[1][0]
    account={f'account_{k}':transactions[k] for k in TRANSACTION_FIELDS}
    deposits=view.events.loc[view.events.event_type.eq('DepositWithdraw') & view.events.amount.map(lambda x:x is not None and x>0)]
    times=deposits.timestamp.tolist()
    account['account_deposit_active_days']=len({t.date() for t in times})
    account['account_mean_deposit_gap_seconds']=statistics.mean([(b-a).total_seconds() for a,b in zip(times,times[1:])]) if len(times)>1 else None
    rounds={}
    for funding in funding_sources:
        subset=view.rounds.loc[view.rounds.funding_source.eq(funding)]
        values=round_summary(subset)
        values.update(recorded_active_days=len({t.date() for t in subset.timestamp}),observed_games=int(subset.game_id.nunique()),
            losing_rounds=sum(w<b for b,w in zip(subset.bet_amount,subset.win_amount)),
            winning_rounds=sum(w>b for b,w in zip(subset.bet_amount,subset.win_amount)),
            break_even_rounds=sum(w==b for b,w in zip(subset.bet_amount,subset.win_amount)))
        values['rounds_per_recorded_active_day']=len(subset)/values['recorded_active_days'] if values['recorded_active_days'] else None
        rounds.update({f'{funding}_{k}':v for k,v in values.items()})
    return account, rounds


def extract(view, gap_minutes: float, funding_sources: tuple[str, ...], *, gap_independent=None) -> dict:
    account, rounds = gap_independent if gap_independent is not None else prepare_gap_independent(view, funding_sources)
    identifiers=round_session_ids(view.rounds,gap_minutes)
    durations=[]
    if identifiers:
        times=view.rounds.timestamp.tolist();first=0
        for i in range(1,len(times)+1):
            if i==len(times) or identifiers[i]!=identifiers[first]:
                durations.append((times[i-1]-times[first]).total_seconds());first=i
    sessions=dict(account_sessions=len(durations),account_mean_session_elapsed_seconds=statistics.mean(durations) if durations else None,
        account_median_session_elapsed_seconds=statistics.median(durations) if durations else None,
        account_total_session_elapsed_seconds=sum(durations))
    return account | sessions | rounds
