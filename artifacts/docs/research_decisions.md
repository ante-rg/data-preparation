# EDA review and agreed research definitions

Decisions recorded on 2026-11-19. This document distinguishes implemented descriptive analysis from definitions reserved for later behavioral analysis. No predictive models or clinical labels are introduced.

## Implemented descriptive EDA

- Retain session inactivity thresholds of 15, 30 and 60 minutes. No primary threshold is selected.
- Anchor each player's retrospective windows to their last recorded event after any explicit global observation bounds.
- Describe 7/14/30-day windows as `(anchor - days, anchor]`. Include all events tied at the anchor and exclude events exactly at the left boundary. The anchor can be a financial or self-exclusion event, leaving no recorded rounds in the window.
- Preserve REAL, BONUS and MIXED separately and keep all monetary summaries per player/currency. The new accounts have UNKNOWN currency; this does not imply a shared unit.
- Leave coverage unverified. The first-to-last recorded span is not continuous observed exposure, and a long span does not establish a complete window. Empty observed-round counts are not proof of inactivity.
- Replace routine event-pair exports with compact round/deposit gap distributions. Event-level interval exports remain available using `export_event_intervals=true`.

These endpoint-anchored windows are retrospective descriptions. History endings may depend on exclusions, data selection or later outcomes; they must not silently become prospective prediction cutoffs. Future prediction experiments require separately designed cutoffs and target horizons.

## Coverage and session review

Source: the completed 5,478-history EDA under `reports/full`, before changing the export format. These descriptive counts remain comparable in the compact rerun.

| Quantity | Result |
|---|---:|
| Histories | 5,478 |
| Recorded events | 11,770,667 |
| Eligible ROUND events | 11,090,881 |
| Median recorded round-active UTC days | 4 |
| Middle 50% of recorded round-active days | 2–7 |
| Median calendar days between recorded endpoints, inclusive | 92 |
| Middle 50% of calendar spans | 28–332 days |
| Histories spanning at least 30 calendar days | 4,076 |
| Histories with at most 7 recorded round-active days | 4,195 |
| Session counts at 15 / 30 / 60 minutes | 112,276 / 108,901 / 91,266 |
| Histories whose session count changes from 15 to 30 minutes | 1,492 |
| Histories whose session count changes from 30 to 60 minutes | 1,227 |
| Histories with identical session counts at all three gaps | 3,477 |

The sensitivity results support retaining all thresholds for exploration. They do not identify a correct threshold. Session boundaries also depend on unknown/GameAction continuity breaks, so these counts are not determined by the inactivity threshold alone.

## Agreed behavioral EDA definitions

The definitions below are recorded in `config/behavioral.toml` and are consumed by the separate behavioral EDA command implemented on 2026-11-24. Predictive feature extraction remains deferred.

- A losing complete round has `win_amount < bet_amount`. A break-even round is non-losing.
- A loss run resets at a non-losing round, a deposit, a session boundary or a funding-source change. Ambiguous events always break continuity. Evaluate session-dependent results separately at all three inactivity thresholds.
- A significant win provisionally means gross `win_amount >= 10 * bet_amount` for positive-stake complete rounds. Zero-stake rounds are reported separately; do not divide by zero or classify all positive zero-stake winnings as 10× wins.
- Patterns are descriptive and do not establish harmful gambling.
- Response analysis will use the next 10 eligible rounds only, within the same funding source and session, stopping at ambiguous events. Report truncated follow-up rather than treating it as a full response window. No additional 30-minute response horizon is selected. The behavioral EDA command now implements these bounded response measurements.

Before sequential mining or HMM work, review representative sequences and define discrete encodings, fitting partitions and observation boundaries. Future feature fitting and learned transformations must remain separate from labels and testing data.

## Compact rerun verification

The run under `reports/compact` includes all 5,478 histories and 11,090,881 eligible rounds. It writes 10,956 gap-summary rows and 16,434 retrospective window-coverage rows. EDA artifacts total approximately 105 MiB versus 1,996 MiB previously, a 94.75% reduction. The existing full-detail exports were left intact.

| Retrospective window | Histories | Recorded span reaches window start | No recorded rounds in window |
|---|---:|---:|---:|
| 7 days | 5,478 | 4,521 | 326 |
| 14 days | 5,478 | 4,418 | 247 |
| 30 days | 5,478 | 4,046 | 170 |

All window coverage remains unverified, including the histories whose recorded span reaches the window start. Zero recorded rounds do not prove inactivity. Window financial round counts reconcile to window coverage; longer nested windows contain at least as many recorded rounds as shorter ones.

All nine pre-existing compact/session tables (coverage, daily activity, hourly activity, round financials, transactions, sessions, session financials, session sensitivity and exclusions) are byte-identical to the earlier full run. Raw input hashes are unchanged. All 53 automated tests pass on Python 3.12.16.


## Behavioral EDA implementation (2026-11-24)

The user selected behavioral EDA followed by review before feature extraction. For loss-to-deposit associations, the next deposit may be linked regardless of elapsed time, provided there is no intervening non-loss, funding/session boundary in the observed round sequence, or continuity break. A new observed session ends the earlier run; a deposit before that new session can still be linked across an idle gap. The deposit resets the run. Links beyond the inactivity threshold are flagged separately and are not described as same-session play cycles.

The positive `DepositWithdraw` definition is unchanged; withdrawal cancellations, balance corrections and provider reconciliation rows are not deposits. Continued-play cycles require the first subsequent complete round after the deposit to retain the preceding losing round's funding and round session. Stake change after a linked deposit compares that first subsequent stake with the last losing round's stake. An elapsed-time association is not evidence that losses caused a deposit.

Behavioral EDA is calculated separately for retrospective 7/14/30-day contexts, 15/30/60-minute session gaps, currencies and funding sources. All computations and response follow-up stay inside each context. Every context is truncated before calculation, and no prediction targets or filename-derived SE labels are used.

Loss-run lengths and losses are observed quantities. Runs without a witnessed reset at the left boundary are left-censored; runs still open at the observation end are right-censored. The summaries retain these counts rather than claiming all observed runs are complete.

For each losing-round or significant-win trigger:

- A complete response means the next 10 observed eligible rounds were available in the same contiguous funding block and session. It does not prove continuous source-history coverage. A funding switch stops the response even if activity later returns to the original funding source.
- Complete and truncated follow-up have separate counts and stake-change means. Zero-follow-up triggers are truncated and have undefined response means.
- Mean subsequent stake relative to trigger stake is `mean_post_stake / trigger_stake - 1`. Values are fractions: 1.0 means a 100% increase. Positive trigger stakes are required.
- Paired pre/post stake comparisons additionally require 10 preceding rounds in the same block. The change is `post_stake_sum / pre_stake_sum - 1`; zero preceding sums are undefined.
- Paired intensity change is `pre_elapsed_seconds / post_elapsed_seconds - 1` for equal counts. Both durations must be positive; simultaneous timestamps do not produce infinite rates.
- Deposit timing is reported only for deposits observed between a trigger and the last round of a complete response. Absence in that span does not prove no later deposit.

Deposits reset loss runs but do not by themselves terminate response windows; the agreed response stops remain session, funding and continuity boundaries. Triggers and windows can overlap. The results are descriptive and should not be treated as independent causal observations.

`summary.csv` contains per-account/window/gap/funding statistics. `examples.csv` is capped at 100 cases per package, selected in deterministic file order from per-context longest runs and highest-multiple wins; these examples are for inspection and are not representative. All CSV outputs remain outside Git.


### Completed behavioral EDA review package

Both v4 packages were processed using the agreed definitions. P1 includes 4,532 histories, 65,082 summary rows and 100 illustrative cases; p2 includes 5,468 histories, 72,966 summary rows and 100 illustrative cases. Outputs are approximately 17 MiB and 19 MiB respectively. No unbounded event-pair exports are produced.

Round counts reconcile to the existing retrospective financial/coverage EDA at every window, funding source and session gap. Every observed losing round belongs to one observed loss run; complete and truncated response counts partition all triggers. Ten real accounts were independently checked against their source records, in addition to synthetic boundary and leakage tests. Raw hashes remain unchanged. All 76 tests pass.

Review [p1](../reports/v4/p1/behavioral/summary.md) and [p2](../reports/v4/p2/behavioral/summary.md), especially the examples and truncated-follow-up denominators, before implementing predictive feature extraction. Counts overlap across window and session settings and are not independent observations.


## Feature-extraction export design

The user approved one merged p1/p2 row grid, with funding categories represented in separate columns, and four feature exports: aggregated baseline, loss-to-deposit, win response, and their exact union. All exports share the same observation IDs. Source package and identifiers remain metadata; p1 and p2 are not automatically interpreted as training/test partitions.

For feature extraction the user chose an explicit per-player cutoff input file, not retrospective last-event anchors. Windows are `[cutoff - days, cutoff)`. This is an externally supplied research-design input independent of future target definitions; no automatic dates are invented. The exporter is implemented and tested, and a blank template for all 10,000 accounts is available at `data/processed/cutoffs_to_fill.csv`. Actual dates or an explicit outcome-independent date-selection rule are still required before the real merged feature matrices can be generated.

The cutoff-bounded extractor filters before computing and validating window values. A chronological future append with parseable timestamps and valid CSV structure leaves the selected prefix unchanged even if its excluded rows contain invalid monetary values, identifiers or event orders. A window must select consecutive source rows so an out-of-window row cannot hide malformed chronology inside the selected span. Models, scalers, imputers, target labels and prospective evaluation remain deferred.


### Superseding decision: full-history features

The user subsequently selected each player's entire supplied history rather than prospective cutoffs. This supersedes the earlier cutoff requirement for the current export. Full-history mode is now the default, with no cutoff table or trailing 7/14/30-day feature windows. Every supplied event is in scope, including all rows tied at the final timestamp. Actual first/last timestamps and recorded duration are retained only as context metadata.

The four merged feature sets share one row per account × 15/30/60-minute session threshold: 30,000 rows for 10,000 accounts. Funding categories remain separate column prefixes. Full-history descriptors do not establish temporal prediction performance, and their endings may be outcome-dependent. Optional explicit-cutoff mode remains available for a later prospective study. No targets or models are fitted.

The full-history export completed for all 10,000 accounts (4,532 p1; 5,468 p2), producing 30,000 aligned rows in each feature set. Baseline/loss-deposit/win-response contain 63/78/42 numeric features; combined contains their exact 183-column union. The eight-file bundle occupies approximately 62.92 MiB under `data/processed/features`. Independent checks reconciled per-account funding totals and session summaries against the existing v4 EDA, verified inclusive recorded endpoints, all row joins, artifact/source hashes and unchanged raw inputs. All 93 automated tests pass.

## Shared sequences and catch22 (F2)

### Observation and sequence contract

Both EDA and the feature exporter mark complete rounds and continuity on the normalized `PlayerView`. Each view is one account and one observation. A full-history view includes every recorded endpoint row and carries no artificial cutoff. An explicit-cutoff view carries its requested bounds and includes `[start, cutoff)`, even when the window contains zero events. Identity uses the exact source ID strings and original CSV record numbers. Repeated records from overlapping windows retain the same source identity.

`features.sequences.prepare_sequences(view, gap_minutes)` returns the event timeline, eligible rounds, a position map from each round to its originating event, and contiguous round blocks. The original event IDs, numeric source orders, UTC timestamps, funding and intervening financial records remain in the timeline. `event_segments()` enumerates continuity segments, including the rows that marked breaks and segments without rounds. A block provides half-open positional slices into the rounds and events. Its event slice runs from the first through last round and includes inter-round events. Use the full timeline for events before the first round, after the last round, and between blocks. Future event tokenization and numeric observation encoding should use this view with explicit rules for the facts available to each method.

- A continuity break occurs before the row bearing an observed order gap, a residual `GameAction:*`, an unknown type, a configured adjustment or an ineligible `ROUND` if present in a prepared view. Multiple flags on one row cause one break. Standard feature admission rejects histories or windows with invalid required round values. A noninitial source order at a window's left edge does not establish a witnessed reset.
- Eligible rounds start a new session on a continuity change or a round-to-round time gap strictly greater than the selected threshold. A gap exactly equal to the threshold stays within the session. Timestamps tied in UTC preserve the supplied row order. Representable nanosecond timestamps retain their precision and unrepresentable values fail validation. Financial events do not extend a round session.
- A funding switch always starts a new round block within its session, including a return to earlier funding. REAL, BONUS and MIXED retain their observed labels. The exporter keeps each visible complete round in one block and does not concatenate across intervening blocks.
- Known status events and ordinary deposits, withdrawals, bonus changes and free-round payouts remain visible as events. They supply no F2 samples. Self-exclusion cannot be configured as an F2 barrier. `balance_after`, inferred round pairings, filename status and split assignments are outside F2.

