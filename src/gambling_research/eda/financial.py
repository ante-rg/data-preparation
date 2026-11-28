from decimal import Decimal, localcontext
import pandas as pd
from .coverage import PlayerView

ZERO = Decimal(0)


def stake_statistics(values: list[Decimal]) -> dict:
    if not values:
        return dict(mean_stake=None, min_stake=None, max_stake=None, std_stake_sample=None)
    with localcontext() as context:
        context.prec = 38
        mean = sum(values, ZERO)/len(values)
        std = (sum(((x-mean)**2 for x in values), ZERO)/(len(values)-1)).sqrt() if len(values)>1 else None
    return dict(mean_stake=mean, min_stake=min(values), max_stake=max(values), std_stake_sample=std)


def round_summary(rounds: pd.DataFrame) -> dict:
    bets = list(rounds.bet_amount)
    wagered = sum(bets, ZERO)
    winnings = sum(rounds.win_amount, ZERO)
    return dict(rounds=len(rounds), total_wagered=wagered, total_winnings=winnings,
                net_gambling_result=winnings-wagered, **stake_statistics(bets))


def financial_tables(view: PlayerView, include_intervals: bool = False) -> tuple[list[dict], list[dict], list[dict]]:
    rounds = []
    for funding, group in view.rounds.groupby("funding_source", sort=True):
        rounds.append(view.keys | dict(funding_source=funding) | round_summary(group))
    events = view.events
    flows = events.loc[events.event_type.eq("DepositWithdraw")]
    deposits = flows.loc[flows.amount.map(lambda a: a > 0)]
    withdrawals = flows.loc[flows.amount.map(lambda a: a < 0)]
    reserved = events.loc[events.event_type.eq("WithdrawalReserved")]
    cancelled = events.loc[events.event_type.eq("WithdrawalCancelled")]
    bonus = events.loc[events.event_type.eq("UpdateBonusBalance")]
    free = events.loc[events.event_type.eq("FreeRound")]
    bonus_missing = int(bonus.amount.isna().sum())
    bonus_credit_observed = sum((a for a in bonus.amount if a is not None and a > 0), ZERO)
    bonus_debit_observed = -sum((a for a in bonus.amount if a is not None and a < 0), ZERO)
    totals = view.keys | dict(deposit_count=len(deposits), deposit_amount=sum(deposits.amount, ZERO),
        withdrawal_count=len(withdrawals), withdrawal_amount=-sum(withdrawals.amount, ZERO),
        withdrawal_reserved_count=len(reserved),
        withdrawal_reserved_amount=-sum((a for a in reserved.amount if a is not None), ZERO) if not reserved.amount.isna().any() else None,
        withdrawal_cancelled_count=len(cancelled),
        withdrawal_cancelled_amount=sum((a for a in cancelled.amount if a is not None), ZERO) if not cancelled.amount.isna().any() else None,
        withdrawal_scope="observed negative DepositWithdraw rows only; excludes reservation/cancellation and correction rows; source exceptions may remain incomplete",
        zero_transaction_count=int(flows.amount.map(lambda a: a == 0).sum()),
        bonus_credit=bonus_credit_observed if not bonus_missing else None,
        bonus_debit=bonus_debit_observed if not bonus_missing else None,
        bonus_credit_observed=bonus_credit_observed, bonus_debit_observed=bonus_debit_observed,
        missing_bonus_amount_count=bonus_missing,
        free_round_bonus_credit=sum(free.win_amount, ZERO),
        funding_attribution="not inferred for financial transactions")
    intervals = []
    records = deposits.to_dict("records") if include_intervals else []
    for a,b in zip(records, records[1:]):
        intervals.append(view.keys | dict(previous_event_id=a["event_id"], event_id=b["event_id"],
            gap_seconds=(b["timestamp"]-a["timestamp"]).total_seconds()))
    return rounds, [totals], intervals
