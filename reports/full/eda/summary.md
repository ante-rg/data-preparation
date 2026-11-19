# Descriptive EDA

Analyzed **5478 of 5478 histories**, containing **11,090,881 eligible rounds**.

UTC timestamps; currencies are preserved when known and otherwise explicitly UNKNOWN; REAL, BONUS and MIXED stay separate. No balance-derived behavior, risk scores or predictive models.

Observation start: first available event (inclusive). End: last available event (included). An explicit end is exclusive. History completeness is unverified; observed endpoints do not establish continuous coverage.

![Coverage and session sensitivity](figures/overview.png)

## Initial observations

- 5468 analyzed histories have UNKNOWN currency; monetary summaries are per account only.
- 5205 histories have missing bonus-adjustment amounts; full bonus-credit/debit totals are unavailable.
- Player 1614377131 contributes 38,981 rounds (0.4% of eligible rounds). Pooled event summaries would disproportionately reflect this history.
- Histories with rounds have 1–427 recorded round-active UTC days; calendar spans should not be treated as equally observed exposure.
- Total sessions by inactivity threshold: 15 minutes: 112276; 30 minutes: 108901; 60 minutes: 91266. These are sensitivity results, not a selected optimal threshold.

## Coverage

| Player | Currency | Events in scope | Eligible rounds | Round-active UTC days | Calendar days spanned |
|---|---|---:|---:|---:|---:|
| 1507227117 | UNKNOWN | 290 | 279 | 3 | 826 |
| 1510630529 | UNKNOWN | 2681 | 2554 | 6 | 926 |
| 1517304501 | UNKNOWN | 2376 | 2349 | 6 | 914 |
| 1519742877 | UNKNOWN | 4451 | 4372 | 3 | 845 |
| 1523272165 | UNKNOWN | 2690 | 2517 | 12 | 891 |
| 1529541793 | UNKNOWN | 676 | 642 | 2 | 806 |
| 1530080769 | UNKNOWN | 3153 | 2975 | 5 | 601 |
| 1531036869 | UNKNOWN | 3140 | 3094 | 9 | 753 |
| 1531127813 | UNKNOWN | 2234 | 1953 | 15 | 776 |
| 1535235249 | UNKNOWN | 833 | 698 | 4 | 360 |
| 1535347125 | UNKNOWN | 1595 | 1337 | 9 | 801 |
| 1535481649 | UNKNOWN | 463 | 353 | 6 | 843 |
| 1537577825 | UNKNOWN | 329 | 218 | 4 | 818 |
| 1537776325 | UNKNOWN | 4780 | 4471 | 24 | 822 |
| 1538120717 | UNKNOWN | 2520 | 2364 | 12 | 815 |
| 1538450621 | UNKNOWN | 3466 | 3418 | 8 | 720 |
| 1539152977 | UNKNOWN | 4836 | 4687 | 16 | 798 |
| 1542143533 | UNKNOWN | 2638 | 2477 | 6 | 647 |
| 1543188089 | UNKNOWN | 1774 | 1730 | 2 | 714 |
| 1543191165 | UNKNOWN | 553 | 547 | 4 | 251 |
| 1543209245 | UNKNOWN | 12877 | 12616 | 13 | 811 |
| 1543837529 | UNKNOWN | 813 | 667 | 4 | 807 |
| 1544249905 | UNKNOWN | 2314 | 2178 | 6 | 799 |
| 1544364581 | UNKNOWN | 22137 | 21907 | 26 | 602 |
| 1546261641 | UNKNOWN | 633 | 521 | 7 | 726 |
| 1548961329 | UNKNOWN | 938 | 898 | 8 | 663 |
| 1558859737 | UNKNOWN | 2432 | 2347 | 19 | 693 |
| 1559215285 | UNKNOWN | 2644 | 2491 | 10 | 699 |
| 1563804929 | UNKNOWN | 1688 | 1525 | 7 | 662 |
| 1566883313 | UNKNOWN | 1169 | 1123 | 4 | 487 |
| 1576222768 | UNKNOWN | 1561 | 1434 | 8 | 579 |
| 1576852024 | UNKNOWN | 1143 | 1028 | 4 | 574 |
| 1586629760 | UNKNOWN | 2286 | 2165 | 12 | 517 |
| 1591556111 | UNKNOWN | 1108 | 1089 | 3 | 245 |
| 1592186120 | UNKNOWN | 2603 | 2417 | 9 | 465 |
| 1594322174 | UNKNOWN | 17907 | 17712 | 23 | 428 |
| 1596075452 | UNKNOWN | 846 | 812 | 2 | 113 |
| 1596335212 | UNKNOWN | 1344 | 1230 | 4 | 42 |
| 1596350372 | UNKNOWN | 2231 | 2191 | 5 | 335 |
| 1596938180 | UNKNOWN | 2335 | 2214 | 5 | 351 |
| 1598209264 | UNKNOWN | 1273 | 1233 | 7 | 284 |
| 1598294364 | UNKNOWN | 5515 | 5274 | 14 | 271 |
| 1598734308 | UNKNOWN | 24369 | 24095 | 70 | 360 |
| 1598929264 | UNKNOWN | 435 | 414 | 3 | 366 |
| 1599450880 | UNKNOWN | 1425 | 1399 | 6 | 319 |
| 1600563479 | UNKNOWN | 5480 | 5359 | 8 | 400 |
| 1601637179 | UNKNOWN | 1312 | 1203 | 4 | 336 |
| 1601718371 | UNKNOWN | 407 | 302 | 4 | 169 |
| 1602395743 | UNKNOWN | 591 | 462 | 4 | 344 |
| 1602768411 | UNKNOWN | 1082 | 1029 | 7 | 160 |

