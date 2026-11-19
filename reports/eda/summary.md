# Descriptive EDA

Analyzed **10 of 10 histories**, containing **49,621 eligible rounds**.

UTC timestamps; original account currencies; REAL, BONUS and MIXED stay separate. No balance-derived behavior, risk scores or predictive models.

Observation start: first available event (inclusive). End: last available event (included). An explicit end is exclusive. History completeness is unverified; observed endpoints do not establish continuous coverage.

![Coverage and session sensitivity](figures/overview.png)

## Initial observations

- Player 3114842473 contributes 25,327 rounds (51.0% of eligible rounds). Pooled event summaries would disproportionately reflect this history.
- Histories with rounds have 1–15 recorded round-active UTC days; calendar spans should not be treated as equally observed exposure.
- Total sessions by inactivity threshold: 15 minutes: 77; 30 minutes: 63; 60 minutes: 58. These are sensitivity results, not a selected optimal threshold.

## Coverage

| Player | Currency | Events in scope | Eligible rounds | Round-active UTC days | Calendar days spanned |
|---|---|---:|---:|---:|---:|
| 1640806322 | EUR | 361 | 354 | 1 | 27 |
| 1640814137 | EUR | 806 | 798 | 1 | 1 |
| 1641129890 | EUR | 1649 | 1630 | 4 | 30 |
| 1641219359 | EUR | 2592 | 2572 | 3 | 18 |
| 1641690386 | EUR | 4464 | 4358 | 4 | 22 |
| 1641693866 | EUR | 12613 | 12523 | 7 | 28 |
| 1641722642 | BRL | 465 | 454 | 2 | 22 |
| 1641734618 | EUR | 205 | 202 | 1 | 1 |
| 3114842473 | EUR | 25411 | 25327 | 15 | 38 |
| 3116001652 | BRL | 1407 | 1403 | 1 | 1 |

## Round financial summaries

Net result = winnings minus wagers for eligible ROUND events; excludes free-round credits and standalone GameAction events. No cross-currency or cross-funding monetary total is produced.

| Player | Currency | Funding | Rounds | Wagered | Winnings | Net result | Mean stake |
|---|---|---|---:|---:|---:|---:|---:|---:|
| 1640806322 | EUR | BONUS | 354 | 395.00 | 938.80 | 543.80 | 1.12 |
| 1640814137 | EUR | BONUS | 33 | 32.40 | 14.80 | -17.60 | 0.98 |
| 1640814137 | EUR | REAL | 765 | 959.75 | 848.00 | -111.75 | 1.25 |
| 1641129890 | EUR | REAL | 1630 | 1237.70 | 1182.89 | -54.81 | 0.76 |
| 1641219359 | EUR | BONUS | 1263 | 805.95 | 748.40 | -57.55 | 0.64 |
| 1641219359 | EUR | MIXED | 1 | 1.20 | 0.00 | -1.20 | 1.20 |
| 1641219359 | EUR | REAL | 1308 | 1368.70 | 1097.14 | -271.56 | 1.05 |
| 1641690386 | EUR | BONUS | 209 | 80.50 | 55.60 | -24.90 | 0.39 |
| 1641690386 | EUR | REAL | 4149 | 6655.10 | 6289.20 | -365.90 | 1.60 |
| 1641693866 | EUR | BONUS | 48 | 47.10 | 22.00 | -25.10 | 0.98 |
| 1641693866 | EUR | REAL | 12475 | 11149.35 | 9001.62 | -2147.73 | 0.89 |
| 1641722642 | BRL | BONUS | 85 | 34.00 | 16.88 | -17.12 | 0.40 |
| 1641722642 | BRL | MIXED | 1 | 0.40 | 0.00 | -0.40 | 0.40 |
| 1641722642 | BRL | REAL | 368 | 10834.00 | 10157.40 | -676.60 | 29.44 |
| 1641734618 | EUR | BONUS | 12 | 11.80 | 6.00 | -5.80 | 0.98 |
| 1641734618 | EUR | REAL | 190 | 94.80 | 44.80 | -50.00 | 0.50 |
| 3114842473 | EUR | BONUS | 4763 | 2016.18 | 2015.92 | -0.26 | 0.42 |
| 3114842473 | EUR | MIXED | 4 | 1.10 | 0.20 | -0.90 | 0.28 |
| 3114842473 | EUR | REAL | 20560 | 19799.87 | 18162.26 | -1637.61 | 0.96 |
| 3116001652 | BRL | BONUS | 625 | 450.95 | 374.45 | -76.50 | 0.72 |
| 3116001652 | BRL | MIXED | 1 | 6.25 | 0.00 | -6.25 | 6.25 |
| 3116001652 | BRL | REAL | 777 | 271.45 | 244.27 | -27.18 | 0.35 |

