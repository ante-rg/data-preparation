"""Recheck historical admission, publication and F0/F1 behavior without writing source data.

Run from the repository root with .venv312/bin/python audit/prior_findings.py.
The only output is aggregate evidence on stdout. Fixtures and exports are temporary.
"""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import shutil
import statistics
from tempfile import TemporaryDirectory
from unittest.mock import patch

from gambling_research import normalization
from gambling_research.behavioral import report as behavioral_report
from gambling_research.behavioral.config import BehavioralConfig
from gambling_research.config import COLUMNS, ValidationConfig
from gambling_research.eda import report as eda_report
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.coverage import blocking_errors, iter_prepared
from gambling_research.features import extraction, io, publication
from gambling_research.features.config import FeatureConfig
from gambling_research.features.cutoffs import load_cutoffs
from gambling_research.features.export import export_features
from gambling_research.features.io import load_feature_set
from gambling_research.loader import load_dataset, load_file
from gambling_research.validation import validate_dataset, validate_file

# Reuse the historical independent event-scan oracle on a new sample and fresh
# outputs. It imports no production feature preparation or extraction code.
from behavior_oracle import behavioral

VALIDATION = ValidationConfig.load(Path('config/validation_v4.toml'))
EDA = EDAConfig.load(Path('config/eda_v4.toml'))
BEHAVIOR = BehavioralConfig.load(Path('config/behavioral.toml'))
FEATURE = FeatureConfig.load(Path('config/features.toml'))
PACKAGES = ('p1', 'p2')
GROUPS = ('baseline', 'loss_deposit', 'win_response')
FUNDS = ('REAL', 'BONUS', 'MIXED')
ORIGIN = datetime(2026, 1, 1, tzinfo=timezone.utc)


def iter_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as handle:
        yield from csv.DictReader(handle)


def read_csv(path):
    return list(iter_csv(path))