### Signals, catch22 and aggregation

The clock advances by one per eligible round within a block. No regular-time resampling or padding is used. Differences use the immediately preceding round **in that block**.

| Signal | Definition | Undefined or zero values |
| --- | --- | --- |
| `stake` | `bet_amount` in the account's native currency | An eligible zero stake is an observed value. |
| `net_result` | Gross `win_amount - bet_amount` in native currency | An observed zero includes a break-even round. |
| `stake_change` | `(current_stake - previous_stake) / previous_stake` | Undefined at block start and after a zero stake. A current zero after positive stake yields −1. |
| `inter_round_seconds` | Current UTC timestamp minus the previous round timestamp, in seconds | Undefined at block start. Tied rounds contribute observed zero seconds. |
| `payout_ratio` | Gross `win_amount / bet_amount` | Undefined at zero stake. For positive stake, a zero payout yields zero and break-even yields one. |

Monetary arithmetic and ratios start from `Decimal` amounts and convert to Float64 for catch22. Signals use a widened local Decimal exponent range. Arithmetic overflow or underflow, nonfinite conversions, and nonzero values that convert to zero become missing samples for the affected signal. Extremely large or small finite runs are rescaled by a common power of two before backend z-scoring to guard against numerical overflow or underflow. Finite samples separated by missing values form separate runs. The configurable default minimum is 24 finite samples per run, with a lower setting limit of eight. Runs below the threshold count as short. Runs at or above the threshold with identical samples count as constant and are excluded from backend calculation.

