# Initial data validation

Validation only; no clinical interpretation or training readiness inferred

Histories: 10; events: 49,973. No monetary amounts are combined across currencies.

## File comparison

| File | Currency | Events | ROUND | Complete ROUND | UTC range |
|---|---|---:|---:|---:|---|
| 1640806322.csv | EUR | 361 | 354 | 354 | 2026-09-17T12:23:18+00:00 to 2026-10-13T08:56:03+00:00 |
| 1640814137.csv | EUR | 806 | 798 | 798 | 2026-10-05T08:52:45+00:00 to 2026-10-05T12:06:20+00:00 |
| 1641129890.csv | EUR | 1649 | 1630 | 1630 | 2026-09-23T05:03:00+00:00 to 2026-10-22T09:33:26+00:00 |
| 1641219359.csv | EUR | 2592 | 2572 | 2572 | 2026-09-24T15:50:02+00:00 to 2026-10-11T18:05:47+00:00 |
| 1641690386.csv | EUR | 4464 | 4358 | 4358 | 2026-10-02T21:04:35+00:00 to 2026-10-23T22:59:21+00:00 |
| 1641693866.csv | EUR | 12613 | 12523 | 12523 | 2026-10-02T22:24:26+00:00 to 2026-10-29T04:05:14+00:00 |
| 1641722642.csv | BRL | 465 | 454 | 454 | 2026-10-03T10:08:24+00:00 to 2026-10-24T07:50:25+00:00 |
| 1641734618.csv | EUR | 205 | 202 | 202 | 2026-10-03T15:09:18+00:00 to 2026-10-03T15:59:13+00:00 |
| 3114842473.csv | EUR | 25411 | 25327 | 25327 | 2026-09-23T06:58:47+00:00 to 2026-10-30T01:36:16+00:00 |
| 3116001652.csv | BRL | 1407 | 1403 | 1403 | 2026-10-05T21:25:32+00:00 to 2026-10-05T23:37:52+00:00 |

## Event types

| Type | Count |
|---|---:|
| BalanceCorrection | 2 |
| DepositWithdraw | 153 |
| FreeRound | 12 |
| GameAction:bet | 11 |
| GameAction:terminal | 1 |
| GameAction:win | 70 |
| ROUND | 49621 |
| UpdateBonusBalance | 87 |
| UpdateFreebetsAwarded | 1 |
| selfexclusevOn | 15 |

## Findings

Counts refer to affected rows/transitions per rule; the same row can trigger multiple rules.

| Rule | Count |
|---|---:|
| ambiguous_game_action | 82 |
| balance_transition_mismatch | 2849 |
| missing_balance | 1 |
| mixed_funding_unsplit | 7 |
| unknown_event_type | 4 |

## Per-file findings

### 1640806322.csv

Manifest checks: {'sha256': True, 'events': True, 'completed_rounds': True, 'bytes': True, 'player_id': True, 'nullable_balance_events': True, 'negative_balance_events': True}. Known wallet issue pending: True.

Missing cells (including structurally inapplicable fields): {'player_id': 0, 'event_id': 0, 'event_order': 0, 'timestamp': 0, 'event_type': 0, 'game_id': 6, 'bet_amount': 7, 'win_amount': 6, 'amount': 357, 'balance_after': 1, 'funding_source': 7}

- warning: unknown_event_type = 3; example event_order values: 1, 3, 361.
- diagnostic: missing_balance = 1; example event_order values: 361.
- diagnostic: balance_transition_mismatch = 158; example event_order values: 9, 12, 13, 15, 17, 19, 22, 24, 25, 27.

### 1640814137.csv

Manifest checks: {'sha256': True, 'events': True, 'completed_rounds': True, 'bytes': True, 'player_id': True, 'nullable_balance_events': True, 'negative_balance_events': True}. Known wallet issue pending: True.

Missing cells (including structurally inapplicable fields): {'player_id': 0, 'event_id': 0, 'event_order': 0, 'timestamp': 0, 'event_type': 0, 'game_id': 6, 'bet_amount': 8, 'win_amount': 6, 'amount': 801, 'balance_after': 0, 'funding_source': 8}