def write_csv(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def event(player, order, *, kind='ROUND', event_id=None, stake='2', **overrides):
    round_event = kind == 'ROUND'
    return dict(player_id=player, event_id=event_id or f'{player}-{order}', event_order=order,
                timestamp=(ORIGIN + timedelta(minutes=order)).isoformat(), event_type=kind,
                game_id='g' if round_event else '', bet_amount=stake if round_event else '',
                win_amount='0' if round_event else '', amount='', balance_after='',
                funding_source='REAL' if round_event else '') | overrides


def package(root, name, histories):
    folder = root / name
    mapping = []
    for index, (player, events) in enumerate(histories):
        filename = f'history_{index}.csv'
        mapping.append(dict(file=filename, player_id=player, currency='EUR'))
        write_csv(folder / filename, COLUMNS, events)
    write_csv(folder / 'account_currency.csv', ('file', 'player_id', 'currency'), mapping)
    return folder


def export(root, output, *, options=FEATURE, packages=PACKAGES, cutoffs_path=None):
    cutoffs = load_cutoffs(cutoffs_path) if cutoffs_path else None
    return export_features(root, list(packages), cutoffs, cutoffs_path, output, options,
                           VALIDATION, EDA, BEHAVIOR)


def must_raise(error, text, operation):
    try:
        operation()
    except error as exc:
        assert text in str(exc), str(exc)
    else:
        raise AssertionError(f'Expected {error.__name__}: {text}')


def recheck_admission(scratch):
    raw = scratch / 'identity_inputs'
    p1 = package(raw, 'p1', [('a', [event('a', 1, event_id='overlap')]),
                             ('b', [event('b', 1, event_id='overlap')])])
    data = load_dataset(p1)
    validation = validate_dataset(data, VALIDATION)
    assert validation['overall']['duplicate_event_ids_across_dataset'] == {'overlap': 2}
    assert sum(view is not None for view, _, _ in iter_prepared(data, validation, EDA, VALIDATION)) == 0
    must_raise(ValueError, 'Duplicate event_id',
               lambda: export(raw, scratch / 'duplicate_within', packages=('p1',)))
    (p1 / 'history_1.csv').unlink()
    package(raw, 'p1', [('a', [event('a', 1, event_id='overlap')])])
    package(raw, 'p2', [('b', [event('b', 1, event_id='overlap')])])
    must_raise(ValueError, 'Duplicate event_id', lambda: export(raw, scratch / 'duplicate_cross'))
    package(raw, 'p2', [('a', [event('a', 1, event_id='different')])])
    must_raise(ValueError, 'multiple histories', lambda: export(raw, scratch / 'repeated_account'))

    cutoff_file = scratch / 'cutoffs.csv'
    cutoffs = [dict(source_package=pkg, player_id=player, cutoff_utc=end.isoformat())
               for pkg, player, end in [('p1', 'a', ORIGIN + timedelta(minutes=3)),
                                        ('p1', 'a', ORIGIN + timedelta(minutes=4)),
                                        ('p2', 'b', ORIGIN + timedelta(minutes=3))]]
    write_csv(cutoff_file, ['source_package', 'player_id', 'cutoff_utc'], cutoffs)
    package(raw, 'p2', [('b', [event('b', 1, event_id='unique'), event('b', 3, event_id='overlap')])])
    options = replace(FEATURE, history_mode='explicit_cutoff', window_days=(1, 2))
    manifest = export(raw, scratch / 'window_scope', options=options, cutoffs_path=cutoff_file)
    assert manifest['accounts'] == 2 and manifest['observations'] == 18
    assert manifest['identity_scope'] == 'Requested accounts; union of admitted source records across windows'
    cutoffs[-1]['cutoff_utc'] = (ORIGIN + timedelta(minutes=4)).isoformat()
    write_csv(cutoff_file, ['source_package', 'player_id', 'cutoff_utc'], cutoffs)
    must_raise(ValueError, 'Duplicate event_id',
               lambda: export(raw, scratch / 'window_scope', options=options, cutoffs_path=cutoff_file))

    # A syntactically valid but false optional manifest is an EDA integrity gate.
    # The feature exporter hashes it but currently does not enforce the assertion.
    (p1 / 'manifest.json').write_text(json.dumps({'files': [{'file': 'history_0.csv', 'events': 2}]}))
    data = load_dataset(p1)
    checked = validate_dataset(data, VALIDATION)
    assert checked['players'][0]['manifest_checks'] == {'events': False}
    assert next(iter_prepared(data, checked, EDA, VALIDATION))[0] is None
    assert export(raw, scratch / 'manifest_scope', packages=('p1',))['accounts'] == 1
    print('AUD-03 rejected duplicate IDs and repeated requested accounts. Accepted overlapping records. '
          'Excluded the out-of-window duplicate. Manifest assertions differ from EDA.')

    source = scratch / 'quality.csv'
    write_csv(source, COLUMNS, [event('a', 1, balance_after='10'),
                                event('a', 2, balance_after='malformed'),
                                event('a', 3, balance_after='5'),
                                event('a', 4, kind='FreeRound', bet_amount='unused', win_amount='2', balance_after='7')])
    loaded = load_file(source)
    validation = validate_file(loaded, VALIDATION)
    findings = {item['code']: item['severity'] for item in validation['findings']}
    assert findings == {'invalid_balance_after': 'diagnostic', 'invalid_unused_bet_amount': 'warning'}, findings
    assert validation['complete_rounds'] == 3 and validation['balance_comparable_transitions'] == 1
    view = extraction.prepare_history(loaded, 'a', 'EUR', VALIDATION, EDA)
    predictors = extraction.extract_groups(view, 30, FEATURE, BEHAVIOR, VALIDATION, EDA)
    assert predictors['baseline']['baseline__REAL_rounds'] == 3
    assert predictors['baseline']['baseline__account_free_round_bonus_credit'] == 2
    assert view.events.balance_after.iloc[1] is None
    # A parseable negative value in the same unused field follows a different gate.
    write_csv(source, COLUMNS, [event('a', 1), event('a', 2, kind='FreeRound', bet_amount='-1', win_amount='2')])
    validation = validate_file(load_file(source), VALIDATION)
    assert 'negative_bet_amount' in blocking_errors(validation)
    print('AUD-04 malformed optional balance is diagnostic and removes adjacent wallet comparisons. '
          'A malformed unused bet is a warning. An unused negative bet still blocks admission.')

    for field in ('player_id', 'event_id', 'game_id'):
        row = event('a', 1)
        row[field] = ' \t '
        write_csv(source, COLUMNS, [row])
        loaded = load_file(source)
        validation = validate_file(loaded, VALIDATION)
        assert f'missing_{field}' in blocking_errors(validation) and validation['complete_rounds'] == 0
        assert loaded.raw[field].iloc[0] == ' \t '
    print('AUD-06 whitespace-only player, event and round game IDs independently rejected')

    positive_reset = [event('a', 1, kind='FreeRoundChanged'), event('a', 3), event('a', 4, stake='5')]
    write_csv(source, COLUMNS, positive_reset)
    loaded = load_file(source)
    full = extraction.prepare_history(loaded, 'a', 'EUR', VALIDATION, EDA)
    left = ORIGIN + timedelta(minutes=3)
    window = extraction.prepare_window(loaded, 'a', 'EUR', left + timedelta(days=1), 1, VALIDATION, EDA)
    for observed, expected in ((full, 0), (window, 1)):
        groups = extraction.extract_groups(observed, 30, FEATURE, BEHAVIOR, VALIDATION, EDA)
        loss = groups['loss_deposit']
        assert loss['loss_deposit__REAL_left_censored_loss_runs'] == expected
        assert loss['loss_deposit__REAL_loss_run_rounds'] == 2
        assert loss['loss_deposit__REAL_observed_run_losses'] == 7
    print('AUD-05 the witnessed order-gap reset gives 0 left-censored runs. The sliced left edge gives 1. '
          'Both include 2 losing rounds and loss 7.')

    placements = []
    selected = []
    requests = [(ORIGIN + timedelta(hours=1), 1)] * 2
    parse_time = normalization.timestamp
    with (patch.object(extraction, 'timestamp', side_effect=lambda raw: placements.append(raw) or parse_time(raw)),
          patch.object(normalization, 'timestamp', side_effect=lambda raw: selected.append(raw) or parse_time(raw))):
        assert len(list(extraction.prepare_windows(loaded, 'a', 'EUR', requests, VALIDATION, EDA))) == 2
    assert (len(placements), len(selected)) == (3, 12)
    print('AUD-09 3 source placement parses plus 12 selected-event parses across two overlapping windows')

    write_csv(source, COLUMNS, [
        event('a', 1, stake='2'), event('a', 2, kind='GameAction:win', win_amount='999'),
        event('a', 3, stake='5'), event('a', 4, kind='BalanceCorrection', amount='99'),
        event('a', 5, kind='DepositWithdraw', amount='10'), event('a', 6, stake='30', funding_source='MIXED'),
        event('a', 7, kind='FreeRound', win_amount='15'), event('a', 8, stake='11'),
    ])
    view = extraction.prepare_history(load_file(source), 'a', 'EUR', VALIDATION, EDA)
    opt_in = replace(FEATURE, time_series_enabled=True)
    groups, coverage = extraction.extract_observation(view, 30, opt_in, BEHAVIOR, VALIDATION, EDA)
    baseline = groups['baseline']
    assert baseline['baseline__REAL_total_wagered'] == 18
    assert baseline['baseline__MIXED_total_wagered'] == 30
    assert baseline['baseline__REAL_total_winnings'] == baseline['baseline__MIXED_total_winnings'] == 0
    assert baseline['baseline__account_deposit_amount'] == 10
    assert baseline['baseline__account_free_round_bonus_credit'] == 15
    assert coverage['eligible_rounds'] == 4 and coverage['round_sessions'] == 3 and coverage['round_blocks'] == 4
    assert coverage['residual_game_action_events'] == coverage['configured_barrier_events'] == 1
    assert [coverage[f'{fund}_rounds'] for fund in FUNDS] == [3, 0, 1]
    print('AUD-08 the financial predictors exclude the residual payout and adjustment, which count as '
          'barriers. MIXED stays a separate round. Deposit and free-spin payout remain separate.')


def publication_checks(scratch):
    raw = scratch / 'publish_inputs'
    folder = package(raw, 'p1', [('a', [event('a', 1)])])
    out = scratch / 'features'
    first = export(raw, out, packages=('p1',))
    pinned = publication.feature_bundle_directory(out)
    package(raw, 'p1', [('a', [event('a', 1, stake='9')])])
    os_replace = publication.os.replace

    def replace_with_failure(source, target):
        if target == out / publication.CURRENT:
            raise RuntimeError('injected commit failure')
        return os_replace(source, target)

    with patch.object(publication.os, 'replace', side_effect=replace_with_failure):
        must_raise(RuntimeError, 'injected commit failure', lambda: export(raw, out, packages=('p1',)))
    assert publication.feature_bundle_directory(out) == pinned
    for name, hash_value in first['artifacts_sha256'].items():
        assert hashlib.sha256((pinned / name).read_bytes()).hexdigest() == hash_value
    assert load_feature_set(out, 'baseline')[0]['baseline__REAL_total_wagered'].tolist() == [2] * 3

    other_raw = scratch / 'concurrent_publish_inputs'
    package(other_raw, 'p1', [('a', [event('a', 1, stake='13')])])
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(export, source, out, packages=('p1',)) for source in (raw, other_raw)]
        for job in jobs:
            job.result()
    assert len(list((out / publication.GENERATIONS).iterdir())) == 3
    assert all(len(set(load_feature_set(generation, 'baseline')[0]['baseline__REAL_total_wagered'])) == 1
               for generation in (out / publication.GENERATIONS).iterdir())
    assert load_feature_set(out, 'baseline')[0]['baseline__REAL_total_wagered'].tolist() in ([9] * 3, [13] * 3)

    flat = scratch / 'legacy_flat'
    flat.mkdir()
    for artifact in pinned.iterdir():
        shutil.copyfile(artifact, flat / artifact.name)
    assert publication.feature_bundle_directory(flat) == flat
    fresh = [event('a', 1, stake='9'), event('a', 2, stake='9', timestamp=event('a', 1)['timestamp'])]
    package(raw, 'p1', [('a', fresh)])
    verify_path = io._verified

    def concurrently_migrate(directory, provenance, filename):
        path = verify_path(directory, provenance, filename)
        # Resume the reader exactly after the old artifact hash was checked.
        if directory == flat and filename == 'baseline.csv':
            export(raw, flat, packages=('p1',))
        return path

    with patch.object(io, '_verified', side_effect=concurrently_migrate):
        predictors, metadata = load_feature_set(flat, 'baseline')
    assert predictors['baseline__REAL_total_wagered'].tolist() == [18] * 3
    assert metadata['observed_round_count'].tolist() == ['1'] * 3
    new_predictors, new_metadata = load_feature_set(flat, 'baseline')
    assert new_predictors.equals(predictors) and new_metadata['observed_round_count'].tolist() == ['2'] * 3
    print('AUD-07 in the first migration, the reader returned the new baseline (18 wagered) '
          'with old metadata (1 observed round) after hashing the old baseline (2 wagered).')

    dataset = load_dataset(folder)
    result = validate_dataset(dataset, VALIDATION)
    hashes = eda_report.snapshot(folder)
    eda_out = scratch / 'eda'
    no_plots = replace(EDA, max_player_plots=0)
    eda_report.write_eda(dataset, result, no_plots, VALIDATION, eda_out, folder, hashes)
    behavioral_out = scratch / 'behavioral'
    behavioral_report.write_behavioral(dataset, result, no_plots, BEHAVIOR, behavioral_out, folder, hashes)
    for destination, artifact, module, call, failure_point in (
        (eda_out, 'tables/round_financials.csv', eda_report,
         lambda: eda_report.write_eda(dataset, result, no_plots, VALIDATION, eda_out, folder, hashes), 'player_tables'),
        (behavioral_out, 'summary.csv', behavioral_report,
         lambda: behavioral_report.write_behavioral(dataset, result, no_plots, BEHAVIOR, behavioral_out, folder, hashes),
         'behavioral_tables'),
    ):
        provenance = (destination / 'provenance.json').read_bytes()
        original = (destination / artifact).read_bytes()
        with patch.object(module, failure_point, side_effect=RuntimeError('injected calculation failure')):
            must_raise(RuntimeError, 'injected calculation failure', call)
        assert (destination / 'provenance.json').read_bytes() == provenance
        assert len((destination / artifact).read_bytes()) < len(original)
    print('AUD-07 an interrupted feature commit preserves the prior verified bundle. Two writers publish coherent '
          'generations. EDA and behavioral report interruptions retain stale provenance beside truncated CSV.')


