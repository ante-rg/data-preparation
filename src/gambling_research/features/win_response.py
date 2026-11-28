"""Positive-stake significant-win and bounded follow-up features."""
FIELDS=('zero_stake_rounds','win_triggers','win_complete','win_truncated','win_zero_followup',
    'win_truncated_observed','win_prepost_pairs','win_intensity_pairs','win_deposit_in_complete_response',
    'win_mean_stake_change_complete','win_mean_stake_change_truncated','win_mean_prepost_stake_change',
    'win_mean_prepost_intensity_change','win_mean_seconds_to_deposit_complete')


def extract(behavior_rows: list[dict],funding_sources: tuple[str,...]) -> dict:
    lookup={r['funding_source']:r for r in behavior_rows}
    return {f'{funding}_{field}':lookup[funding][field] if funding in lookup else None if 'mean_' in field else 0
            for funding in funding_sources for field in FIELDS}