## Round financial summaries

Net result = winnings minus wagers for eligible ROUND events; excludes free-round credits and standalone GameAction events. No cross-currency or cross-funding monetary total is produced.

| Player | Currency | Funding | Rounds | Wagered | Winnings | Net result | Mean stake |
|---|---|---|---:|---:|---:|---:|---:|---:|
| 1507227117 | UNKNOWN | BONUS | 123 | 24.60 | 14.56 | -10.04 | 0.20 |
| 1507227117 | UNKNOWN | REAL | 156 | 79.80 | 39.82 | -39.98 | 0.51 |
| 1510630529 | UNKNOWN | BONUS | 1597 | 1198.40 | 1100.49 | -97.91 | 0.75 |
| 1510630529 | UNKNOWN | MIXED | 2 | 1.00 | 0.00 | -1.00 | 0.50 |
| 1510630529 | UNKNOWN | REAL | 955 | 233.55 | 213.19 | -20.36 | 0.24 |
| 1517304501 | UNKNOWN | BONUS | 600 | 342.25 | 204.23 | -138.02 | 0.57 |
| 1517304501 | UNKNOWN | MIXED | 2 | 0.45 | 0.00 | -0.45 | 0.22 |
| 1517304501 | UNKNOWN | REAL | 1747 | 1274.65 | 923.20 | -351.45 | 0.73 |
| 1519742877 | UNKNOWN | BONUS | 1463 | 3140.50 | 2496.70 | -643.80 | 2.15 |
| 1519742877 | UNKNOWN | MIXED | 3 | 8.00 | 7.50 | -0.50 | 2.67 |
| 1519742877 | UNKNOWN | REAL | 2906 | 4130.45 | 3671.10 | -459.35 | 1.42 |
| 1523272165 | UNKNOWN | BONUS | 2156 | 1371.60 | 944.12 | -427.48 | 0.64 |
| 1523272165 | UNKNOWN | MIXED | 9 | 10.45 | 9.58 | -0.87 | 1.16 |
| 1523272165 | UNKNOWN | REAL | 352 | 365.83 | 90.65 | -275.18 | 1.04 |
| 1529541793 | UNKNOWN | BONUS | 612 | 1306.20 | 1233.39 | -72.81 | 2.13 |
| 1529541793 | UNKNOWN | MIXED | 2 | 2.25 | 0.00 | -2.25 | 1.12 |
| 1529541793 | UNKNOWN | REAL | 28 | 48.80 | 4.00 | -44.80 | 1.74 |
| 1530080769 | UNKNOWN | BONUS | 272 | 68.93 | 37.83 | -31.10 | 0.25 |
| 1530080769 | UNKNOWN | MIXED | 1 | 0.65 | 0.19 | -0.46 | 0.65 |
| 1530080769 | UNKNOWN | REAL | 2702 | 849.38 | 449.96 | -399.42 | 0.31 |
| 1531036869 | UNKNOWN | BONUS | 801 | 699.35 | 508.62 | -190.73 | 0.87 |
| 1531036869 | UNKNOWN | MIXED | 1 | 1.20 | 0.00 | -1.20 | 1.20 |
| 1531036869 | UNKNOWN | REAL | 2292 | 1460.59 | 1235.83 | -224.76 | 0.64 |
| 1531127813 | UNKNOWN | BONUS | 805 | 1234.47 | 716.51 | -517.96 | 1.53 |
| 1531127813 | UNKNOWN | MIXED | 13 | 11.80 | 2.10 | -9.70 | 0.91 |
| 1531127813 | UNKNOWN | REAL | 1135 | 2984.06 | 2139.54 | -844.52 | 2.63 |
| 1535235249 | UNKNOWN | BONUS | 560 | 104.85 | 70.53 | -34.32 | 0.19 |
| 1535235249 | UNKNOWN | REAL | 138 | 35.80 | 15.80 | -20.00 | 0.26 |
| 1535347125 | UNKNOWN | BONUS | 1195 | 253.78 | 103.65 | -150.13 | 0.21 |
| 1535347125 | UNKNOWN | MIXED | 1 | 0.75 | 0.00 | -0.75 | 0.75 |
| 1535347125 | UNKNOWN | REAL | 141 | 50.96 | 53.40 | 2.44 | 0.36 |
| 1535481649 | UNKNOWN | BONUS | 61 | 28.70 | 12.64 | -16.06 | 0.47 |
| 1535481649 | UNKNOWN | MIXED | 1 | 0.30 | 0.00 | -0.30 | 0.30 |
| 1535481649 | UNKNOWN | REAL | 291 | 235.00 | 116.11 | -118.89 | 0.81 |
| 1537577825 | UNKNOWN | BONUS | 42 | 8.20 | 3.42 | -4.78 | 0.20 |
| 1537577825 | UNKNOWN | REAL | 176 | 48.40 | 21.98 | -26.42 | 0.28 |
| 1537776325 | UNKNOWN | BONUS | 1982 | 1438.29 | 1163.78 | -274.51 | 0.73 |
| 1537776325 | UNKNOWN | MIXED | 15 | 6.55 | 1.22 | -5.33 | 0.44 |
| 1537776325 | UNKNOWN | REAL | 2474 | 3309.43 | 2886.29 | -423.14 | 1.34 |
| 1538120717 | UNKNOWN | BONUS | 1726 | 898.30 | 726.95 | -171.35 | 0.52 |
| 1538120717 | UNKNOWN | REAL | 638 | 121.40 | 47.82 | -73.58 | 0.19 |
| 1538450621 | UNKNOWN | BONUS | 367 | 291.50 | 172.90 | -118.60 | 0.79 |
| 1538450621 | UNKNOWN | MIXED | 3 | 1.80 | 0.10 | -1.70 | 0.60 |
| 1538450621 | UNKNOWN | REAL | 3048 | 1916.05 | 1708.56 | -207.49 | 0.63 |
| 1539152977 | UNKNOWN | BONUS | 1458 | 368.15 | 300.97 | -67.18 | 0.25 |
| 1539152977 | UNKNOWN | REAL | 3229 | 1284.34 | 1134.17 | -150.17 | 0.40 |
| 1542143533 | UNKNOWN | BONUS | 2389 | 2045.05 | 1925.21 | -119.84 | 0.86 |
| 1542143533 | UNKNOWN | MIXED | 3 | 1.15 | 0.00 | -1.15 | 0.38 |
| 1542143533 | UNKNOWN | REAL | 85 | 49.60 | 35.65 | -13.95 | 0.58 |
| 1543188089 | UNKNOWN | BONUS | 1563 | 559.14 | 368.12 | -191.02 | 0.36 |