def baseline_oracle(events, gap):
    """Derive the conventional predictors directly from CSV records and Decimal statistics."""
    by_funding = defaultdict(list)
    flows = defaultdict(list)
    deposit_times = []
    sessions = []
    previous_order = None
    boundary = False
    for event_row in events:
        kind = event_row['event_type']
        order = int(event_row['event_order'])
        stamp = datetime.fromisoformat(event_row['timestamp'])
        boundary |= (previous_order is not None and order != previous_order + 1 or
                     kind not in VALIDATION.known_event_types or kind.startswith('GameAction:') or
                     kind in EDA.additional_continuity_break_types)
        previous_order = order
        if kind == 'ROUND':
            bets = Decimal(event_row['bet_amount'])
            wins = Decimal(event_row['win_amount'])
            by_funding[event_row['funding_source']].append((stamp.date(), event_row['game_id'], bets, wins))
            if not sessions or boundary or (stamp - sessions[-1][1]).total_seconds() > 60 * gap:
                sessions.append([stamp, stamp])
            else:
                sessions[-1][1] = stamp
            boundary = False
        if kind == 'DepositWithdraw':
            amount = Decimal(event_row['amount'])
            flow = 'deposit' if amount > 0 else 'withdrawal' if amount < 0 else 'zero_transaction'
            flows[flow].append(abs(amount))
            if amount > 0:
                deposit_times.append(stamp)
        if kind in ('WithdrawalReserved', 'WithdrawalCancelled'):
            flow = 'withdrawal_reserved' if kind == 'WithdrawalReserved' else 'withdrawal_cancelled'
            flows[flow].append(abs(Decimal(event_row['amount'])))
        if kind == 'UpdateBonusBalance':
            assert event_row['amount']
            amount = Decimal(event_row['amount'])
            flows['bonus_credit' if amount > 0 else 'bonus_debit'].append(abs(amount))
        if kind == 'FreeRound':
            flows['free_round_bonus_credit'].append(Decimal(event_row['win_amount']))
    duration = [(last - first).total_seconds() for first, last in sessions]
    account = dict(sessions=len(sessions), mean_session_elapsed_seconds=statistics.mean(duration) if duration else None,
                   median_session_elapsed_seconds=statistics.median(duration) if duration else None,
                   total_session_elapsed_seconds=sum(duration), deposit_active_days=len({d.date() for d in deposit_times}),
                   mean_deposit_gap_seconds=statistics.mean((b-a).total_seconds() for a, b in zip(deposit_times, deposit_times[1:]))
                   if len(deposit_times) > 1 else None, zero_transaction_count=len(flows['zero_transaction']),
                   missing_bonus_amount_count=0)
    for flow in ('deposit', 'withdrawal', 'withdrawal_reserved', 'withdrawal_cancelled'):
        account[f'{flow}_amount'] = sum(flows[flow])
        account[f'{flow}_count'] = len(flows[flow])
    for flow in ('bonus_credit', 'bonus_debit'):
        account[flow] = account[f'{flow}_observed'] = sum(flows[flow])
    account['free_round_bonus_credit'] = sum(flows['free_round_bonus_credit'])
    result = {f'baseline__account_{key}': value for key, value in account.items()}
    for funding in FUNDS:
        area = by_funding[funding]
        bets = [row[2] for row in area]
        wins = [row[3] for row in area]
        days = len({row[0] for row in area})
        values = dict(rounds=len(area), recorded_active_days=days, observed_games=len({row[1] for row in area}),
                      total_wagered=sum(bets), total_winnings=sum(wins), net_gambling_result=sum(wins) - sum(bets),
                      mean_stake=statistics.mean(bets) if bets else None, min_stake=min(bets, default=None),
                      max_stake=max(bets, default=None), std_stake_sample=statistics.stdev(bets) if len(bets) > 1 else None,
                      losing_rounds=sum(win < bet for bet, win in zip(bets, wins)),
                      winning_rounds=sum(win > bet for bet, win in zip(bets, wins)),
                      break_even_rounds=sum(win == bet for bet, win in zip(bets, wins)),
                      rounds_per_recorded_active_day=len(bets) / days if days else None)
        result.update({f'baseline__{funding}_{key}': value for key, value in values.items()})
    return result