### 1641129890.csv

Manifest checks: {'sha256': True, 'events': True, 'completed_rounds': True, 'bytes': True, 'player_id': True, 'nullable_balance_events': True, 'negative_balance_events': True}. Known wallet issue pending: True.

Missing cells (including structurally inapplicable fields): {'player_id': 0, 'event_id': 0, 'event_order': 0, 'timestamp': 0, 'event_type': 0, 'game_id': 19, 'bet_amount': 19, 'win_amount': 19, 'amount': 1633, 'balance_after': 0, 'funding_source': 19}

- diagnostic: balance_transition_mismatch = 223; example event_order values: 69, 70, 75, 76, 98, 99, 126, 127, 250, 251.

### 1641219359.csv

Manifest checks: {'sha256': True, 'events': True, 'completed_rounds': True, 'bytes': True, 'player_id': True, 'nullable_balance_events': True, 'negative_balance_events': True}. Known wallet issue pending: True.

Missing cells (including structurally inapplicable fields): {'player_id': 0, 'event_id': 0, 'event_order': 0, 'timestamp': 0, 'event_type': 0, 'game_id': 16, 'bet_amount': 20, 'win_amount': 16, 'amount': 2578, 'balance_after': 0, 'funding_source': 20}

- warning: mixed_funding_unsplit = 1; example event_order values: 603.
- diagnostic: balance_transition_mismatch = 2; example event_order values: 467, 468.

### 1641690386.csv

Manifest checks: {'sha256': True, 'events': True, 'completed_rounds': True, 'bytes': True, 'player_id': True, 'nullable_balance_events': True, 'negative_balance_events': True}. Known wallet issue pending: True.

Missing cells (including structurally inapplicable fields): {'player_id': 0, 'event_id': 0, 'event_order': 0, 'timestamp': 0, 'event_type': 0, 'game_id': 29, 'bet_amount': 97, 'win_amount': 38, 'amount': 4437, 'balance_after': 0, 'funding_source': 97}

- warning: ambiguous_game_action = 77; example event_order values: 2239, 2240, 2241, 2242, 2243, 2244, 2245, 2246, 2265, 2266.
- diagnostic: balance_transition_mismatch = 587; example event_order values: 432, 437, 438, 444, 445, 446, 448, 452, 453, 456.

### 1641693866.csv

Manifest checks: {'sha256': True, 'events': True, 'completed_rounds': True, 'bytes': True, 'player_id': True, 'nullable_balance_events': True, 'negative_balance_events': True}. Known wallet issue pending: True.

Missing cells (including structurally inapplicable fields): {'player_id': 0, 'event_id': 0, 'event_order': 0, 'timestamp': 0, 'event_type': 0, 'game_id': 90, 'bet_amount': 90, 'win_amount': 90, 'amount': 12524, 'balance_after': 0, 'funding_source': 90}

- diagnostic: balance_transition_mismatch = 1314; example event_order values: 2886, 2887, 2888, 2889, 2890, 2900, 2901, 2904, 2906, 2913.

### 1641722642.csv

Manifest checks: {'sha256': True, 'events': True, 'completed_rounds': True, 'bytes': True, 'player_id': True, 'nullable_balance_events': True, 'negative_balance_events': True}. Known wallet issue pending: True.

Missing cells (including structurally inapplicable fields): {'player_id': 0, 'event_id': 0, 'event_order': 0, 'timestamp': 0, 'event_type': 0, 'game_id': 10, 'bet_amount': 11, 'win_amount': 10, 'amount': 457, 'balance_after': 0, 'funding_source': 11}

- warning: mixed_funding_unsplit = 1; example event_order values: 346.

### 1641734618.csv

Manifest checks: {'sha256': True, 'events': True, 'completed_rounds': True, 'bytes': True, 'player_id': True, 'nullable_balance_events': True, 'negative_balance_events': True}. Known wallet issue pending: True.