## Deposits and withdrawals

Withdrawals are positive magnitudes in this table. Financial flows are not assigned to funding sources from blank fields. Bonus adjustments and free-round bonus credits are separate in transactions.csv. Missing bonus amounts leave full bonus-credit/debit totals blank; observed known-amount subtotals and missing counts are exported explicitly.

| Player | Currency | Deposits | Deposit amount | Withdrawals | Withdrawal amount |
|---|---|---:|---:|---:|---:|
| 1507227117 | UNKNOWN | 2 | 40.00 | 0 | 0.00 |
| 1510630529 | UNKNOWN | 1 | 50.00 | 0 | 0.00 |
| 1517304501 | UNKNOWN | 8 | 340.00 | 0 | 0.00 |
| 1519742877 | UNKNOWN | 11 | 591.00 | 0 | 0.00 |
| 1523272165 | UNKNOWN | 7 | 320.00 | 0 | 0.00 |
| 1529541793 | UNKNOWN | 1 | 50.00 | 0 | 0.00 |
| 1530080769 | UNKNOWN | 17 | 184.00 | 0 | 0.00 |
| 1531036869 | UNKNOWN | 11 | 285.00 | 0 | 0.00 |
| 1531127813 | UNKNOWN | 15 | 850.00 | 0 | 0.00 |
| 1535235249 | UNKNOWN | 1 | 20.00 | 0 | 0.00 |
| 1535347125 | UNKNOWN | 1 | 50.00 | 0 | 0.00 |
| 1535481649 | UNKNOWN | 3 | 120.00 | 0 | 0.00 |
| 1537577825 | UNKNOWN | 2 | 25.00 | 0 | 0.00 |
| 1537776325 | UNKNOWN | 16 | 494.00 | 0 | 0.00 |
| 1538120717 | UNKNOWN | 2 | 100.00 | 0 | 0.00 |
| 1538450621 | UNKNOWN | 13 | 280.00 | 0 | 0.00 |
| 1539152977 | UNKNOWN | 6 | 140.00 | 0 | 0.00 |
| 1542143533 | UNKNOWN | 1 | 50.00 | 0 | 0.00 |
| 1543188089 | UNKNOWN | 1 | 50.00 | 0 | 0.00 |
| 1543191165 | UNKNOWN | 0 | 0.00 | 0 | 0.00 |
| 1543209245 | UNKNOWN | 7 | 182.00 | 1 | 50.00 |
| 1543837529 | UNKNOWN | 1 | 50.00 | 0 | 0.00 |
| 1544249905 | UNKNOWN | 11 | 550.00 | 1 | 80.00 |
| 1544364581 | UNKNOWN | 33 | 1167.00 | 0 | 0.00 |
| 1546261641 | UNKNOWN | 8 | 280.00 | 1 | 60.00 |
| 1548961329 | UNKNOWN | 3 | 250.00 | 0 | 0.00 |
| 1558859737 | UNKNOWN | 11 | 630.00 | 1 | 100.00 |
| 1559215285 | UNKNOWN | 1 | 50.00 | 0 | 0.00 |
| 1563804929 | UNKNOWN | 2 | 180.00 | 0 | 0.00 |
| 1566883313 | UNKNOWN | 0 | 0.00 | 0 | 0.00 |
| 1576222768 | UNKNOWN | 2 | 20.00 | 0 | 0.00 |
| 1576852024 | UNKNOWN | 2 | 20.00 | 0 | 0.00 |
| 1586629760 | UNKNOWN | 5 | 60.00 | 0 | 0.00 |
| 1591556111 | UNKNOWN | 2 | 37.00 | 0 | 0.00 |
| 1592186120 | UNKNOWN | 1 | 30.00 | 0 | 0.00 |
| 1594322174 | UNKNOWN | 105 | 2750.00 | 7 | 1630.00 |
| 1596075452 | UNKNOWN | 0 | 0.00 | 0 | 0.00 |
| 1596335212 | UNKNOWN | 0 | 0.00 | 0 | 0.00 |
| 1596350372 | UNKNOWN | 0 | 0.00 | 0 | 0.00 |
| 1596938180 | UNKNOWN | 0 | 0.00 | 0 | 0.00 |
| 1598209264 | UNKNOWN | 2 | 20.00 | 0 | 0.00 |
| 1598294364 | UNKNOWN | 6 | 110.00 | 1 | 100.00 |
| 1598734308 | UNKNOWN | 72 | 1376.00 | 14 | 1835.00 |
| 1598929264 | UNKNOWN | 1 | 21.00 | 0 | 0.00 |
| 1599450880 | UNKNOWN | 5 | 280.00 | 0 | 0.00 |
| 1600563479 | UNKNOWN | 37 | 860.00 | 0 | 0.00 |
| 1601637179 | UNKNOWN | 0 | 0.00 | 0 | 0.00 |
| 1601718371 | UNKNOWN | 0 | 0.00 | 0 | 0.00 |
| 1602395743 | UNKNOWN | 0 | 0.00 | 0 | 0.00 |
| 1602768411 | UNKNOWN | 3 | 600.00 | 1 | 400.00 |

