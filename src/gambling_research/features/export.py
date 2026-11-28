"""Aligned full-history or explicit-cutoff feature bundles."""
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import asdict
from datetime import timedelta,datetime,timezone
from decimal import Decimal
from importlib.metadata import PackageNotFoundError
from pathlib import Path
import csv,hashlib,json,platform,re,tempfile
import numpy as np
import pandas as pd
from ..loader import load_dataset,load_file
from ..identity import EventIdentityRegistry
from ..eda.coverage import prepare_player_view
from ..eda.report import snapshot,safe_target,serialize
from . import aggregated
from .extraction import prepare_windows,prepare_history,extract_observation,observation_id,full_history_observation_id
from .catalog import entry
from .publication import GENERATIONS, LOCK, file_sha256, publish_feature_bundle

INDEX_FIELDS=['observation_id','source_package','player_id','currency','history_mode','observed_start_utc','observed_end_utc','observed_span_seconds','cutoff_utc','window_days','session_gap_minutes',
    'window_start_inclusive_utc','window_end_exclusive_utc','coverage_status','observed_event_count','observed_round_count']
GROUPS=('baseline','loss_deposit','win_response')


def package_catalog(raw_root: Path,packages: list[str]):
    if not packages or len(set(packages))!=len(packages):raise ValueError('Select distinct source packages')
    datasets={};lookup={}
    for package in packages:
        if not re.fullmatch(r'[A-Za-z0-9_-]+',package):raise ValueError('Package names must be simple directory names')
        root=raw_root/package
        dataset=load_dataset(root)
        if dataset.metadata_issues:raise ValueError(f'{package}: {dataset.metadata_issues}')
        if not len(dataset.files):raise ValueError(f'{package}: no histories')
        datasets[package]=dataset
        files={p.relative_to(root).as_posix():p for p in dataset.files.paths}
        mapped=set()
        for row in dataset.currencies:
            file=row['file'];key=(package,row['player_id'])
            if not row['player_id'].strip():raise ValueError(f'Blank player ID in currency map: {package}/{file}')
            if file not in files:raise ValueError(f'Currency map references missing history: {package}/{file}')
            if key in lookup or file in mapped:raise ValueError(f'Ambiguous account/file mapping: {key}')
            if not row['currency']:raise ValueError(f'Missing account currency: {key}')
            if row.get('net_id') and files[file].parent.name.isdigit() and row['net_id']!=files[file].parent.name:
                raise ValueError(f'Currency net_id mismatch: {key}')
            lookup[key]=dict(path=files[file],file=file,currency=row['currency'],currency_basis=row.get('currency_basis'))
            mapped.add(file)
        if mapped!=set(files):raise ValueError(f'{package}: every history needs an unambiguous currency map')
    return datasets,lookup


def input_snapshot(raw_root,packages):
    if not packages or len(set(packages))!=len(packages) or any(not re.fullmatch(r'[A-Za-z0-9_-]+',p) for p in packages):raise ValueError('Select distinct simple package names')
    return {f'{package}/{name}':digest for package in packages for name,digest in snapshot(raw_root/package).items()}


def write_cutoff_template(raw_root,packages,target):
    _,lookup=package_catalog(raw_root,packages)
    safe_target(target,raw_root)
    if target.exists():raise ValueError(f'Refusing to overwrite cutoff input: {target}')
    target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=['source_package','player_id','cutoff_utc']);writer.writeheader()
        for package,player in sorted(lookup):writer.writerow(dict(source_package=package,player_id=player,cutoff_utc=''))
    return len(lookup)


def _empty_view(validation_config, eda_config):
    columns=['player_id','event_id','event_order','timestamp','event_type','game_id','bet_amount','win_amount','amount','balance_after','funding_source']
    frame=pd.DataFrame({c:pd.Series(dtype=object) for c in columns})
    return prepare_player_view('', '', '', frame, validation_config, eda_config, record_numbers=[])