def agrees(expected, actual, *, floating=False):
    if expected is None:
        return actual == ''
    if not actual:
        return False
    value = Decimal(actual)
    if not floating and not isinstance(expected, float):
        return abs(value - expected) <= max(abs(value), 1) * Decimal('1e-25')
    return abs(value - Decimal(str(expected))) <= max(abs(value), 1) * Decimal('1e-11')


def sample_packages(raw, staged, reference):
    result = {}
    for pkg in PACKAGES:
        source = raw / pkg
        mapping = sorted(read_csv(source / 'account_currency.csv'),
                         key=lambda item: ((source / item['file']).stat().st_size, item['file']))
        selected = []
        quarter = len(mapping) // 4
        for ix in range(4):
            stratum = mapping[ix * quarter:(ix + 1) * quarter if ix < 3 else len(mapping)]
            for currency_group in ('EUR', 'OTHER'):
                candidates = [m for m in stratum if (m['currency'] == 'EUR') == (currency_group == 'EUR')]
                selected.extend(sorted(candidates, key=lambda item: hashlib.sha256(
                    f"f0f1-nov24/{pkg}/{item['file']}".encode()).digest())[:2])
        destination = staged / pkg
        for item in selected:
            original = source / item['file']
            target = destination / item['file']
            target.parent.mkdir(parents=True, exist_ok=True)
            assert hashlib.sha256(original.read_bytes()).hexdigest() == reference[f"{pkg}/{item['file']}"]
            shutil.copyfile(original, target)
            result[pkg, item['player_id']] = item
        write_csv(destination / 'account_currency.csv', list(mapping[0]), selected)
    return result


