"""Loss-to-deposit and loss-response features from the reviewed detector."""
FIELDS=('losing_rounds','loss_runs','loss_run_rounds','max_observed_loss_run','left_censored_loss_runs',
    'right_censored_loss_runs','observed_run_losses','loss_deposit_links','loss_deposit_links_beyond_gap',
    'continued_play_same_session','mean_observed_loss_run_length','mean_loss_to_deposit_seconds',
    'mean_first_stake_change_after_deposit','loss_triggers','loss_complete','loss_truncated','loss_zero_followup',
    'loss_truncated_observed','loss_prepost_pairs','loss_intensity_pairs','loss_deposit_in_complete_response',
    'loss_mean_stake_change_complete','loss_mean_stake_change_truncated','loss_mean_prepost_stake_change',
    'loss_mean_prepost_intensity_change','loss_mean_seconds_to_deposit_complete')
MEANS={k for k in FIELDS if 'mean_' in k}


def extract(behavior_rows: list[dict],funding_sources: tuple[str,...]) -> dict:
    lookup={r['funding_source']:r for r in behavior_rows}
    return {f'{funding}_{field}':lookup[funding][field] if funding in lookup else None if field in MEANS else 0
            for funding in funding_sources for field in FIELDS}