For the remaining runs the exporter uses the pinned `pycatch22` 1.0.2 implementation, with internal z-scoring, `catch24=False` and `mask_nans=False`. The 22 characteristics describe normalized distribution, fluctuations, lag structure, spectral structure and related properties. Some need longer or more varied signals. For example, the backend requires at least 40 samples for rescaled-range analysis and 79 for detrended fluctuation analysis. An individual unavailable estimate is discarded for that characteristic. Finite backend fallbacks still contribute to the median and availability counts. The Gaussian automutual information characteristic returns its search limit if it finds no local minimum, and the periodicity characteristic returns zero if no peak qualifies. See the [catch22 feature reference](https://github.com/DynamicsAndNeuralSystems/catch22Documentation/blob/main/information-about-catch22/feature-descriptions/feature-overview-table.md) and [pycatch22 release](https://pypi.org/project/pycatch22/1.0.2/).

Each observation column is the unweighted median of the finite run estimates for its funding, signal and characteristic. This gives equal weight to eligible runs regardless of length. The median is an exploratory choice to summarize typical run-level shape. It discards between-run order and limits the influence of extreme estimates. A column is blank when no run supplies a finite estimate. The 330 opt-in predictors use `time_series__<FUNDING>_<signal>__<characteristic>__median`. The dictionary records each raw signal unit, characteristic unit, clock and aggregation. Within-run normalization removes location and scale. The F0 monetary features remain the source of absolute native-currency information.

`time_series_coverage.csv` is row-aligned and separate from predictors. Observation-level columns count eligible rounds, sessions, funding blocks, boundary rows, and each boundary reason. Boundary-reason counts can overlap. Funding-level columns report total rounds, number of blocks and largest block. Per funding and signal, `observed_samples` plus `missing_samples` equals the funding round count. `short_runs`, `constant_runs` and `evaluated_runs` partition consecutive finite runs. `max_finite_run_length` is zero for an absent signal. `finite_estimates` counts estimates across all evaluated runs, while `available_characteristics` counts the observation's nonblank outputs. The observation index separately records that source coverage is unverified.

### Audit decisions and limitations

- AUD-03 through AUD-06 are addressed within the feature scope described in the [independent audit](../AUDIT_TIME_SERIES.md#historical-findings). The exporter checks requested account mappings and event ID uniqueness across admitted records using a scratch SQLite registry. Legacy optional-manifest admission and validation severity for unused negative amounts remain separate issues. Malformed optional balances remain diagnostic and are omitted from wallet comparisons. Required identifiers cannot be blank or whitespace-only. A witnessed order-gap barrier on the first losing round counts as an operational reset for left-censoring.
- AUD-07 feature publication uses an atomic generation pointer. Verified reads use the same open artifacts for hashing and parsing, including during first flat-bundle migration. Standalone EDA and behavioral report publication still need coherent-generation protection. AUD-08 is addressed for F2 through explicit breaks and coverage reporting. Full-play coverage, MIXED allocation and unresolved withdrawal lifecycles still depend on provider evidence.
- AUD-09 is partially addressed by shared continuity preparation, one whole-history timestamp placement pass for explicit-cutoff extraction, gap-independent baseline reuse, and disk-backed identity checking. Selected records are parsed again during validation and normalization. Cost still depends on per-window work, continuity fragmentation and the number of eligible catch22 runs. The EDA validator retains a cohort-sized in-memory ID inventory. AUD-10 feature provenance records runtime versions and the dictionary identifies monetary account fields in native currency. The historical EDA presentation findings remain open.
- AUD-01, AUD-02 and AUD-11 remain gates for prospective work. Recorded time is the basis of explicit cutoffs. The provider can retrospectively merge rounds, assign funding, resolve withdrawals or insert reconciliation barriers. Verify availability and ascertainment independently before prospective use. Cohort selection, source coverage and risk-set definitions remain open. The output has descriptive interpretations only.

### Verification

Independent synthetic tests assert source ties, threshold ties, residual and adjustment barriers, disjoint funding blocks, first steps, zero denominators, short and constant runs, and future-append invariance. A hand calculation verifies the unweighted median of catch22's `MD_pNN_pnn40` from two unequal-length runs. Other checks cover extreme finite scaling, row alignment, identity failures and publication interruptions.

A deterministic, size- and currency-diverse smoke sample used seven p1 and eight p2 histories. Its 66,162 source events included 65,761 ROUND rows, 7,037 adjacent timestamp ties, 48 residual actions and 12 configured adjustment events. A separate raw CSV and Decimal scan reconstructed sequence blocks, signals and coverage, then called catch22 directly on the independently built numeric runs. It also independently calculated `MD_pNN_pnn40` on all 3,461 evaluated default-length runs. All 103,950 F2 cells and 43,470 coverage cells agreed across 45 full-history and 270 cutoff observations. The default full-history grid yielded 8,835 finite F2 cells and the cutoff grid yielded 6,468. There were 195 empty cutoff rows. The 47 observed MIXED rounds were too fragmented for a default-length descriptor. The sample had no zero stakes or observed order gaps, which are covered in the synthetic tests.

The legacy index and all 57,645 sampled F0/F1 values matched the pre-stage outputs. Appending a malformed event with a duplicate event ID at a later timestamp left all cutoff CSVs byte-identical while changing the input hash in provenance. Increasing the minimum from 24 to 48 samples lowered the number of evaluated full-history runs from 2,818 to 2,487. The number of finite full-history cells stayed at 8,835 and 3,229 estimates changed. Both opt-in modes reproduced every estimate at the tested settings. This small local smoke run took about 3.4 seconds for full history and 2.6 seconds for cutoff mode, at peak process memory about 113 MiB and 101 MiB respectively. The sample covers several source conditions. Population coverage and full-corpus F2 performance remain unmeasured. The pre-existing full-corpus F0/F1 artifacts were preserved.

Reproduce the local comparison from the repository root. The script selects histories by a stable path hash within file-size and currency strata. It uses external UTC smoke-test cutoffs on 1 March and 1 September 2026, stages the sample and generated bundles in a temporary directory, and prints aggregate verification totals.

```bash
.venv312/bin/python audit/time_series_smoke.py
.venv312/bin/python audit/time_series_smoke.py --min-length 48
```

## Descriptive F3 sequential-pattern pilot

The user approved the existing opt-in F2 settings for descriptive work and this bounded F3 pilot after independent verification. F2 retains equal-run weighting and the existing continuity and funding policies. Its coverage is reported separately by funding, including MIXED. Future F2 changes to weighting, funding pooling or elapsed-time representation require their own decisions.

Use synthetic fixtures and a deterministic size-stratified panel of up to 240 v4 accounts, with a fixed account-disjoint 80/20 discovery and application split. The runner divides each package into five approximately equal-count size bands and selects up to 24 accounts per band by a SHA-256 rank of the package and account key. A separate hash ranking assigns the first 80% per package to discovery for the full panel. Use shared full-history observation IDs. Use the 30-minute gap as an exploratory reference and 15/60 minutes as sensitivity settings, each with its own frozen vocabulary.

- Use one round token that combines net loss, break-even or win with its observed funding category. Tokenize signed deposits, observed withdrawal records, bonus credits, bonus debits and positive free-spin payouts as separate events. Zero amounts and missing values generate separate diagnostics. Preserve source ties and derive continuity before filtering. Administrative events, identifiers, balances and ambiguous adjustments supply no tokens.
- Include eligible financial events between the first and last eligible rounds of each session. Within each continuity segment, count token-eligible financial events before the first session, after the last session or between sessions. Count token-eligible financial events in segments with no eligible round separately. Split at shared continuity and round-session boundaries. Funding in each round token makes within-session funding transitions observable.
- Discover contiguous sequences of two to four retained tokens. Require support from at least 5% and at least 10 of the distinct discovery accounts with an eligible two-token segment. Count support once per account per gap. Keep up to 100 patterns ranked by support with a deterministic tie-break.
- Freeze the vocabulary and configuration before scoring the application accounts. Export per-observation presence and separate coverage. Use zero for a scoreable sequence with no match and blank when no segment can fit the pattern. The pilot is descriptive and uses no outcome labels or prediction models.

## Approved descriptive F3 v2 experiment

The owner approved the [intermediate review design](intermediate_research_review.md#proposed-f3-v2-experiment) for execution through bounded experiments, independent audit, correction and targeted re-verification. Use the verified 240 full-history accounts, the existing 192/48 discovery and application split, and the common 30-minute keys. Keep the frozen F3 v1 bundle and its verified sensitivities as comparison references.

- Cross original and one-optional-item extended tokens with contiguous and bounded-gap matching. Mines use lengths two to four, at least 5% and at least ten discovery accounts with eligible structural opportunities. Bounded matching allows up to two skipped retained positions and 30 elapsed minutes between matches within a shared session and continuity segment. Preserve original row order for ties and report physical-row and elapsed-gap diagnostics.
- Use the inclusive ±5% stable-stake band against the immediately preceding eligible round when it has the same funding category, the positive-stake 10× gross-win flag, and true ties plus the ≤0.5× and ≥2× pace-change thresholds. Count unavailable prerequisites separately. Keep added items on the source event. Treat cross-session financial bridges as separate diagnostics and features, and limit paired anchors to 24 recorded hours within one continuity segment.
- Rank globally at a 100-pattern cap and compare with the 60 round-only, 30 mixed-event and 10 financial-only portfolio. Fill unused slots by the remaining global order with the same support floor. Count once per confirmed start, allow overlaps between starts, preserve unresolved opportunities and export presence, occurrence count, normalized frequency and session support. Use ten fixed 80% package-and-size-stratified discovery subsamples for stability and freeze all variants before application.
- Profile a fixed small discovery subset. Limit each mining job to ten minutes and 2 GiB peak RSS. Record cap failures and escalate feasibility or design changes. Use discovery for selection and application for descriptive transfer only.

## Approved descriptive F4 experimental design

The owner approved and subsequently authorized execution of the [round-indexed HMM design](intermediate_research_review.md#proposed-f4-hmm-experiment) through independent verification. Reuse the 240-account panel and 30-minute keys, with model selection inside the 192 discovery accounts and frozen application on 48 accounts.

After the [no-fit preflight](../data/processed/f4_preflight/summary.json) found that all four fitting partitions exceed 200,000 emissions, the owner approved deterministic whole-sequence subsampling. Rank whole modeled sequences by a fixed hash within each fitting account and take one per account in repeated passes until no remaining sequence fits. Keep source order within every selected sequence. Apply the same selected fitting rows to all candidate states, starts and both model families within a fit partition. Validation and application retain all eligible sequences. Estimate currency scales from fit accounts and fit centering and scaling on the retained fitting rows. Record retained and available rounds by account, funding, currency and sequence length.

- Use separate same-funding round blocks and reset at all agreed boundaries. Start with transformed stake, signed net result and elapsed time. Fit currency scales from at least five fitting accounts per currency and fit scaling within each training fold. Use one warm-up round and a minimum of five consecutive modeled rounds. Report unsupported currencies, missing fragments and funding coverage. Keep intervening financial events as descriptive annotations in the primary model.
- Compare diagonal Gaussian HMMs with one through four states and matched-state independent Gaussian mixtures. Use three account-grouped discovery folds, five initialization starts for multistate fits and 150 EM iterations per start. Use the review's proposed convergence, state support, stability, likelihood and temporal-gain gates. Freeze transforms, parameters and state order before application.
- Export posterior occupancy, within-block Viterbi transitions and switching, censored dwell summaries, final scored-round posterior, entropy and per-round fit. Verify synthetic likelihoods and model isolation independently. The pilot limits are 200,000 modeled emissions per fit, 2 GiB peak RSS and two CPU hours. Additional sampling or alternative model and clock choices require owner approval.

AUD-01, AUD-02 and AUD-11 remain prospective readiness gates. Neither approval authorizes full-corpus experiments, prospective labels or predictive modeling.

## Session-based representation preflight

The owner approved the conceptual move to a unified p1/p2 population with a common chronological session index. Each of F0–F4 has an independent intrinsic state matrix and a separate matrix of changes between consecutive eligible sessions. Deliver numerical features and interpretable markers, and keep recorded self-exclusion outcomes and shared metadata separate. Group all sessions and transitions by player in any future locked split. Fit data-dependent extractors and thresholds on training accounts and apply frozen definitions elsewhere. The authorized stage was Data Engineering feasibility only. [Verified preflight](session_architecture_preflight.md)

The preflight assessed a strict greater-than-60-minute activity gap, complete rounds and nonzero signed financial transactions, financial-only sessions, separate administrative outcomes and the existing continuity protections. It preserved the 60-minute round comparator and measured a 30-minute F4 compatibility scenario. Its classification rules are scoped to the census. Production activity and gaming definitions, point-in-time event eligibility, session completion, any split or holdout interpretation, final marker thresholds, and model or vocabulary work require a separate decision. [Schemas and split proposal](session_preflight_data_contract.md) · [Pending owner decisions](session_architecture_preflight.md#owner-decisions-for-the-next-stage)

## Approved session architecture foundation

### Retrospective activity sessions

The owner approved treating the supplied account histories as complete for retrospective feature extraction. An eligible complete round or a valid nonzero signed `DepositWithdraw` qualifies as activity. A gap strictly greater than 60 minutes between qualifying events starts a new session. Exactly 60 minutes stays in the same session. The first and last qualifying activities define its endpoints. Admit single-event, short and financial-only sessions, including the first and last session without additional inactivity witnesses. Retain extract-edge, inactivity and discontinuity diagnostics.

Technical, administrative and ambiguous non-qualifying events neither extend nor independently split the activity clock. Confirmed source-history discontinuities, represented by source-order gaps in the current event view, are hard boundaries. Use an independent configurable gaming gap, currently 60 minutes. Funding switches, residual gaming actions and unresolved continuity barriers still split gaming blocks. Known status and bonus records already outside the conservative barrier policy can occur within a block. Keep the current conservative barriers for candidate intersession relations pending a separate policy review. Retain intervening bonus and financial context separately by observed source position. Keep self-exclusion outcomes separate from feature inputs.

Retrospective completeness is a research assumption about this supplied extract. Verified point-in-time availability, ascertainment and follow-up remain open under AUD-01, AUD-02 and AUD-11.

### Independent feature families and planned adaptations

F0 Aggregated Statistics, F1 Hand-crafted Behavioral Features, F2 Time Series Feature Extraction, F3 Sequential Pattern Mining and F4 Hidden Markov Models are five standalone primary comparisons. Combined sets, including F0+F1, F0+F2, F0+F3, F0+F4 and all five together, are supplementary. Each family will deliver independent intrinsic state and transition matrices aligned to shared indices. Downstream clustering, predictive modeling and comparative ML evaluation are outside Data Engineering.

| Family or output | Approved direction for later work |
| --- | --- |
| F0 | Remove redundant or inappropriate full-history measures from intrinsic session features. |
| F1 | Distinguish intra-session from intersession deposit-after-loss patterns and introduce corresponding bonus-after-loss patterns. Preserve intersession bonus context. Temporal ordering supplies no evidence that a bonus caused resumed gambling. |
| F2 | Retain run-level catch22 estimates and compare unweighted, sample-count-weighted and square-root-sample-count-weighted medians. |
| F3 | Adopt the activity envelope, including eligible financial edge events and financial-only sequences. |
| F4 | Compare currency-specific scaling with a common nominal EUR representation. Refit and validate under the new architecture. |
| Behavioral markers | Use independent multi-label indicators with 1 for confirmed presence, 0 for evaluated absence and null for unresolved observations. Document definitions, evaluability and hybrid thresholds. Estimate learned threshold components exclusively from training accounts. |

### Fixed currency conversion

The owner superseded the historical FX proposal with one fixed conversion rate per currency to EUR for reproducible retrospective experiments. Capture the rates from a documented source when creating the snapshot. Persist its date, source, conversion direction, rates and version. Reuse that snapshot and preserve all native amounts. Surface missing rates explicitly and keep rare-currency accounts in the common research population. Converted values represent a common retrospective nominal basis. Historical purchasing power and point-in-time finance require different evidence.

The verified population contains 10,000 accounts. Currency counts are EUR 6,926, PLN 1,058, USD 672, CAD 351, BRL 337, RUB 151, CHF 132, AUD 124, NOK 88, MXN 72, DKK 39, IDR 34, TRY 11, KZT 4 and UAH 1. [Preflight currency counts](../reports/session_preflight/statistics.json)

Phase 2 froze snapshot `eur-nbk-2026-11-26-v1` using the National Bank of Kazakhstan's daily rates for 26 November 2026, retrieved 25 November 2026 UTC. The 15 coefficients are in EUR per native unit and can be reproduced from the saved KZT quotes and lot sizes. The snapshot SHA-256 is `e4b5e238cdbd4c9f6d64b73ab8fd33b9a68047a1190d18d17f12781ba165e02b`. Load it once and use exact Decimal multiplication with the stored coefficient. Preserve native amounts and explicit status for missing or unusable inputs. [Snapshot](../config/fx_eur_nbk_2026-11-26_v1.toml) · [Conversion contract](session_architecture_phase2_report.md#conversion-contract)

### Delivery and split

Use Apache Parquet for future common and feature tables and JSON or Markdown for dictionaries and provenance. Use a locked reproducible account-grouped 70/15/15 Train, Validation and Internal Test manifest. Exclude previously targeted exploratory accounts from Internal Test eligibility. This is an internal holdout after prior population-level exploration. A genuinely untouched external evaluation population requires separate data.

The owner accepted the versioned activity-session topology in Phase 1 and the standalone fixed FX foundation in Phase 2. The owner authorized the common logical and Parquet layers, the locked account split, and a training-only integration pilot in Phases 3 and 4. Feature-family adaptation requires a separate assignment.

### Absolute EUR aggregate export rounding

Apply the following policy once, at export, to designated absolute EUR monetary aggregates. Calculate the aggregates with unrounded Decimal amounts and keep the original native amounts and the frozen FX precision.

| Quantity | Round to two decimal places using |
| --- | --- |
| Total stake | `ROUND_CEILING` |
| Total gross payout | `ROUND_FLOOR` |
| Total deposits and total withdrawals | `ROUND_HALF_UP` |
| Net gambling result and GGR | `ROUND_HALF_UP` |
| Mean and other ordinary absolute monetary summaries | `ROUND_HALF_UP` |

Stake, gross payout, deposit and withdrawal totals are nonnegative magnitudes. A withdrawal total sums the magnitudes of eligible signed withdrawal records. Net gambling result is gross payout minus stake, and gross gaming revenue (GGR) uses the opposite sign. Calculate each from unrounded amounts. Independent export rounding can create minor reconciliation differences between columns. Round classification, loss runs, win multiples and patterns use unrounded values. Ratios, frequencies, statistical descriptors, HMM emissions, probabilities and internal caches retain their method-specific precision.

## Approved session-based F0 baseline

The owner accepted Phases 3 and 4 and authorized a bounded F0-only adaptation on the exact existing 240-account Training pilot and common generation. Use the locked split and all common session keys and eligible adjacent links. The 66 intrinsic features describe conventional within-session transaction, bonus, elapsed-duration, and funding-specific round aggregates. Apply the approved fixed FX and final rounding policy. Source order and conservative gaming blocks determine valid adjacent pairs. The 117 transition features comprise 66 absolute differences and 51 relative differences with positive origin denominators. All differences use unrounded state inputs. Coverage, source context, administrative outcomes and split metadata stay separate from predictors. The legacy F0 feature bundle remains the full-history reference. [F0 contract](f0_session_contract.md)

## Approved session-based F1 adaptation

The owner accepted the independently verified F0 generation and authorized standalone F1 adaptation on the same locked Training pilot. Keep the common gaming blocks and 10-round response horizon, the configurable positive-stake 10× win rule and exact monetary inputs. Within-session features use only the current session. Direct adjacent-link relations use a distinct terminal prefix and observed deposit or bonus-balance credit. Deposit resets and source ordering distinguish credits observed before and after a reset. Confirmed new award semantics remain unverified. No prospective labels or marker assignments are introduced. [F1 contract](f1_session_contract.md)


## Approved session-based F2 experiment

The owner accepted the independently verified F1 generation `0de6e8ec7743be1889b5b318d5b7399b9e4dce04348fcc506fab0bf9d506efaf` and its [session methodology](f1_session_contract.md). The owner authorized six descriptive F2 alternatives on the same locked Training pilot. Use the accepted common gaming blocks, native-currency round signals, the pinned catch22 backend and a 24-sample minimum. Compare the existing block segmentation with uninterrupted same-game monetary sequences while preserving pace under both policies. Compare equal-run, sample-count and square-root sample-count median weights using one verified run cache. Keep state and signed absolute-scale transition changes aligned to common keys. The experiment leaves the primary representation for owner review. [F2 contract](f2_session_contract.md)

## Approved game-aware stake-change experiment

The owner authorized a descriptive analysis on the exact F2 Training roster, accepted common gaming blocks and frozen nominal EUR snapshot. Reconcile the verified F2 pair counts before summarizing unrounded EUR and relative stake changes by funding, prior-stake band and game-change status. Evaluate the declared absolute-by-relative grid, keeping increases, decreases and single-threshold passes separate. Build source-order player/game/funding references at 10, 20 and 50 previous stakes, with 20 the principal descriptive minimum. Freeze the reference before each switch when describing complete 1-, 5- and 10-round response windows. Keep rule proposals provisional and outcome-free. [Research report](game_aware_stake_change_report.md)

## Accepted session F2 and game-aware analysis

The owner accepted the verified session F2 experiment and kept all six representations and the cache for later comparison. The pinned derivation SHA-256 is `335654996f073cef0a487e18c07c9f6125a63f050901e56fb3db9a62905b7a31`. The primary F2 representation remains an owner decision. [F2 report](f2_session_implementation_report.md)

The owner accepted the verified game-aware analysis pinned by manifest SHA-256 `6b7d0cd4333466ca45c908833332fc0b6cf68d19af7d511ee9cb085670007f26`. The provisional cross-game F3 stake-change condition requires both an unrounded absolute change of at least EUR 1 and an absolute relative change of at least 50%. The sensitivity requires EUR 0.20 and 25%. Keep change direction and game switch independent. A past-only player, game and funding stake reference uses a principal minimum of 20 prior observations. Complete five- and ten-round destination-game persistence windows remain separate retrospective descriptors. [Game-aware report](game_aware_stake_change_report.md)

## Approved session-based F3 experiment

The owner accepted the independently verified twelve-variant comparison on the existing locked 240-account Training pilot and retained all twelve. The four stake-threshold sensitivity variants have identical frozen vocabularies and numerical payloads to their corresponding primary variants on this pilot. State and eligible-link changes remain independent matrices. The 192 discovery accounts supply the frozen vocabularies, with the 48 internal application accounts reported separately. The owner retains final F3 representation selection. [Session F3 contract](f3_session_contract.md) · [Verified comparison](f3_session_implementation_report.md)

## Approved session-based F4 experiment

The owner authorized a new bounded fit on the accepted 240-account session pilot. Compare the game-independent and game-aware sequences with native currency-specific and common nominal EUR scaling. Preserve the exact F3 internal partition, fit and select inside discovery, use the verified diagonal Gaussian HMM and matched independent GMM gates, and freeze the final pair for each successful variant before application. Keep the exact observations, feature matrices, diagnostic evidence and model identities for comparison. The owner retains final F4 representation selection. AUD-01, AUD-02 and AUD-11 remain open. [Session F4 contract](f4_session_contract.md)

## Accepted session-based F4 experiment

The owner accepted the independently verified bounded experiment. Retain F4-A1, F4-A2 and F4-B2 as standalone representations. Preserve F4-B1's inconclusive result and original matched-GMM stability evidence. Final F4 representation selection remains open. The accepted F0–F3 and game-aware results retain their existing scope. AUD-01, AUD-02 and AUD-11 remain open. Game-aware feature revision and subsequent research stages require separate owner authorization. [F4 implementation and audit scope](f4_session_implementation_report.md) · [Frozen publication index](../data/processed/session_common/f4-session-v1/publication_summary.json)


## Accepted Post-F4 Documentation and Environment Stabilization

The owner accepted the independently verified maintenance checkpoint. Use the centralized research runtime for session commands and regression tests. The maintenance pass preserved the existing feature definitions and published generations. [Maintenance checkpoint](research_status.md#post-f4-documentation-and-environment-stabilization)

## Approved game-aware session F1 comparison

The owner authorized the experimental F1 alternative on the exact locked 240-account Training pilot. Carry forward the accepted F1 definitions and compare observed stake responses with uninterrupted same-game and fixed-pre-weight shared-game responses. Preserve original loss and financial eligibility and common keys. Use the provisional F3 threshold rules only for direct cross-game pairs. The historical destination-game reference uses the 20-stake minimum, with frozen references and complete 1-, 5- and 10-round persistence evidence kept outside the predictors. This experiment leaves representation selection and Behavioral Markers and Thresholds for later owner review. [Contract](f1_game_aware_contract.md)

## Accepted game-aware session F1 and authorized marker Phase A

The owner accepted the independently verified game-aware session F1 experiment, manifest `783912fb54eea10ad01b31e91772de9043fd464a8fc291a6ba532269e6bf83b8`. Retain the original F1 as the control and the game-aware publication as a separate experimental candidate. Final representation selection remains open. [F1 verification](f1_game_aware_implementation_report.md)

The owner authorized marker design and bounded descriptive threshold analysis on the exact locked 240-account Training pilot. Use the existing 192 discovery and 48 application accounts, with partition SHA-256 `ad4476dd00129c6025da9f794d23fdc63157ae62e5401f37bbc80ece862c8bec`. Calibrate on discovery and freeze the candidate rules before scoring internal application accounts. Phase A treated all thresholds as proposals and preserved the five independent methods and the three observation scopes. The later Phase B authorization is recorded below. AUD-01, AUD-02 and AUD-11 remain open. [Phase A design](behavioral_marker_design.md) · [Owner decision report](behavioral_marker_owner_decisions.md)

A separately authorized Data Engineering release cleanup is planned before the ML Engineer handoff. Retain active preparation and reproduction code, final datasets and dictionaries, frozen dependencies, essential configuration and tests, concise instructions and methodological limitations. Preserve reproducible summaries of rejected and superseded experiments in a future `artifacts/` archive. The orchestration rules govern the current research development and are temporary handoff infrastructure.


## Accepted marker Phase A and authorized Phase B

The owner accepted the independently verified Phase A experiment and authorized a compact, versioned marker layer on the same 240-account locked Training pilot. Preserve the original and reviewed Phase A generations and the 192/48 internal partition. Reuse exact discovery-calibrated thresholds with equal-account weighting and freeze all selected rules before application scoring. The 48 application accounts supply descriptive transfer evidence from previously explored Training histories. [Phase A audit](../reports/session_foundation/behavioral_marker_phase_a_independent_verification.json) · [Phase B contract](behavioral_marker_contract.md)

Owner-authorized pilot policies include F0 fixed 90-minute duration, 15-minute and 25% duration changes, signed 25% relative stake and pace links, and strict discovery P90 for typical stake and play intensity. F1 uses observed ten-round losses where supported, inclusive integer discovery P90 loss maxima, 10× gross payout with positive stake, minimum one-round loss-linked finance, positive complete mean stake responses, signed game comparisons, inclusive EUR 1 and 50% cross-game changes, and disjoint played game sets. Retain the six F2 numerical variants and screened strict signed or upper-tail thresholds. Reuse named F3 motif fields under the exact frozen vocabularies, with four pilot-specific variant aliases. Keep F4 occupancy on the three successful frozen models with the 50-round and 50% eligible-round floors at each endpoint, inclusive 0.75 occupancy and 0.10 signed fraction changes. Session-history and frozen destination-game references remain independent of intrinsic sessions and adjacent links.

Open decisions include the F1 shared-game support floor, sparse and unsupported markers, and the minimum modeled-edge count for F4 switching. The primary marker catalog is a bounded research candidate. Final representation selection, full-Training calibration and full-population extraction require separate authorization. AUD-01, AUD-02 and AUD-11 remain open. [Implementation report](behavioral_marker_implementation_report.md)

## Accepted Phase B and approved marker amendments

The owner accepted the independently verified Behavioral Markers and Thresholds Phase B experiment, including its preserved 250 primary definitions and pilot-only population estimates. The owner authorized the Final Feature Representation Review, full-population extraction design and the following isolated pilot amendment. [Phase B implementation](behavioral_marker_implementation_report.md) · [Machine-readable amendment](behavioral_marker_policy_amendment.json)

- Promote F1 game-controlled adjacent relative stake increase ≥25% and decrease ≤−25%, each with a valid positive origin weighted stake, fixed-origin weights across shared games, and at least 50% shared-game round coverage at each endpoint of an eligible common link. Retain structural and 80% support as sensitivities and unrestricted changes as separate measurements.
- Promote F4 within-fragment switch rate ≥0.10 and signed destination-minus-origin differences of ≥0.10 and ≤−0.10, bound to each successful exact frozen model. Every relevant endpoint must independently satisfy at least 50 modeled rounds, 50% eligible-round coverage and four compatible within-fragment modeled edges.
- Defer the inclusive one-round population MIXED long-loss-streak result for broader Training evidence. Preserve it as descriptive pilot evidence in its own funding scope. Keep existing deferred and unsupported personal F2/F4, individual trigger-magnitude and directional pNN40 rules at their existing dispositions.

Population representation selection, full-Training extraction and calibration, held-out application and future cleanup require separate owner authorization. The five standalone methods and existing source, topology, split and FX policies carry forward. AUD-01, AUD-02 and AUD-11 remain open. [Representation recommendations](final_feature_representation_review.md) · [Owner decisions](full_population_owner_decisions.md)

## Accepted representation review and authorized population profiles

The owner accepted the Final Feature Representation Review and Population Extraction Design, including the amended marker publication at SHA-256 `03e058d1d3fe567cb0e22cd875ad30d5e7e23b45810f9877f11aad8cfafc03ff`. The owner approved the following population portfolio on the common retrospective session and eligible adjacent-link grids. Recommended variants serve as the primary independent family comparisons. This decision makes no claim about predictive performance.

| Family | Recommended | Alternatives | Conditional |
| --- | --- | --- | --- |
| F0 | F0/session-aggregates-v1 | | |
| F1 | F1/session-behavior-game-aware-v1 | F1/session-behavior-v1 | |
| F2 | F2-A2 | F2-A1, A3, B1, B2, B3 | |
| F3 | F3-A2 | F3-A1, A4, B2, B4 | F3-B2-S and F3-B4-S |
| F4 | F4-A2 | F4-A1 and B2 | |

The original F1 remains an independently addressable logical representation with its complete ordered feature and coverage schema. An authenticated projection is allowed after exact value and coverage equality against the separately calculated original control. F3 conditional sensitivities retain separate identities pending complete Training discovery evidence. F3-A3, F3-B1, F3-B3, F3-B1-S and F3-B3-S are designated for a later archive decision. F4-B1 remains inconclusive and is designated for diagnostic archival after separate authorization. [Approved machine-readable plan](population_representation_plan.json) · [Historical 24-representation proposal](feature_representation_disposition_proposal.json)

The implementation grant covers the exact 240-account Training pilot and deterministic 480- and 960-account Training profiles after exact pilot parity. The lock stays at SHA-256 `d97d005609a6cdf2617f9fab9da5dec4062a19d4d54a7f19f59c57d9a2aa72c6`. The profiles are nested and use Training package and file-size strata. The largest Training history in each package is included to measure upper-tail resource use. Administrative outcomes and the filename status do not enter selection, calibration, model fitting or feature inputs.

Temporary F3 vocabularies, F4 timing evidence and weighted marker thresholds serve profile measurements. The complete Training run, final calibration, exact freeze approval, Validation application, Internal Test application, archival and final release activation each require their own authorization. AUD-01, AUD-02 and AUD-11 remain open. [Population contract](population_pipeline_contract.md) · [Complete Training planning gate](full_training_execution_plan.md)

## Complete Training execution and F4 sampling review

The owner accepted the Population Pipeline Implementation and Training-only Profiling checkpoint and authorized direct execution on the exact 7,000 locked Training accounts. The approval covers the existing portfolio, Training-only F3 discovery and marker recalibration, the F4 structural check with 200,000 whole-fragment emissions, and scientific F4 fitting subject to review if structural coverage is materially inadequate. F4 retains three account-grouped folds, K=1–4 and the existing model-selection gates. Publish each F3 sensitivity as a logical projection when exact structural and Training score and coverage equality are established.

After reviewing the measured account retention summary, the owner requested a sampling policy review before fitting. No revised sampling policy is approved. Approval of the independently verified Training freeze is required before opening Validation or Internal Test histories. [Measured coverage and recovery commands](full_training_execution_plan.md#training-checkpoint-and-f4-sampling-review)

The owner subsequently accepted the complete Common and F0–F3 checkpoints, including both exact F3 sensitivity projections. The owner authorized a structural review of 1M, 2M, 3M and 4M shared emission caps on the existing prepared Training emissions with the deterministic whole-fragment sampler and scientific gates. The proposed thresholds were 95% contributing account coverage, a 90% minimum in every fold and final fit, and a check of available currencies and funding. The review identified 3M as the smallest cap meeting the account and currency criteria. Zero final-fit MIXED support persisted across all tested caps. The proposed 3M cap and its MIXED limitation are pending owner approval. [Shared cap review](full_training_execution_plan.md#shared-f4-cap-review)

The owner accepted the structural review and approved the shared 3,000,000-emission cap for F4-A1, A2 and B2, a 4 GiB worker ceiling subject to available memory, and an 8-hour cumulative F4 CPU ceiling. The approved limitations are zero MIXED fitting support, the existing native currency reference limits, and the missing TRY × REAL cell in fold 3. Inference in unsupported funding scopes is unvalidated. The owner authorized fitting, scoring, marker calibration and Training candidate publication with the accepted base checkpoints, deterministic sampler, grouped folds, K=1–4, initialization and scientific gates. Validation and Internal Test require subsequent freeze approval. [Approved continuation command](full_training_execution_plan.md#terminal-execution-and-recovery)

## Accepted Training freeze and final publication

The owner accepted the verified Training candidate and approved exact freeze SHA-256 `fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a` for both locked 1,500-account partitions. Acceptance covers all 19 numerical representations, 234 marker columns and 56 Training-calibrated thresholds. Validation and Internal Test use the original freeze bytes and frozen dependencies for scoring only. The approval retains the recorded F4 coverage limitations and defers 18 unresolved pilot state bindings. Preserve the 48 entries without numerical sources as excluded research definitions. The final dataset covers all 10,000 accounts and has passed bounded independent verification. AUD-01, AUD-02 and AUD-11 remain open. [Final dataset and limitations](full_training_execution_plan.md#final-frozen-publication)
