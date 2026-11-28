"""Explicit-cutoff windows or complete supplied histories, kept distinct."""
from datetime import timedelta
from decimal import Decimal
import hashlib,json,math
from ..loader import PlayerFile
from ..normalization import timestamp,normalize
from ..validation import validate_file
from ..eda.coverage import prepare_player_view,blocking_errors
from ..behavioral.analysis import analyze_context
from . import aggregated,loss_deposit,win_response


class WindowValidationError(ValueError):pass


def prepare_window(source,player_id,currency,cutoff,days,validation_config,eda_config):
    times = _window_timestamps(source, validation_config)
    return _prepare_window(source, player_id, currency, cutoff, days, validation_config, eda_config, times)


def prepare_windows(source, player_id, currency, requests, validation_config, eda_config):
    """Prepare a file's cutoff windows without reparsing its entire timestamp column."""
    times = _window_timestamps(source, validation_config)
    for cutoff, days in requests:
        yield _prepare_window(source, player_id, currency, cutoff, days, validation_config, eda_config, times), cutoff, days


def _window_timestamps(source, validation_config):
    if source.structural_issues:
        raise WindowValidationError(f'{source.source_id}: malformed source CSV; cannot safely locate its records in time')
    if len(set(source.columns))!=len(source.columns) or set(validation_config.required_columns)-set(source.columns):
        raise WindowValidationError(f'{source.source_id}: invalid source schema')
    if source.raw.empty:raise WindowValidationError(f'{source.source_id}: empty source history')
    times=source.raw.timestamp.map(timestamp)
    if times.isna().any():
        raise WindowValidationError(
            f'{source.source_id}: unparseable, naive, or unsupported-precision timestamps cannot be assigned '
            'to an observation window'
        )
    return times


def _prepare_window(source, player_id, currency, cutoff, days, validation_config, eda_config, times):
    start=cutoff-timedelta(days=days)
    mask=times.map(lambda t:start<=t<cutoff)
    positions = mask.to_numpy().nonzero()[0]
    # One time interval in a chronological file can only select consecutive
    # source rows. Interior exclusions can hide reversals when validating the slice.
    if positions.size and positions[-1] - positions[0] + 1 != positions.size:
        raise WindowValidationError(
            f'{source.source_id}: noncontiguous source rows in cutoff window; invalid source chronology'
        )
    raw=source.raw.loc[mask].reset_index(drop=True)
    records = [source.record_numbers[i] for i in positions] if source.record_numbers else (positions + 2).tolist()
    return _prepare_selected(source,raw,records,player_id,currency,validation_config,eda_config,
                             observation_start=start, observation_end=cutoff)


def prepare_history(source,player_id,currency,validation_config,eda_config):
    """Validate and include every supplied record, without inventing a cutoff."""
    if source.structural_issues or len(set(source.columns))!=len(source.columns) or set(validation_config.required_columns)-set(source.columns):
        raise WindowValidationError(f'{source.source_id}: invalid source structure/schema')
    if source.raw.empty:raise WindowValidationError(f'{source.source_id}: empty source history')
    raw=source.raw.reset_index(drop=True)
    records=source.record_numbers or [i+2 for i in range(len(raw))]
    return _prepare_selected(source,raw,records,player_id,currency,validation_config,eda_config)


def _prepare_selected(source,raw,records,player_id,currency,validation_config,eda_config,*,
                      observation_start=None,observation_end=None):
    selected=PlayerFile(source.path,source.sha256,source.columns,raw,[],records,source.relative_path)
    if len(raw):
        report=validate_file(selected,validation_config)
        errors=blocking_errors(report)
        if errors:raise WindowValidationError(f'{source.source_id}: invalid observation window: {errors}')
        if report.get('player_ids')!=[player_id]:raise WindowValidationError('Requested account does not match the observed event player_id')
    return prepare_player_view(source.source_id, player_id, currency, normalize(raw), validation_config, eda_config,
                               record_numbers=records, observation_start=observation_start, observation_end=observation_end)


def observation_id(package,player_id,cutoff,days,gap):
    values=[package,player_id,cutoff.isoformat(),int(days),float(gap)]
    return hashlib.sha256(json.dumps(values,separators=(',',':')).encode()).hexdigest()


def full_history_observation_id(package,player_id,start,end,gap):
    values=[package,player_id,"full_history",start.isoformat(),end.isoformat(),float(gap)]
    return hashlib.sha256(json.dumps(values,separators=(',',':')).encode()).hexdigest()


def extract_groups(view,gap,feature_config,behavioral_config,validation_config,eda_config):
    """Return predictor families without observation identifiers or coverage metadata."""
    result, _ = extract_observation(view, gap, feature_config, behavioral_config, validation_config, eda_config)
    return result


def extract_observation(view, gap, feature_config, behavioral_config, validation_config, eda_config, *, baseline_inputs=None):
    behavior,_=analyze_context(view,gap,behavioral_config,validation_config.known_event_types,eda_config.additional_continuity_break_types)
    groups={
        'baseline':aggregated.extract(view,gap,feature_config.funding_sources,gap_independent=baseline_inputs),
        'loss_deposit':loss_deposit.extract(behavior,feature_config.funding_sources),
        'win_response':win_response.extract(behavior,feature_config.funding_sources)}
    coverage = {}
    if feature_config.time_series_enabled:
        from . import time_series

        groups['time_series'], coverage = time_series.extract(view, gap, feature_config)
    result={name:{f'{name}__{key}':value for key,value in values.items()} for name,values in groups.items()}
    for group in result.values():
        for name,value in group.items():
            if value is None:continue
            if isinstance(value,Decimal):finite=value.is_finite()
            elif isinstance(value,(int,float)) and not isinstance(value,bool):finite=math.isfinite(value)
            else:raise ValueError(f'Non-numeric predictor {name}: {type(value).__name__}')
            if not finite:raise ValueError(f'Nonfinite predictor {name}')
    return result, coverage