def verify_published_observation_scope(index, raw):
    assert len(index) == 30000
    assert all(row['history_mode'] == 'full_history' and row['coverage_status'] == 'unverified'
               and all(row[field] == '' for field in ('cutoff_utc', 'window_start_inclusive_utc',
                                                       'window_end_exclusive_utc')) for row in index)
    spans = [float(row['observed_span_seconds']) / 86400 for row in index]
    print('AUD-01 all published index rows use full histories with unverified coverage and blank cutoffs. '
          'The shortest, median and longest spans in days are',
          *(round(span, 3) for span in (min(spans), statistics.median(spans), max(spans))))
    for pkg in PACKAGES:
        contract = (raw / pkg / 'README.md').read_text()
        assert 'v4' in contract.splitlines()[0]
        for source_semantics in ('Our calculation, not a source field', 'at the time of the reserve (the request)',
                                 'our computed row', "at the position of the round's last row"):
            assert source_semantics in contract
        recorded = json.loads((Path('reports/v4') / pkg / 'validation.json').read_text())['players']
        mismatch_count = sum(row['file'].endswith('SE.csv') != ('selfexclusevOn' in row['event_types'])
                             for row in recorded)
        print('AUD-11 stored validation for', pkg, 'shows', mismatch_count,
              'filename/event activation disagreements and a minimum of',
              min(row['complete_rounds'] for row in recorded), 'eligible rounds.')
    print('AUD-02 the v4 contracts confirm derived rounds, funding, reconciliation and withdrawal timing policies.')