Missing cells (including structurally inapplicable fields): {'player_id': 0, 'event_id': 0, 'event_order': 0, 'timestamp': 0, 'event_type': 0, 'game_id': 2, 'bet_amount': 3, 'win_amount': 2, 'amount': 204, 'balance_after': 0, 'funding_source': 3}


### 3114842473.csv

Manifest checks: {'sha256': True, 'events': True, 'completed_rounds': True, 'bytes': True, 'player_id': True, 'nullable_balance_events': True, 'negative_balance_events': True}. Known wallet issue pending: True.

Missing cells (including structurally inapplicable fields): {'player_id': 0, 'event_id': 0, 'event_order': 0, 'timestamp': 0, 'event_type': 0, 'game_id': 76, 'bet_amount': 82, 'win_amount': 79, 'amount': 25336, 'balance_after': 0, 'funding_source': 82}

- warning: unknown_event_type = 1; example event_order values: 6428.
- warning: mixed_funding_unsplit = 4; example event_order values: 5660, 5818, 5819, 13943.
- warning: ambiguous_game_action = 5; example event_order values: 6427, 6428, 9589, 9590, 9591.
- diagnostic: balance_transition_mismatch = 450; example event_order values: 204, 206, 210, 211, 212, 214, 215, 219, 220, 221.

### 3116001652.csv

Manifest checks: {'sha256': True, 'events': True, 'completed_rounds': True, 'bytes': True, 'player_id': True, 'nullable_balance_events': True, 'negative_balance_events': True}. Known wallet issue pending: True.

Missing cells (including structurally inapplicable fields): {'player_id': 0, 'event_id': 0, 'event_order': 0, 'timestamp': 0, 'event_type': 0, 'game_id': 4, 'bet_amount': 4, 'win_amount': 4, 'amount': 1404, 'balance_after': 0, 'funding_source': 4}

- warning: mixed_funding_unsplit = 1; example event_order values: 25.
- diagnostic: balance_transition_mismatch = 115; example event_order values: 67, 71, 72, 74, 76, 78, 80, 81, 83, 84.

## Metadata checks

No metadata mismatches detected.

Duplicate event IDs: 0; players in multiple files: 0.

## Interpretation and limitations

All source files are preserved. Status is absent. Player IDs are original numeric account IDs according to the provider notes; they are not anonymized identifiers. Times are UTC; history completeness is unproven. EUR and BRL remain separate.

MIXED rounds are retained as a distinct funding category; their REAL/BONUS allocation is unavailable. FreeRound credits are recorded in win_amount, not amount. GameAction events are retained and excluded from complete-round eligibility. BalanceCorrection, GameAction:terminal and UpdateFreebetsAwarded have unresolved semantics and remain unknown warnings. Missing freebet amounts are not zero. Activity after self-exclusion is not treated as an error or a clinical diagnosis.

Balance mismatches are heuristic diagnostics, not evidence of missing transactions. No initial wallet is inferred, and unknown-event deltas are skipped. The manifest explicitly states training_ready=false, source_admission=false and wallet_reconciliation_verified=false.

## Proposed EDA next steps

1. Agree on observation cutoffs and trailing 7/14/30-day windows, using only events within each window. Confirm partial-window coverage; do not infer inactivity before the observed history.
2. Describe eligible ROUND activity by player, currency and REAL/BONUS funding. Report ambiguous-event exclusions alongside all summaries.
3. Configure a session inactivity gap, large-win definition, loss-run rules and deposit-response horizon before calculating behavioral measures. Use chronological order and explicit tie handling.
4. Plot activity, stakes and deposits over time; then inspect session trends and pre-exclusion activity descriptively. Keep future target labels separate from features.
5. Prototype aggregated, loss-to-deposit and win-response features only after these definitions are reviewed. Defer predictive models, tsfresh/catch22, PrefixSpan and HMM.

## Reproducibility

Runtime: {'python': '3.12.16', 'pandas': '3.1.1', 'numpy': '2.5.4'}. Configuration and source SHA-256 values are recorded in validation.json.