## Session sensitivity

A new session starts when the eligible-round gap is strictly greater than the configured threshold, or continuity is broken by an unknown/GameAction event or missing event_order span. Financial events do not extend a round session. Equal timestamps retain source order. Durations include pauses and are not continuous play time. Observation and continuity boundaries may truncate sessions.

| Player | Gap (minutes) | Sessions | Median duration (minutes) | Singleton sessions |
|---|---:|---:|---:|---:|
| 1507227117 | 15 | 3 | 8.60 | 1 |
| 1507227117 | 30 | 3 | 8.60 | 1 |
| 1507227117 | 60 | 3 | 8.60 | 1 |
| 1510630529 | 15 | 6 | 6.27 | 0 |
| 1510630529 | 30 | 6 | 6.27 | 0 |
| 1510630529 | 60 | 6 | 6.27 | 0 |
| 1517304501 | 15 | 10 | 8.87 | 0 |
| 1517304501 | 30 | 10 | 8.87 | 0 |
| 1517304501 | 60 | 8 | 6.23 | 0 |
| 1519742877 | 15 | 13 | 12.42 | 0 |
| 1519742877 | 30 | 12 | 11.88 | 0 |
| 1519742877 | 60 | 9 | 12.42 | 0 |
| 1523272165 | 15 | 12 | 10.08 | 0 |
| 1523272165 | 30 | 11 | 10.58 | 0 |
| 1523272165 | 60 | 11 | 10.58 | 0 |
| 1529541793 | 15 | 2 | 20.79 | 0 |
| 1529541793 | 30 | 2 | 20.79 | 0 |
| 1529541793 | 60 | 2 | 20.79 | 0 |
| 1530080769 | 15 | 31 | 7.73 | 1 |
| 1530080769 | 30 | 28 | 7.33 | 1 |
| 1530080769 | 60 | 28 | 7.33 | 1 |
| 1531036869 | 15 | 17 | 13.48 | 1 |
| 1531036869 | 30 | 15 | 22.32 | 0 |
| 1531036869 | 60 | 13 | 34.33 | 0 |
| 1531127813 | 15 | 35 | 3.02 | 0 |
| 1531127813 | 30 | 33 | 3.02 | 0 |
| 1531127813 | 60 | 32 | 2.83 | 0 |
| 1535235249 | 15 | 4 | 13.12 | 0 |
| 1535235249 | 30 | 4 | 13.12 | 0 |
| 1535235249 | 60 | 4 | 13.12 | 0 |
| 1535347125 | 15 | 11 | 5.57 | 0 |
| 1535347125 | 30 | 11 | 5.57 | 0 |
| 1535347125 | 60 | 10 | 7.87 | 0 |
| 1535481649 | 15 | 7 | 1.35 | 1 |
| 1535481649 | 30 | 7 | 1.35 | 1 |
| 1535481649 | 60 | 7 | 1.35 | 1 |
| 1537577825 | 15 | 5 | 2.90 | 0 |
| 1537577825 | 30 | 5 | 2.90 | 0 |
| 1537577825 | 60 | 5 | 2.90 | 0 |
| 1537776325 | 15 | 33 | 8.13 | 1 |
| 1537776325 | 30 | 30 | 10.52 | 1 |
| 1537776325 | 60 | 28 | 10.52 | 1 |
| 1538120717 | 15 | 15 | 7.05 | 0 |
| 1538120717 | 30 | 15 | 7.05 | 0 |
| 1538120717 | 60 | 14 | 9.28 | 0 |
| 1538450621 | 15 | 10 | 5.23 | 1 |
| 1538450621 | 30 | 9 | 3.43 | 1 |
| 1538450621 | 60 | 9 | 3.43 | 1 |
| 1539152977 | 15 | 21 | 4.67 | 0 |
| 1539152977 | 30 | 20 | 5.06 | 0 |