def legacy_comparison(scratch):
    original_raw = Path('data/raw')
    stored = Path('data/processed/features')
    manifest = json.loads((stored / 'provenance.json').read_text())
    for name, digest in manifest['artifacts_sha256'].items():
        assert hashlib.sha256((stored / name).read_bytes()).hexdigest() == digest
    source = scratch / 'sample'
    sample = sample_packages(original_raw, source, manifest['raw_input_sha256'])
    first = scratch / 'f0f1'
    second = scratch / 'f0f1f2'
    state = export(source, first)
    export(source, second, options=replace(FEATURE, time_series_enabled=True))
    assert state['feature_counts'] == dict(baseline=63, loss_deposit=78, win_response=42, combined=183)
    assert set(state['runtime_versions']) == {'python', 'numpy', 'pandas'}
    for file in (*GROUPS, 'observation_index'):
        assert (first / f'{file}.csv').read_bytes() == (second / f'{file}.csv').read_bytes()
    meta = read_csv(first / 'observation_index.csv')
    keys = {r['observation_id'] for r in meta}
    stored_index = read_csv(stored / 'observation_index.csv')
    assert [r for r in stored_index if r['observation_id'] in keys] == meta
    verify_published_observation_scope(stored_index, original_raw)
    current = {r['observation_id']: r for r in read_csv(first / 'combined.csv')}
    prior = {r['observation_id']: r for r in iter_csv(stored / 'combined.csv') if r['observation_id'] in keys}
    assert current.keys() == prior.keys() == keys
    new_dictionary = json.loads((first / 'feature_dictionary.json').read_text())['features']
    old_dictionary = json.loads((stored / 'feature_dictionary.json').read_text())['features']
    assert new_dictionary.keys() == old_dictionary.keys()
    changed_units = {k: (old_dictionary[k]['unit'], new_dictionary[k]['unit']) for k in new_dictionary
                     if new_dictionary[k] != old_dictionary[k]}
    for key, (old, new) in changed_units.items():
        assert old == 'count' and new == 'native_account_currency'
        assert old_dictionary[key] | {'unit': new} == new_dictionary[key]
    assert set(changed_units) == {f'baseline__account_{field}' for field in (
        'deposit_amount', 'withdrawal_amount', 'withdrawal_reserved_amount', 'withdrawal_cancelled_amount',
        'bonus_credit', 'bonus_debit', 'bonus_credit_observed', 'bonus_debit_observed', 'free_round_bonus_credit')}
    counts = Counter()
    snapshot_differences = Counter()
    by_account = defaultdict(list)
    for row in meta:
        by_account[row['source_package'], row['player_id']].append(row)
    for key, item in sample.items():
        events = read_csv(original_raw / key[0] / item['file'])
        counts['raw_events'] += len(events)
        for meta_row in by_account[key]:
            row_id = meta_row['observation_id']
            gap = float(meta_row['session_gap_minutes'])
            actual = current[row_id]
            for name, value in actual.items():
                if value != prior[row_id][name]:
                    snapshot_differences[name] += 1
            baseline = baseline_oracle(events, gap)
            assert set(baseline) == {f for f in actual if f.startswith('baseline__')}
            for name, expected in baseline.items():
                assert agrees(expected, actual[name]), name
                counts['F0 cells'] += 1
            metrics = behavioral(events, gap)
            for name, value in actual.items():
                if name.startswith(('loss_deposit__', 'win_response__')):
                    funding, field = name.split('__', 1)[1].split('_', 1)
                    expected = metrics.get(funding, {}).get(field, None if 'mean_' in field else 0)
                    assert agrees(expected, value, floating='mean_' in field), (name, expected, value)
                    counts['F1 cells'] += 1
    assert not snapshot_differences, dict(snapshot_differences)
    print('The raw oracle and stored snapshot agree with the current F0/F1 export.', dict(counts), len(sample),
          'accounts,', len(meta), 'observations,', len({m['currency'] for m in sample.values()}), 'currencies.')
    print('Enabling F2 preserves the existing feature groups and observation index byte-for-byte.')
    print('AUD-10 corrected monetary units for', ', '.join(sorted(changed_units)))


def main():
    with TemporaryDirectory(prefix='ante-prior-audit-') as directory:
        scratch = Path(directory)
        recheck_admission(scratch)
        publication_checks(scratch)
        legacy_comparison(scratch)


if __name__ == '__main__':
    main()
