# F1 session-based hand-crafted behavioral features

26 November 2026

`F1/session-behavior-v1` is implemented, published and independently verified on the exact 240-account Training pilot. The owner accepted F0 and authorized this bounded F1 adaptation. The owner accepted this F1 generation and authorized the bounded F2 experiment. The common session and link keys, source hashes, fixed FX snapshot, split manifest and F0 reference were checked at entry. [F1 contract](f1_session_contract.md)

## Implementation

| Component | Scope |
| --- | --- |
| `f1_inputs.py` | Resolves authenticated common session, gaming-block, and context positions against one admitted source history. |
| `f1_state_core.py` | Observed loss runs and reset/censor diagnostics. Configured 10-round stake and intensity windows, exact 10× significant-win classification with positive stake, and maximum gross payout multiple. |
| `f1_financial.py` | Distinct within-session deposit and observed bonus-credit relations, using each financial event once against its visible losing prefix. Coverage identifies compatible follow-up and same-block comparisons. |
| `f1_transition.py` | Absolute changes in comparable F1 state fields and direct terminal-loss relations on eligible adjacent common links. |
| `f1_legacy_mapping.py`, `f1_readiness.py`, `audit/f1_session_pilot.py` | Exact 120-definition legacy mapping, per-feature descriptive analysis, and bounded publication using the corrected family publisher. |

The 156 state columns are 99 play and response summaries and 57 within-session financial descriptors. The 213 transition columns are 147 signed endpoint changes and 66 direct adjacent-link features. The mapping has 108 activity-scope adaptations, nine diagnostic relocations, and three replacements. Six adapted definitions also map to a separate adjacent-link field. The dictionary and both coverage tables retain the individual formulas, denominators, null rules, and funding scope.

Gross payout and stake are compared before rounding. Observed loss amounts use positive native Decimal magnitudes and the frozen FX converter. Signed monetary changes are differences of unrounded endpoints with ordinary half-up export. Response windows may overlap and share rounds. Same-timestamp event ordering is preserved. A credit is an observed positive balance adjustment. Independent award identity, timing, usage and settlement evidence remain unavailable. The outputs describe observed associations.

## Training results

The pilot admitted 697,402 events and 693,343 eligible rounds, with 19 financial-only sessions. Exact ordered keys match 2,083 states and 1,807 eligible transitions from 1,843 common candidates. There are 103 state and 20 transition diagnostic columns. The generation manifest SHA-256 is `0de6e8ec7743be1889b5b318d5b7399b9e4dce04348fcc506fab0bf9d506efaf`. Preparation, analysis, publication and verified read-back took **12.01 seconds**, with **375,180 KiB** peak RSS and **2,078,197 bytes** across the generation. [Run statistics](../data/processed/session_common/f1-pilot-v1/run_statistics.json)

| Matrix | Rows × predictors | Available cells | Null cells | Published zeros | Constant columns among available values | All-null columns |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| State | 2,083 × 156 | 201,263 | 123,685 | 148,948 | 20 | 13 |
| Transition | 1,807 × 213 | 164,112 | 220,779 | 115,394 | 29 | 31 |

| Observed association | Events | Positive sessions or links | Positive accounts | Events with compatible subsequent gaming |
| --- | ---: | ---: | ---: | ---: |
| Within-session deposit | 648 | 239 | 82 | 647 |
| Within-session bonus credit | 453 | 187 | 95 | 452 |
| Adjacent-link deposit | 443 | 443 | 106 | 430 |
| Adjacent-link bonus credit | 689 | 607 | 174 | 689 |

The 1,807 link rows include 1,725 eligible terminal prefixes, 63 observed non-loss refutations, and 19 origins without an eligible round. Thirty-six common candidates were structurally unavailable. The financial scan stopped at the first destination round for 1,280 links, a deposit reset for 443, and the observed destination boundary for two. There were 587 in-session deposits and 94 in-session credits without an eligible losing prefix. Of the origin-to-event REAL deposit delays, the within-session median was 122 seconds by event, 149 seconds with equal weight per evaluated session, and 179 seconds with equal weight per evaluated account. The analysis records finite denominators and weighted elapsed distributions for each relation and funding. Weighted quantiles use the empirical inverse CDF, giving each evaluated group unit total weight. The eligible-link representation permits long recorded gaps, with event timing interpreted as elapsed time in the supplied histories.

REAL provided 363,839 complete loss windows and 7,053 complete win windows. BONUS provided 223,376 and 4,495, respectively. All 461 MIXED blocks had at most ten rounds. All 439 MIXED loss triggers and seven MIXED win triggers had truncated follow-up. There were zero flagged invalid calculations or nonfinite published cells. The analytical report includes per-feature distributions, opportunity coverage, bonus source classes, follow-up reasons and exploratory redundancy. Its screen at 30 paired values flags absolute Pearson correlation of at least 0.98 or exact equality in at least 99% of pairs. It identified 113 state pairs and 46 transition pairs. Feature membership follows the approved definitions. [Analytical report](../data/processed/session_common/f1-pilot-v1/.current/analysis.json) · [Legacy mapping](../data/processed/session_common/f1-pilot-v1/.current/legacy_mapping.json)

## Verification and reproduction

The complete integration suite passed 358 tests. A final focused run passed ten F1 cases alongside 18 family-publication tests. The cases cover exact loss arithmetic, timestamp ties, debit and payout exclusion, deposit reset ordering, financial-only destinations, long intervals, barriers, ten-round windows, zero stakes, funding changes, unavailable FX, adjacency and origin predictor invariance. All seven accepted F0 payload hashes and 80 earlier hashes matched after the run. [Integration log](../data/processed/session_common/f1_integration_tests.txt) · [Focused check log](../data/processed/session_common/f1_focused_tests.txt)

The independent audit replayed six Training histories with 23,092 events, 145 states and 136 transitions. It matched 51,588 feature cells and 1,160 selected coverage cells, including 15 monetary changes that distinguish rounding after subtraction. Three independent synthetic cases added 24 manually derived checks. The audit verified all four ordered-key tables, seven payload hashes, 120 legacy mappings, 5,904 distribution checks, 12 prevalence groups and 24 event-weighted timing means. No material findings remain. [Independent audit](../reports/session_foundation/f1_independent_verification.json) · [Replay script](../audit/f1_session_oracle.py)

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 data/processed/session_common/.venv/bin/python \
  -m audit.f1_session_pilot --out data/processed/session_common/f1-pilot-replay
```

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 data/processed/session_common/.venv/bin/python \
  -m audit.f1_session_oracle --out data/processed/session_common/f1-independent-replay.json
```

AUD-01, AUD-02 and AUD-11 remain open for prospective work. The retrospective pilot supports no clinical classification or causal conclusion. The approved F2 adaptation is recorded in the [F2 contract](f2_session_contract.md).