def export_features(raw_root,packages,cutoffs,cutoff_path,out,config,validation_config,eda_config,behavioral_config):
    if not set(validation_config.funding_sources)<=set(config.funding_sources):
        raise ValueError('Feature funding categories must include every validated funding category')
    if behavioral_config.loss_to_deposit_mode=='unconfigured':raise ValueError('Configure the reviewed loss-to-deposit association rule')
    if config.time_series_enabled and ('selfexclusevOn' not in validation_config.known_event_types
            or 'selfexclusevOn' in eda_config.additional_continuity_break_types):
        raise ValueError('Catch22 requires recognizing selfexclusevOn without treating it as a continuity barrier')
    before=input_snapshot(raw_root,packages)
    datasets,lookup=package_catalog(raw_root,packages)
    requests=defaultdict(list)
    if config.history_mode=="full_history":
        if cutoffs or cutoff_path is not None:raise ValueError("Cutoffs do not apply to full_history mode")
        requests.update({key:[None] for key in lookup})
    for item in (cutoffs or []):
        if (item.source_package,item.player_id) not in lookup:raise ValueError(f'Unknown cutoff account: {item.source_package}/{item.player_id}')
        requests[(item.source_package,item.player_id)].append(item)
    if not requests:raise ValueError('No requested observations')
    group_names = (*GROUPS, 'time_series') if config.time_series_enabled else GROUPS
    tables = [*group_names, 'combined', 'observation_index']
    if config.time_series_enabled:
        tables.append('time_series_coverage')
    targets=[out/f'{name}.csv' for name in tables]+[out/'feature_dictionary.json',out/'provenance.json',out/'README.md']
    safe_target(out, raw_root)
    for reserved in (GENERATIONS, LOCK):
        safe_target(out / reserved, raw_root)
    for target in targets:
        if cutoff_path is not None and target.resolve()==cutoff_path.resolve():raise ValueError('Output would overwrite the cutoff input')
    cutoff_hash=None
    if config.history_mode=="explicit_cutoff":
        if cutoff_path is None or not cutoffs:raise ValueError("Explicit-cutoff mode requires a populated cutoff table")
        cutoff_hash=file_sha256(cutoff_path)
        from .cutoffs import load_cutoffs
        if load_cutoffs(cutoff_path)!=cutoffs:raise ValueError('Cutoff table changed before extraction')
    method_metadata = None
    if config.time_series_enabled:
        from . import time_series

        try:
            method_metadata = time_series.method_metadata(config)
        except PackageNotFoundError as exc:
            raise ValueError('Catch22 requires pycatch22 from requirements-research.txt') from exc
    empty, empty_coverage = extract_observation(_empty_view(validation_config, eda_config),
        config.session_gap_minutes[0],config,behavioral_config,validation_config,eda_config)
    schemas={name:list(empty[name]) for name in group_names}
    all_columns=[name for group in group_names for name in schemas[group]]
    if len(all_columns)!=len(set(all_columns)):raise ValueError('Feature names overlap')
    definitions={name:entry(name,group,config.funding_sources) for group in group_names for name in schemas[group]}
    csv_fields = {**{k:['observation_id']+v for k,v in schemas.items()},
                  'combined':['observation_id']+all_columns,'observation_index':INDEX_FIELDS}
    if config.time_series_enabled:
        if 'observation_id' in empty_coverage or set(all_columns) & empty_coverage.keys():
            raise ValueError('Time-series coverage overlaps the feature schema')
        csv_fields['time_series_coverage'] = ['observation_id', *empty_coverage]
    out.parent.mkdir(parents=True,exist_ok=True)
    seen=set();package_counts=defaultdict(int);accounts=set();rows=0
    with tempfile.TemporaryDirectory(prefix='.feature-bundle-',dir=out.parent) as temp:
        stage=Path(temp)/'artifacts'
        stage.mkdir()
        with ExitStack() as stack:
            identity = stack.enter_context(EventIdentityRegistry(Path(temp) / 'identity.sqlite3'))
            writers={}
            for name,fields in csv_fields.items():
                handle=stack.enter_context((stage/f'{name}.csv').open('w',newline='',encoding='utf-8'))
                writers[name]=csv.DictWriter(handle,fieldnames=fields);writers[name].writeheader()
            def formatted(row):return {k:serialize(v) if isinstance(v,(Decimal,datetime)) else v for k,v in row.items()}
            for number,key in enumerate(sorted(requests),1):
                package,player=key;metadata=lookup[key]
                source=load_file(metadata['path']);source.relative_path=metadata['file']
                if source.sha256!=before[f'{package}/{metadata["file"]}']:raise ValueError('Source changed during extraction')
                source_key = f'{package}/{source.source_id}'
                identity.add_account(player, source_key)
                if config.history_mode=="full_history":
                    contexts=[(prepare_history(source,player,metadata['currency'],validation_config,eda_config),None,None)]
                else:
                    windows=((item.cutoff_utc,days) for item in sorted(requests[key],key=lambda r:r.cutoff_utc)
                             for days in config.window_days)
                    contexts=prepare_windows(source,player,metadata['currency'],windows,validation_config,eda_config)
                for view,cutoff,days in contexts:
                    identity.add_events(source_key, zip(view.events.event_id, view.events['_source_record']))
                    baseline_inputs = aggregated.prepare_gap_independent(view, config.funding_sources)
                    observed_start=view.events.timestamp.iloc[0] if len(view.events) else None
                    observed_end=view.events.timestamp.iloc[-1] if len(view.events) else None
                    for gap in config.session_gap_minutes:
                        groups, coverage = extract_observation(view,gap,config,behavioral_config,validation_config,eda_config,
                                                              baseline_inputs=baseline_inputs)
                        identifier=(full_history_observation_id(package,player,observed_start,observed_end,gap)
                            if config.history_mode=="full_history" else observation_id(package,player,cutoff,days,gap))
                        if identifier in seen:raise ValueError('Duplicate observation key')
                        seen.add(identifier)
                        combined={}
                        for name in group_names:
                            if list(groups[name])!=schemas[name]:raise ValueError('Feature schema changed between observations')
                            writers[name].writerow(formatted(dict(observation_id=identifier,**groups[name])))
                            combined.update(groups[name])
                        writers['combined'].writerow(formatted(dict(observation_id=identifier,**combined)))
                        if config.time_series_enabled:
                            if list(coverage) != list(empty_coverage):
                                raise ValueError('Time-series coverage schema changed between observations')
                            writers['time_series_coverage'].writerow(dict(observation_id=identifier, **coverage))
                        writers['observation_index'].writerow(formatted(dict(observation_id=identifier,source_package=package,
                            player_id=player,currency=metadata['currency'],history_mode=config.history_mode,
                            observed_start_utc=observed_start,observed_end_utc=observed_end,
                            observed_span_seconds=(observed_end-observed_start).total_seconds() if observed_start else None,
                            cutoff_utc=cutoff,window_days=days,session_gap_minutes=gap,
                            window_start_inclusive_utc=cutoff-timedelta(days=days) if cutoff else None,
                            window_end_exclusive_utc=cutoff,coverage_status='unverified',observed_event_count=len(view.events),
                            observed_round_count=len(view.rounds))))
                        rows+=1;package_counts[package]+=1
                    accounts.add(key)
                if len(requests)>50 and (number%100==0 or number==len(requests)):
                    print(f'Features: {number}/{len(requests)} accounts; {rows} aligned observations',flush=True)
        if input_snapshot(raw_root,packages)!=before or (cutoff_path is not None and file_sha256(cutoff_path)!=cutoff_hash):
            raise ValueError('Inputs changed during extraction; bundle not published')
        dictionary=dict(schema_version=1,identifier={'name':'observation_id','role':'identifier','use_as_predictor':False},
            metadata_file='observation_index.csv',metadata_role='join/context only; not predictors',
            feature_sets={**schemas,'combined':all_columns},features=definitions,
            zero_and_missing_policy='Zero means an observed empty count/sum; blank means undefined or unavailable. No learned fitting or imputation.',
            money_policy='Native account currency; never pool currencies or REAL/BONUS/MIXED amounts. Retain currency context for later modeling.')
        if config.time_series_enabled:
            dictionary.update(schema_version=2, time_series_coverage={
                'file': 'time_series_coverage.csv', 'role': 'quality and coverage only', 'columns': list(empty_coverage),
            })
            dictionary['zero_and_missing_policy'] = (
                'Zero is an observed numeric result, including empty counts or sums. '
                'Blank means undefined or unavailable. No learned fitting or imputation.'
            )
        (stage/'feature_dictionary.json').write_text(json.dumps(dictionary,indent=2)+'\n')
        period_description=('Every supplied event is included, including the first and last timestamps. There is no cutoff or trailing-day window. Cutoff/window fields in the index are blank. These are full-history descriptive features, not prospective prediction snapshots; histories may differ in duration and their endings may depend on later outcomes.' if config.history_mode=='full_history' else 'Windows are [cutoff - days, cutoff), excluding every event at/after the supplied cutoff. External cutoffs must be selected by the researcher; no last-event or outcome-based anchor is inferred.')
        group_files = ', '.join(f'{name}.csv' for name in group_names)
        coverage_description = (
            'time_series_coverage.csv records row-aligned sequence eligibility and coverage diagnostics. '
            'The time-series characteristics are exploratory descriptions of recorded sequences. '
            'Explicit-cutoff filtering establishes timestamp scope; source availability remains unverified.\n\n'
            if config.time_series_enabled else ''
        )
        (stage/'README.md').write_text(f'''# Feature export: {config.history_mode}

Merged packages: {', '.join(packages)}. Accounts: {len(accounts)}. Aligned observations: {rows}.

The feature sets share observation_id and identical row order. combined.csv is the exact union of {group_files}. Funding categories are separate column prefixes. No labels, filenames, SE suffixes, player IDs, source-package names or currency strings are predictor columns. Do not use observation_id as a predictor.

Join observation_index.csv for player, source package, currency, actual observed first/last timestamps and session-gap context. This metadata is not a feature set. {period_description} Features are independent of future target definitions.

Coverage and withdrawal accounting remain unverified. All money is in native account units and separated by funding; the single merged file does not make amounts in different currencies comparable. No exposure-normalized rates assume unobserved dates were inactive. Status/self-exclusion counts and balance-derived measures are excluded from the baseline. Empty observed counts/sums are zero; undefined means, insufficient follow-up and unavailable bonus totals are blank.

Loss and win definitions, partial response denominators, and long-gap deposit links follow the reviewed behavioral configuration. Responses use only observations in the selected period; missing follow-up at its end remains truncated. Grouped loss runs and response sessions use the same session rules as EDA.

{coverage_description}feature_dictionary.json lists group membership, roles, units and definitions. provenance.json records hashes and configuration. Verify artifact hashes before loading a bundle. Future evaluation must account for repeated players, overlapping windows and session-gap variants rather than treating rows as independent train/test samples. No target labels, predictive models, scalers or imputers are fitted here.
''')
        artifacts={p.name:file_sha256(p) for p in sorted(stage.iterdir())}
        provenance=dict(schema_version=3,created_at_utc=datetime.now(timezone.utc).isoformat(),scope='Descriptive full-history features; not prospective prediction snapshots' if config.history_mode=='full_history' else 'Explicit-cutoff features; no model or target construction',
            history_mode=config.history_mode,ignored_configuration_fields=['window_days'] if config.history_mode=='full_history' else [],
            packages=packages,accounts=len(accounts),observations=rows,observations_by_package=dict(package_counts),
            raw_input_sha256=before,cutoff_file_sha256=cutoff_hash,cutoff_source=str(cutoff_path) if cutoff_path is not None else None,
            feature_configuration=config.to_dict(),validation_configuration={k:str(v) if isinstance(v,Decimal) else v for k,v in asdict(validation_config).items()},
            eda_configuration=eda_config.to_dict(),behavioral_configuration=behavioral_config.to_dict(),
            runtime_versions={'python':platform.python_version(),'pandas':pd.__version__,'numpy':np.__version__},
            identity_scope='Requested accounts; union of admitted source records across windows',
            feature_counts={**{k:len(v) for k,v in schemas.items()},'combined':len(all_columns)},
            source_readmes={package:dataset.source_readmes for package,dataset in datasets.items()},
            source_code_sha256={str(p.relative_to(Path(__file__).parents[1])):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(__file__).parents[1].rglob('*.py'))},
            artifacts_sha256=artifacts)
        if method_metadata is not None:
            provenance['time_series'] = method_metadata
        (stage/'provenance.json').write_text(json.dumps(provenance,indent=2,default=serialize)+'\n')
        publish_feature_bundle(stage, out)
    return provenance