## Deposits and withdrawals

Withdrawals are positive magnitudes in this table. Financial flows are not assigned to funding sources from blank fields. Bonus adjustments and free-round bonus credits are separate in transactions.csv.

| Player | Currency | Deposits | Deposit amount | Withdrawals | Withdrawal amount |
|---|---|---:|---:|---:|---:|
| 1640806322 | EUR | 0 | 0.00 | 0 | 0.00 |
| 1640814137 | EUR | 1 | 86.00 | 0 | 0.00 |
| 1641129890 | EUR | 13 | 282.00 | 3 | 227.00 |
| 1641219359 | EUR | 2 | 186.00 | 0 | 0.00 |
| 1641690386 | EUR | 10 | 738.00 | 3 | 660.00 |
| 1641693866 | EUR | 60 | 2148.00 | 0 | 0.00 |
| 1641722642 | BRL | 6 | 677.00 | 0 | 0.00 |
| 1641734618 | EUR | 1 | 50.00 | 0 | 0.00 |
| 3114842473 | EUR | 51 | 1611.00 | 1 | 100.00 |
| 3116001652 | BRL | 2 | 80.00 | 0 | 0.00 |

## Session sensitivity

A new session starts when the eligible-round gap is strictly greater than the configured threshold, or continuity is broken by an unknown/GameAction event or missing event_order span. Financial events do not extend a round session. Equal timestamps retain source order. Durations include pauses and are not continuous play time. Observation and continuity boundaries may truncate sessions.

| Player | Gap (minutes) | Sessions | Median duration (minutes) | Singleton sessions |
|---|---:|---:|---:|---:|
| 1640806322 | 15 | 1 | 30.73 | 0 |
| 1640806322 | 30 | 1 | 30.73 | 0 |
| 1640806322 | 60 | 1 | 30.73 | 0 |
| 1640814137 | 15 | 2 | 71.01 | 0 |
| 1640814137 | 30 | 1 | 170.78 | 0 |
| 1640814137 | 60 | 1 | 170.78 | 0 |
| 1641129890 | 15 | 4 | 66.43 | 0 |
| 1641129890 | 30 | 4 | 66.43 | 0 |
| 1641129890 | 60 | 4 | 66.43 | 0 |
| 1641219359 | 15 | 5 | 56.33 | 0 |
| 1641219359 | 30 | 4 | 60.53 | 0 |
| 1641219359 | 60 | 4 | 60.53 | 0 |
| 1641690386 | 15 | 20 | 16.04 | 0 |
| 1641690386 | 30 | 18 | 16.04 | 0 |
| 1641690386 | 60 | 18 | 16.04 | 0 |
| 1641693866 | 15 | 17 | 34.25 | 0 |
| 1641693866 | 30 | 13 | 53.00 | 0 |
| 1641693866 | 60 | 10 | 60.50 | 0 |
| 1641722642 | 15 | 5 | 41.85 | 0 |
| 1641722642 | 30 | 3 | 68.85 | 0 |
| 1641722642 | 60 | 3 | 68.85 | 0 |
| 1641734618 | 15 | 2 | 10.24 | 0 |
| 1641734618 | 30 | 1 | 45.97 | 0 |
| 1641734618 | 60 | 1 | 45.97 | 0 |
| 3114842473 | 15 | 20 | 19.28 | 0 |
| 3114842473 | 30 | 17 | 28.93 | 0 |
| 3114842473 | 60 | 15 | 62.40 | 0 |
| 3116001652 | 15 | 1 | 122.05 | 0 |
| 3116001652 | 30 | 1 | 122.05 | 0 |
| 3116001652 | 60 | 1 | 122.05 | 0 |

