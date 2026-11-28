"""Machine-readable group membership, units and feature definitions."""
from .aggregated import TRANSACTION_FIELDS

DESCRIPTIONS={
 'rounds':'Number of eligible complete ROUND events in this funding category.',
 'total_wagered':'Sum of bet_amount on eligible ROUND events; excludes standalone game actions and free bets.',
 'total_winnings':'Sum of full-payout win_amount on eligible ROUND events, including returned stake.',
 'net_gambling_result':'ROUND winnings minus ROUND wagers; not a wallet-balance difference.',
 'mean_stake':'Arithmetic mean of observed ROUND stakes; undefined if there are no eligible rounds.',
 'min_stake':'Minimum observed ROUND stake; undefined with no eligible rounds.',
 'max_stake':'Maximum observed ROUND stake; undefined with no eligible rounds.',
 'std_stake_sample':'Sample stake standard deviation (n-1); undefined with fewer than two eligible rounds.',
 'recorded_active_days':'Distinct UTC dates with eligible rounds; not exposure or proof of continuous observation.',
 'observed_games':'Number of distinct game_id values among eligible rounds.',
 'losing_rounds':'Eligible rounds with win_amount < bet_amount.',
 'winning_rounds':'Eligible rounds with win_amount > bet_amount.',
 'break_even_rounds':'Eligible rounds with win_amount == bet_amount.',
 'rounds_per_recorded_active_day':'Eligible rounds divided by observed round-active UTC dates; undefined without round-active dates.',
 'loss_runs':'Observed consecutive losing runs, reset by deposits, non-losses, session/funding boundaries and continuity breaks.',
 'loss_run_rounds':'Total observed losing rounds assigned to runs, including censored runs.',
 'max_observed_loss_run':'Largest observed run length; censored lengths are lower bounds, not complete-run claims.',
 'left_censored_loss_runs':'Runs starting without an observed reset inside the observation window.',
 'right_censored_loss_runs':'Runs still open at observation end.',
 'observed_run_losses':'Sum of bet_amount minus win_amount across losing rounds; native account currency.',
 'loss_deposit_links':'Next positive DepositWithdraw linked to an uninterrupted loss run, using the configured elapsed-time rule.',
 'loss_deposit_links_beyond_gap':'Linked deposits whose delay from the last losing round exceeds the selected session gap.',
 'continued_play_same_session':'Linked deposits followed by a first round in the prior losing round session and funding category.',
 'mean_observed_loss_run_length':'Observed run-round count divided by observed run count; undefined with no runs.',
 'mean_loss_to_deposit_seconds':'Mean elapsed time from the last losing round to linked deposits.',
 'mean_first_stake_change_after_deposit':'First subsequent same-session/funding stake divided by the last losing stake minus one.',
 'zero_stake_rounds':'Zero-stake ROUND count; never automatically classified as significant wins.',
 'account_sessions':'Number of source-ordered eligible-round sessions across funding categories.',
 'account_mean_session_elapsed_seconds':'Mean first-to-last-round session elapsed duration, including pauses; not continuous play time.',
 'account_median_session_elapsed_seconds':'Median first-to-last-round session elapsed duration.',
 'account_total_session_elapsed_seconds':'Sum of first-to-last-round elapsed session durations, without extending sessions using financial events.',
 'account_deposit_active_days':'Distinct UTC dates with positive DepositWithdraw records.',
 'account_mean_deposit_gap_seconds':'Mean gap between observed successive positive DepositWithdraw records; coverage is unverified.',
}
for field in TRANSACTION_FIELDS:
    DESCRIPTIONS['account_'+field]=('Observed account-level '+field.replace('_',' ')+' within the window, using DepositWithdraw for deposits/withdrawals, UpdateBonusBalance for bonus adjustments, and separate reserved/cancelled rows. No wallet inference or reserve pairing; incomplete bonus totals remain undefined.')
SUFFIXES={
 'triggers':'Number of losing-round/significant-win triggers; significant wins require a positive stake and configured gross multiple.',
 'complete':'Triggers with the full next-N-round response observed in the same contiguous funding block and session.',
 'truncated':'Triggers with fewer than N following rounds; includes zero follow-up.',
 'zero_followup':'Triggers with no observed eligible following round before a boundary/end.',
 'truncated_observed':'Truncated triggers with at least one following round; denominator of truncated response means.',
 'prepost_pairs':'Triggers with N preceding and N subsequent rounds and positive preceding stake sum.',
 'intensity_pairs':'Triggers with N preceding and N subsequent rounds and strictly positive preceding/subsequent elapsed times.',
 'deposit_in_complete_response':'Complete-response triggers with a positive DepositWithdraw between the trigger and last response round in event order.',
 'mean_stake_change_complete':'Mean over complete responses of mean subsequent stake / trigger stake - 1.',
 'mean_stake_change_truncated':'Mean over truncated responses with some follow-up of mean observed subsequent stake / trigger stake - 1.',
 'mean_prepost_stake_change':'Mean over eligible paired responses of subsequent stake sum / preceding stake sum - 1.',
 'mean_prepost_intensity_change':'Mean over eligible paired responses of preceding elapsed time / subsequent elapsed time - 1 for equal counts.',
 'mean_seconds_to_deposit_complete':'Mean delay to the first deposit inside complete response spans containing a deposit; no-deposit spans are not zero delays.'}


def entry(name,group,funding_sources):
    if group == 'time_series':
        from .time_series import catalog_entry

        return catalog_entry(name, funding_sources)
    key=name.split('__',1)[1]
    funding=next((f for f in funding_sources if key.startswith(f+'_')),None)
    field=key[len(funding)+1:] if funding else key
    description=DESCRIPTIONS.get(field)
    if description is None and field.startswith(('loss_','win_')):
        kind,suffix=field.split('_',1)
        description=kind+' response: '+SUFFIXES[suffix] if suffix in SUFFIXES else None
    if not description:raise ValueError(f'Missing feature definition: {name}')
    if 'seconds' in field:unit='seconds'
    elif 'stake_change' in field or 'intensity_change' in field:unit='fractional_change'
    elif field=='rounds_per_recorded_active_day':unit='rounds_per_recorded_active_day'
    elif field=='mean_observed_loss_run_length':unit='rounds'
    elif any(x in field for x in ('amount','wagered','winnings','net_gambling_result','mean_stake','min_stake','max_stake','std_stake','observed_run_losses','bonus_credit','bonus_debit','free_round_bonus_credit')) and not field.endswith('_count'):unit='native_account_currency'
    elif field.endswith('_days'):unit='days'
    else:unit='count'
    return dict(name=name,group=group,role='predictor',funding_source=funding,unit=unit,definition=description,
        missing_value='Blank means undefined or unavailable; no imputation is performed.')