## Exclusions and validation context

Structural, chronological and required-round validation errors exclude the affected history. Missing UpdateBonusBalance amounts instead make full bonus totals unavailable while preserving independent ROUND analyses. Global metadata inconsistencies block all histories; file-specific metadata errors block only their affected histories. Missing manifests or currencies are warnings. UNKNOWN monetary values remain per account without pooled totals. Duplicate IDs across files and players split across files block affected histories. Known balance diagnostics and unresolved event warnings do not block otherwise valid histories. Counts below overlap scopes and must not be added together.

- 1385/1507227117.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 6 rows; scope: bonus_flow_totals.
- 1385/1510630529.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 18 rows; scope: bonus_flow_totals.
- 1385/1510630529.csv: ambiguous_game_action — 1 rows; scope: round_analyses.
- 1385/1510630529.csv: unknown_event_type — 100 rows; scope: round_analyses.
- 1385/1517304501.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 8 rows; scope: bonus_flow_totals.
- 1385/1519742877.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 33 rows; scope: bonus_flow_totals.
- 1385/1519742877.csv: ambiguous_game_action — 18 rows; scope: round_analyses.
- 1385/1523272165.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 50 rows; scope: bonus_flow_totals.
- 1385/1523272165.csv: unknown_event_type — 100 rows; scope: round_analyses.
- 1385/1529541793.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 30 rows; scope: bonus_flow_totals.
- 1385/1530080769SE.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 4 rows; scope: bonus_flow_totals.
- 1385/1530080769SE.csv: ambiguous_game_action — 152 rows; scope: round_analyses.
- 1385/1530080769SE.csv: unknown_event_type — 1 rows; scope: round_analyses.
- 1385/1531036869.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 18 rows; scope: bonus_flow_totals.
- 1385/1531036869.csv: ambiguous_game_action — 10 rows; scope: round_analyses.
- 1385/1531127813.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 135 rows; scope: bonus_flow_totals.
- 1385/1531127813.csv: ambiguous_game_action — 113 rows; scope: round_analyses.
- 1385/1531127813.csv: unknown_event_type — 2 rows; scope: round_analyses.
- 1385/1535235249.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 30 rows; scope: bonus_flow_totals.
- 1385/1535235249.csv: unknown_event_type — 100 rows; scope: round_analyses.
- 1385/1535347125.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 145 rows; scope: bonus_flow_totals.
- 1385/1535347125.csv: unknown_event_type — 102 rows; scope: round_analyses.
- 1385/1535481649.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 3 rows; scope: bonus_flow_totals.
- 1385/1535481649.csv: ambiguous_game_action — 1 rows; scope: round_analyses.
- 1385/1535481649.csv: unknown_event_type — 100 rows; scope: round_analyses.
- 1385/1537577825.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 4 rows; scope: bonus_flow_totals.
- 1385/1537577825.csv: ambiguous_game_action — 3 rows; scope: round_analyses.
- 1385/1537577825.csv: unknown_event_type — 100 rows; scope: round_analyses.
- 1385/1537776325.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 170 rows; scope: bonus_flow_totals.
- 1385/1537776325.csv: ambiguous_game_action — 4 rows; scope: round_analyses.
- 1385/1537776325.csv: unknown_event_type — 101 rows; scope: round_analyses.
- 1385/1538120717.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 45 rows; scope: bonus_flow_totals.
- 1385/1538120717.csv: unknown_event_type — 100 rows; scope: round_analyses.
- 1385/1538450621.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 20 rows; scope: bonus_flow_totals.
- 1385/1538450621.csv: ambiguous_game_action — 6 rows; scope: round_analyses.
- 1385/1539152977.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 33 rows; scope: bonus_flow_totals.
- 1385/1539152977.csv: ambiguous_game_action — 1 rows; scope: round_analyses.
- 1385/1539152977.csv: unknown_event_type — 100 rows; scope: round_analyses.
- 1385/1542143533.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 53 rows; scope: bonus_flow_totals.
- 1385/1542143533.csv: unknown_event_type — 100 rows; scope: round_analyses.
- 1385/1543188089.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 30 rows; scope: bonus_flow_totals.
- 1385/1543188089.csv: ambiguous_game_action — 10 rows; scope: round_analyses.
- 1385/1543191165.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 3 rows; scope: bonus_flow_totals.
- 1385/1543209245.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 234 rows; scope: bonus_flow_totals.
- 1385/1543209245.csv: ambiguous_game_action — 1 rows; scope: round_analyses.
- 1385/1543209245.csv: unknown_event_type — 10 rows; scope: round_analyses.
- 1385/1543837529.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 34 rows; scope: bonus_flow_totals.
- 1385/1543837529.csv: ambiguous_game_action — 6 rows; scope: round_analyses.
- 1385/1543837529.csv: unknown_event_type — 100 rows; scope: round_analyses.
- 1385/1544249905SE.csv: missing_bonus_adjustment_amount; full bonus totals unavailable — 7 rows; scope: bonus_flow_totals.