## Exclusions and validation context

Any validation error excludes that history. Any metadata inconsistency blocks all histories conservatively until resolved. Duplicate IDs across files and players split across files block affected histories. Known balance diagnostics and unresolved event warnings do not block otherwise valid histories. Counts below overlap scopes and must not be added together.

- 1640806322.csv: unknown_event_type — 3 rows; scope: round_analyses.
- 1641690386.csv: ambiguous_game_action — 77 rows; scope: round_analyses.
- 3114842473.csv: ambiguous_game_action — 5 rows; scope: round_analyses.

Validation findings: `{'unknown_event_type': 4, 'missing_balance': 1, 'balance_transition_mismatch': 2849, 'mixed_funding_unsplit': 7, 'ambiguous_game_action': 82}`. See [validation report](../validation.md) for examples and known wallet limitations.

## Individual timelines

Daily bars include only dates with recorded events. Blank dates have unverified coverage. UTC hours are not local clock time. Dotted vertical lines mark self-exclusion, which is not a clinical diagnosis.

### Player 1640806322 (EUR)

![Player 1640806322 timeline](figures/player_001.png)

### Player 1640814137 (EUR)

![Player 1640814137 timeline](figures/player_002.png)

### Player 1641129890 (EUR)

![Player 1641129890 timeline](figures/player_003.png)

### Player 1641219359 (EUR)

![Player 1641219359 timeline](figures/player_004.png)

### Player 1641690386 (EUR)

![Player 1641690386 timeline](figures/player_005.png)

### Player 1641693866 (EUR)

![Player 1641693866 timeline](figures/player_006.png)

### Player 1641722642 (BRL)

![Player 1641722642 timeline](figures/player_007.png)

### Player 1641734618 (EUR)

![Player 1641734618 timeline](figures/player_008.png)

### Player 3114842473 (EUR)

![Player 3114842473 timeline](figures/player_009.png)

### Player 3116001652 (BRL)

![Player 3116001652 timeline](figures/player_010.png)

## Tables and definitions

CSV tables retain exact decimal monetary values. Sample stake standard deviation uses n−1 and is blank for fewer than two rounds. Empty statistics and zero-duration session rates are blank, not zero. round_intervals.csv omits pairs crossing continuity barriers; deposit_intervals.csv records observed deposit gaps even across unverified spans. No empty calendar bins are filled. Hourly counts describe recorded eligible rounds by UTC clock hour, not exposure-adjusted rates.

The primary session gap is 30 minutes; every configured gap is exported for comparison. Session IDs are local to player and gap; join using file, player_id, currency, gap_minutes and session_id. Financial session summaries retain funding categories.

- [coverage.csv](tables/coverage.csv)
- [exclusions.csv](tables/exclusions.csv)
- [daily_activity.csv](tables/daily_activity.csv)
- [hourly_activity.csv](tables/hourly_activity.csv)
- [round_intervals.csv](tables/round_intervals.csv)
- [round_financials.csv](tables/round_financials.csv)
- [transactions.csv](tables/transactions.csv)
- [deposit_intervals.csv](tables/deposit_intervals.csv)
- [sessions.csv](tables/sessions.csv)
- [session_financials.csv](tables/session_financials.csv)
- [session_sensitivity.csv](tables/session_sensitivity.csv)

## Next research decisions

Review temporal coverage and session sensitivity before choosing a session default or sampling frequency. Confirm GameAction, BalanceCorrection and freebet semantics, and MIXED allocations with the provider. Then define configurable loss runs, significant wins and response horizons before behavioral-response EDA. Trailing 7/14/30-day features, sequential mining, automated time-series features, HMM fitting and predictive models remain deferred.

## Reproducibility

[Provenance](provenance.json) records source and supporting-file hashes, both configurations, runtime versions, exclusions context and the generated artifact list. Validation is recomputed on the current input snapshot; old validation reports are not trusted. Reports with skipped histories are partial descriptive outputs, not a readiness approval.