Validation findings: `{'missing_or_invalid_UpdateBonusBalance_amount': 216496, 'balance_transition_mismatch': 1013611, 'unknown_event_type': 300853, 'unexpected_bet_amount': 133478, 'mixed_funding_unsplit': 8934, 'ambiguous_game_action': 115860, 'missing_balance': 1, 'unexpected_win_amount': 4}`. See [validation report](../validation.md) for examples and known wallet limitations.

## Individual timelines

Showing 20 directory-stratified examples, selecting largest-round histories within each folder (limit 20). All eligible histories remain in the CSV tables. These plots are not a representative sample. Markdown table sections show at most 50 rows; linked CSV tables are complete.

Daily bars include only dates with recorded events. Blank dates have unverified coverage. UTC hours are not local clock time. Dotted vertical lines mark self-exclusion, which is not a clinical diagnosis.

### 1385/1614377131SE.csv — Player 1614377131 (UNKNOWN)

![Player 1614377131 timeline](figures/player_001.png)

### 1385/1615334507SE.csv — Player 1615334507 (UNKNOWN)

![Player 1615334507 timeline](figures/player_002.png)

### 1385/443478943SE.csv — Player 443478943 (UNKNOWN)

![Player 443478943 timeline](figures/player_003.png)

### 1385/583357808SE.csv — Player 583357808 (UNKNOWN)

![Player 583357808 timeline](figures/player_004.png)

### 154/298820386.csv — Player 298820386 (UNKNOWN)

![Player 298820386 timeline](figures/player_005.png)

### 154/301876325.csv — Player 301876325 (UNKNOWN)

![Player 301876325 timeline](figures/player_006.png)

### 154/301957553.csv — Player 301957553 (UNKNOWN)

![Player 301957553 timeline](figures/player_007.png)

### 1641219359.csv — Player 1641219359 (EUR)

![Player 1641219359 timeline](figures/player_008.png)

### 1641690386.csv — Player 1641690386 (EUR)

![Player 1641690386 timeline](figures/player_009.png)

### 1641693866.csv — Player 1641693866 (EUR)

![Player 1641693866 timeline](figures/player_010.png)

### 2440/1597446900SE.csv — Player 1597446900 (UNKNOWN)

![Player 1597446900 timeline](figures/player_011.png)

### 2440/1601726459SE.csv — Player 1601726459 (UNKNOWN)

![Player 1601726459 timeline](figures/player_012.png)

### 2440/1603063779SE.csv — Player 1603063779 (UNKNOWN)

![Player 1603063779 timeline](figures/player_013.png)

### 2716/3074502503SE.csv — Player 3074502503 (UNKNOWN)

![Player 3074502503 timeline](figures/player_014.png)

### 2716/3077495425SE.csv — Player 3077495425 (UNKNOWN)

![Player 3077495425 timeline](figures/player_015.png)

### 2716/3110001211SE.csv — Player 3110001211 (UNKNOWN)

![Player 3110001211 timeline](figures/player_016.png)

### 3114842473.csv — Player 3114842473 (EUR)

![Player 3114842473 timeline](figures/player_017.png)

### 3218/3061479732.csv — Player 3061479732 (UNKNOWN)

![Player 3061479732 timeline](figures/player_018.png)

### 3218/3083182210SE.csv — Player 3083182210 (UNKNOWN)

![Player 3083182210 timeline](figures/player_019.png)

### 3218/3102528478SE.csv — Player 3102528478 (UNKNOWN)

![Player 3102528478 timeline](figures/player_020.png)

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
