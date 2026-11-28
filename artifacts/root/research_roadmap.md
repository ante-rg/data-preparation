# Historical research roadmap

This record describes the feature studies and readiness gates before the final population release. Current operating instructions are in the [project README](../../README.md).

## 1. Research objective

We investigate whether temporal and sequential characteristics of chronological gambling activity provide useful information about future behavioral risk beyond conventional player-level aggregates. The intended application is responsible-gambling research and harm prevention.

The central research question is whether different feature extraction methodologies provide additional predictive value, individually or in combination, under a common, leakage-controlled evaluation protocol.

A future recorded self-exclusion activation is a candidate outcome, not a finalized label definition and not a clinical diagnosis. The target horizon, first versus recurrent activation, cohort eligibility, coverage and evaluation protocol remain research decisions unless newer repository documentation records their resolution.

## 2. Planned feature families

| ID | Method | Research role | Current status |
| --- | --- | --- | --- |
| F0 | Aggregated Statistics | Conventional baseline | The owner accepted the independently verified 66 state and 117 transition features on the Training pilot. The 63-feature full-history reference is preserved. |
| F1 | Hand-crafted Behavioral Features | Standalone expert-rule comparator | The Training pilot's 156 state and 213 transition features are independently verified and accepted by the owner. The 120-feature legacy reference is preserved. The separate 177-state-predictor and 240-transition-predictor game-aware candidate is independently verified and its bounded experiment is owner accepted. |
| F2 | Time Series Feature Extraction | Automated temporal characteristics | The owner accepted the independently verified experiment on the locked Training pilot and retained all six representations for comparison. |
| F3 | Sequential Pattern Mining | Automated discovery of recurring event subsequences | The owner accepted the independently verified session experiment and retained all twelve representations. |
| F4 | Hidden Markov Models | Learned latent states and transitions | The owner accepted the independently verified session experiment and retained F4-A1, F4-A2 and F4-B2. F4-B1 remains inconclusive. |

The owner accepted the independently verified bounded experiments for all five session families and the game-aware F1 follow-up with its original control. The accepted Training candidate and its approved freeze now underpin the verified 10,000-account release. All three partitions share 19 numerical representations, 234 marker columns and 56 Training-calibrated thresholds. All five families are standalone primary comparisons. F1 includes expert-defined loss-to-deposit and win-response measures. Combined sets are supplementary. [Final release and limitations](docs/full_training_execution_plan.md#final-frozen-publication)

The legacy F2 extractor is verified on synthetic cases and bounded, deterministic subsets of both v4 packages. The external audit and the independent re-verification of its scoped corrections are recorded in [research status](docs/research_status.md). The stored full-corpus matrices still represent the earlier F0/F1 run.

## 3. Dataset and verified progress

At the v4 audit checkpoint, the project had two input packages, p1 and p2, containing 10,000 account histories and 28,518,941 recorded events. The provider supplies one chronological CSV per account and separate account-currency metadata. Earlier demo files and reports represent different data scope.

Current v4 event columns (from the provider contract):

| Field | Meaning |
| --- | --- |
| `player_id` | Account/player identifier; grouping and joining, not a predictor |
| `event_id` | Event identifier; traceability and deduplication |
| `event_order` | Source event ordering |
| `timestamp` | Recorded UTC event time; availability semantics require verification |
| `event_type` | Event class |
| `game_id` | Game identifier |
| `bet_amount` | Wager amount |
| `win_amount` | Gross payout, including returned stake |
| `amount` | Signed financial or adjustment amount |
| `balance_after` | Reported available balance; diagnostic only |
| `funding_source` | Provider-derived REAL / BONUS / MIXED classification |

The provider documentation under the raw-data package directories is the primary source for detailed event semantics and limitations. Currency is supplied separately. `project_id` is intentionally not used at this stage; verify account namespace and identity rules before combining or splitting data.

The independent audit reports that all 93 then-existing tests passed, all 63 baseline definitions were independently reproduced across 30,000 descriptive observation rows, and sampled behavioral calculations reconciled. The 30,000 rows represent 10,000 accounts with three parameter variants, not independent individuals. The existing 183-column combined feature set is descriptive and not a validated prospective prediction dataset.

Refer to `AUDIT_REPORT.md` for evidence, reproduction commands, limitations and the exact audit scope. Recheck findings against current code before treating them as open or resolved.

## 4. Repository entry points

The active session workflow uses the common data, fixed FX and locked split entry points below. Legacy full-history exports remain available as comparison references.

| Path | Purpose |
| --- | --- |
| `src/gambling_research/loader.py` | Raw data loading |
| `src/gambling_research/validation.py` | Validation and identity checks |
| `src/gambling_research/normalization.py` | Typed event data and eligible complete-round mask |
| `src/gambling_research/eda/coverage.py` | PlayerView, coverage and continuity preparation |
| `src/gambling_research/eda/sessions.py` | Round session boundaries |
| `src/gambling_research/behavioral/analysis.py` | Rule-defined loss runs and bounded responses |
| `src/gambling_research/features/extraction.py` | History/window preparation and feature dispatch |
| `src/gambling_research/features/sequences.py` | Reusable event and round topology, source mapping and funding blocks |
| `src/gambling_research/features/activity_topology.py` | Versioned retrospective activity sessions, nested gaming blocks and candidate link context |
| `src/gambling_research/features/fixed_fx.py` | Offline Decimal conversion with a versioned nominal EUR snapshot |
| `src/gambling_research/features/common_data.py` | Shared account identities, session, gaming-block and link keys, source context and separate outcomes |
| `src/gambling_research/features/common_parquet.py` | Typed schema dictionary, coherent publication and verified common reader |
| `src/gambling_research/features/common_split.py` | Deterministic account-grouped assignment and immutable split reader |
| `src/gambling_research/features/f0_state.py` and `f0_transition.py` | Session-based aggregates and unrounded-endpoint changes on common keys |
| `src/gambling_research/features/family_publication.py` | Typed family publication with common and split binding |
| `src/gambling_research/features/f1_state_core.py`, `f1_financial.py` and `f1_transition.py` | Session-bounded behavioral summaries and direct adjacent-link relations |
| `src/gambling_research/features/time_series.py` | Event-indexed signals, catch22 characteristics and F2 diagnostics |
| `src/gambling_research/features/f2_session_signals.py` | Resolves accepted gaming blocks to source rounds and segments native-currency signals under both game policies |
| `src/gambling_research/features/f2_session_cache.py` | Immutable run-level catch22 estimates, verified cache reader and three run medians |
| `src/gambling_research/features/f2_session_matrices.py` | Session states, signed adjacent-link changes and separate coverage tables |
| `src/gambling_research/features/f2_session_readiness.py` and `f2_game_analysis.py` | Readiness, coverage, sensitivity and game-switch analysis |
| `audit/f2_session_pilot.py` | Training profile, cache extraction, six-variant publication and cache-bound family reader |
| `audit/f2_session_oracle.py` | Independent verification of sampled source histories and the published session F2 experiment |
| `audit/game_stake_pilot.py` | Accepted game-aware stake-change comparison using the pinned F2 and FX checkpoints |
| `src/gambling_research/features/f1_game_pairs.py` | Authenticated game identity, exact stake comparisons and shared-game weighting |
| `src/gambling_research/features/f1_game_responses.py` | Unrestricted, strict and matched-game trigger responses and financial endpoint comparisons |
| `src/gambling_research/features/f1_game_links.py` | Direct adjacent-session game composition and stake comparisons |
| `src/gambling_research/features/f1_game_history.py` | Past-only destination-game reference and frozen persistence evidence |
| `src/gambling_research/features/f1_game_readiness.py` and `audit/f1_game_aware_analysis.py` | Candidate readiness and descriptive comparison |
| `audit/f1_game_aware_pilot.py` | Experimental session F1 derivation, publication and original predictor parity |
| `audit/f1_game_aware_oracle.py` | Independent source replay, published matrix parity and artifact verification |
| `src/gambling_research/features/f3_session_tokens.py` | Source-ordered F3 tokens on activity envelopes with conservative continuity and game-aware modifiers |
| `src/gambling_research/features/f3_session_mining.py` and `f3_session_matrices.py` | Internal discovery partition, frozen scoring and typed common-key F3 matrices |
| `audit/f3_session_pilot.py` and `src/gambling_research/features/f3_session_analysis.py` | Bounded F3 profiling, discovery, publication and comparative analysis |
| `audit/f3_session_oracle.py` | Independent verification of sampled Training histories and all published F3 variants |
| `src/gambling_research/features/f4_session_data.py` | Resolves round emissions, game-independent or game-aware fragments, and native currency-specific or common EUR transformations |
| `src/gambling_research/features/f4_session_fit.py` | Fit-only transforms, whole-sequence sampling, discovery selection, and frozen HMM and GMM artifacts |
| `src/gambling_research/features/f4_session_matrices.py` | Frozen-model intrinsic features, signed adjacent-session changes and coverage on common keys |
| `src/gambling_research/features/f4_session_analysis.py` | Matched source-round conditional gains, state composition and emission interpretation |
| `audit/f4_session_pilot.py` | Authenticated preflight, profiling, discovery, final freeze, application and publication |
| `audit/f4_session_oracle.py` | Independent source sample, fit evidence, likelihood, feature and publication verification |
| `audit/behavioral_marker_phase_a.py` | Authenticates the locked Training dependencies, freezes discovery candidate rules and publishes aggregate Phase A evidence |
| `audit/marker_candidates_f01.py` and `audit/marker_candidates_f234.py` | Define separate feature-family marker candidates on the accepted matrices and coverage |
| `audit/behavioral_marker_phase_b.py` and `audit/marker_phase_b_f01.py` / `audit/marker_phase_b_f234.py` | Select owner-authorized pilot policies, freeze rules, score the authenticated pilot and publish marker evidence |
| `src/gambling_research/features/marker_publication.py` | Verify and read physical markers, F3 source references and scoped aliases with aligned coverage |
| `audit/behavioral_marker_review_amendment.py` | Publishes and reads the approved immutable Phase B marker delta against the pinned parent |
| `src/gambling_research/runtime.py` | Explicit launcher for Python-backed pandas strings in the session environments and their fork workers |
| `src/gambling_research/population/` | Locked scopes and grants, shared account traversal, Training-only fitting and calibration, frozen application, and verified publication |
| `src/gambling_research/features/export.py` | Feature bundle export and observation index |
| `src/gambling_research/features/io.py` | Verified feature reading |
| `src/gambling_research/features/publication.py` | Immutable feature generations and atomic publication |
| `config/features.toml` | Observation, funding and catch22 parameters |
| `config/eda_v4.toml` | Session and continuity policy |
| `data/processed/features/feature_dictionary.json` | Feature names, groups, definitions and units |
| `AUDIT_REPORT.md`, `audit/` | Independent audit report and evidence scripts, if retained |
| `audit/time_series_smoke.py` | Independent, aggregate-only local verification on a deterministic v4 subset |

Use the root README and current project configuration for actual installation, execution and test commands. Do not create a competing setup guide here.

## 5. Shared data flow

The retrospective session workflow uses the accepted Common Data Layer and the immutable account-level split. The existing bounded pilot uses the exact locked Training roster.

```text
Implemented locked Training pilots
Provider-v4 histories + currency and lock metadata
    -> validation and shared PlayerView admission
    -> versioned Common Data Layer
         -> activity sessions, gaming blocks and ordered eligible links
         -> separate context, coverage, split assignments and administrative outcomes
    -> numerical extraction on common state and eligible-link keys
         -> F0 aggregates
         -> F1 original and game-aware features
              -> separate past-only destination-opportunity evidence
         -> F2 shared run cache and six segmentation/weighting variants
         -> F3 tokens -> Training-pilot discovery -> frozen vocabularies -> motif scoring
         -> F4 emissions -> Training-pilot fit folds -> frozen models -> inference
    -> verified numerical family publications and aligned diagnostic tables
    -> Phase A discovery-only population calibration -> frozen rules -> internal application
    -> accepted Phase B marker derivation plus approved immutable amendment
         -> state and transition markers on the common keys
         -> separate earlier-session history and destination-history markers
         -> three-valued evidence, registries and authenticated references
    -> verified publication and read-back

Full-Training and holdout workflow, subject to separate owner authorization
Complete locked Training -> verified common shards
    |-- F0/F1 extraction and separate histories
    |-- F2 run cache and matrix derivation
    |-- F3 Training discovery -> frozen vocabulary -> Training motif scoring
    `-- F4 grouped Training fitting -> frozen model and transform -> Training inference
All approved standalone Training publications
    -> complete eligible descriptor slices -> equal-account population calibration
    -> final marker registry freeze -> independently verified Training publication
    -> separately authorized Validation and Internal Test application using the same freeze
    -> authenticated release with separate numerical, marker, historical and controlled scopes
```

The population entry point authenticates the exact locked roster before source access. A shared account traversal produces common shards and reusable F0–F4 evidence. P480 and P960 learn their own F3 vocabularies and marker thresholds. F4 profiles measure fitting workloads and use accepted frozen pilot models for a separate application timing reference. The complete Training runner discovers F3 on the 7,000 locked Training accounts and binds F4 fitting to reviewed structural coverage. A restricted reader exposes features, markers, coverage and historical context by explicit role. [Population scope, resource configuration and reader](docs/population_pipeline_contract.md) · [Complete Training workflow](docs/full_training_execution_plan.md)

The game-aware F1 checkpoint binds the historical-context evidence separately from both intrinsic state and transition predictors. [Game-aware F1 report](docs/f1_game_aware_implementation_report.md)

The Phase A entry point reads authenticated publications and coverage without re-extraction. It keeps intrinsic state, eligible adjacent links and historical context distinct, freezes rules on the 192 discovery accounts, and reports descriptive transfer on 48 previously explored Training accounts. [Phase A design](docs/behavioral_marker_design.md) · [Threshold analysis](docs/behavioral_marker_threshold_analysis.md)

The owner accepted Phase B and approved the immutable pilot amendment. The active catalog includes 264 primary definitions and 36 F3 variant aliases with its own coverage, rule registry and provenance. The verified reader resolves the family-specific grids on the common state or eligible-link keys. Session history and destination opportunities have their own scopes. [Phase B contract](docs/behavioral_marker_contract.md) · [Commands](README.md#behavioral-marker-phase-b)

Family-specific caches are bound dependencies of the representations that use them. The F2 cache shares equivalent run estimates across segmentation and aggregation variants. The family reader verifies common keys, split binding and artifact integrity. The F2 reader also verifies the pinned cache dependency. F3 binds each generation to its discovery evidence, frozen vocabularies, exact internal partition and token checkpoints. F4 binds the models and transformations to the authenticated discovery partitions, fit samples, common generation and source fingerprints. Each retained F4 representation publishes verified state, transition and separate coverage matrices on the common keys. [Common Data Layer contract](docs/session_common_contract.md) · [Session F2 report](docs/f2_session_implementation_report.md) · [Session F4 report](docs/f4_session_implementation_report.md)

The supplied `PlayerView` exposes normalized events, eligible rounds, account identity and currency. The legacy exporter also supports explicit half-open cutoff windows. In `features.toml`, its default is full-history mode, with exploratory window lengths of 7/14/30 days and round-session gaps of 15/30/60 minutes.

## 6. Shared sequences and F2

### Legacy full-history F2 and shared sequences

The legacy F3 and F4 pilots use `prepare_sequences(view, gap_minutes)`. It exposes the full source-ordered timeline, continuity segments, and same-funding round blocks with session IDs and event slices. The original events include financial activity and continuity markers. A method can use a view over the full event timeline or build numeric observations from the round blocks. Preserve source mapping, segment boundaries and the declared observation index when building either representation.

The legacy exporter offers F2 as an opt-in feature group and uses `pycatch22` 1.0.2 on five round-indexed signals. The minimum defaults to 24 consecutive finite values. Unavailable, short and constant runs have explicit coverage counts. Observation values aggregate finite characteristic estimates by the unweighted median across eligible runs. The default F0/F1 predictor exports remain available under their existing names. With F2 enabled, `combined.csv` includes 513 predictors and the coverage diagnostics remain in a separate aligned file. See the [sequence and signal contract](docs/research_decisions.md#shared-sequences-and-catch22-f2) and [operational commands](README.md#optional-catch22-feature-group).

On a 15-history v4 smoke sample, independent checks matched all 103,950 F2 cells and 43,470 diagnostic cells across 315 observations. The check also matched all 57,645 prior F0/F1 values and the observation index. A synthetic test verifies the intentional first-loss left-censoring correction. Review feature coverage and segmentation sensitivity before committing to a study-wide F2 configuration. Full-corpus F2 output and performance remain unverified.

### Verified session-based F2 experiment

The session experiment uses the accepted Common Data Layer and the locked 240-account Training pilot. Policy A uses the common gaming blocks. Policy B adds game boundaries for monetary signals and resets the stake-change predecessor at each boundary. Pace values and coverage match across policies. Both policies use the pinned catch22 backend and the 24-sample minimum.

The six variants compare equal-run, sample-count and square-root sample-count medians separately under each policy. They derive from one immutable run cache and each publish 2,083 session states and 1,807 eligible adjacent-link transitions, with 330 predictors per matrix. The owner accepted the independently verified comparison. The owner approved F2-A2 for the primary population comparison and retained the other five as alternatives. [Session F2 contract](docs/f2_session_contract.md) · [Implementation and verification](docs/f2_session_implementation_report.md)

## 7. Subsequent research stages

The bounded [game-aware stake-change analysis](docs/game_aware_stake_change_report.md) uses the verified session F2 Training checkpoint and frozen EUR scale. The owner accepted the analysis and approved provisional cross-game cutoffs of EUR 1 and 50% for F3, with EUR 0.20 and 25% for sensitivity. Destination-game references use a principal minimum of 20 prior observations. Historical stake references and complete five- and ten-round persistence descriptors remain separate from F3 tokens.

### F3 — Sequential Pattern Mining

The completed legacy descriptive pilot mines contiguous retained-event sequences of length two to four and counts discovery support once per account. It preserves round outcomes and funding in a composite token and uses the full normalized timeline to retain eligible financial events inside round sessions. A frozen vocabulary per session-gap setting scores separate application accounts on the common full-history observation keys. See the [approved design](docs/research_decisions.md#descriptive-f3-sequential-pattern-pilot) and [verified results](docs/research_status.md#descriptive-f3-pilot-results).

The approved v2 extension compares original and augmented tokens, contiguous and bounded-gap matching, global and category-based selection, and four scoring methods on the same 30-minute keys. The entire comparison and independent verification are complete. Prospective scoring still requires an approved observation and evaluation design. [F3 v2 report](docs/f3_v2_implementation_report.md)

Session F3 uses 192 discovery and 48 application accounts inside the accepted Training roster. The owner accepted all eight main and four sensitivity variants with 2,083 state rows and 1,807 eligible-link rows each. The four sensitivity vocabularies and numerical payloads equal their corresponding primary payloads on this pilot. The owner has since approved F3-A2, four alternatives and two conditional sensitivities for the population portfolio. [F3 session contract](docs/f3_session_contract.md) · [Comparison](docs/f3_session_implementation_report.md)

### F4 — Hidden Markov Models

The [approved descriptive F4 design](docs/research_decisions.md#approved-descriptive-f4-experimental-design) uses round-indexed stake, signed net result and elapsed time. It specifies same-funding blocks, fit-only transformations, independent Gaussian mixture comparators, frozen application and the approved whole-sequence fitting cap. See the [F4 implementation report](docs/f4_implementation_report.md) for results and scope.

The legacy experiment is independently verified and preserved. The owner accepted the four-variant session comparison on the locked F3 internal partition after independent audit. F4-A1, F4-A2 and F4-B2 publish two-state representations with 22 predictors per matrix. F4-B1 retains diagnostics for the matched four-component GMM stability failure. The owner approved F4-A2 for the primary population comparison and retained F4-A1 and F4-B2 as alternatives. [Session F4 contract](docs/f4_session_contract.md) · [Results and audit](docs/f4_session_implementation_report.md)

Fit a shared model with separate sequence lengths, seeded initialization, convergence checks and a justified number of states. Do not fit unrelated per-account models and compare their arbitrary state IDs as if aligned. Use frozen state parameters on held-out windows. Extract account/window-specific state occupancy, empirical transition characteristics, durations, switches, terminal-state probabilities and normalized log likelihood as appropriate. Global transition parameters are not account-specific predictors. State duration units must distinguish steps from elapsed time. Use prefix-only inference for any online features. Interpret latent states statistically, not as diagnoses.

### Session architecture foundation

The owner authorized Phase 1 after the verified preflight. Activity sessions use qualifying activity and a strict gap greater than 60 minutes. Gaming uses a separate configurable gap, also set to 60 minutes, and conservative continuity rules. Treat the supplied histories as complete for retrospective extraction, admit extract-edge and short sessions, and keep recorded administrative outcomes separate. AUD-01, AUD-02 and AUD-11 remain open. [Preflight report](docs/session_architecture_preflight.md) · [Approved decisions and feature adaptation](docs/research_decisions.md#approved-session-architecture-foundation)

The owner accepted Phases 1–4 and the independently verified F0, F1 and F2 experiments. Session F2 uses that common generation, exact locked split and Training pilot. It publishes six standalone 330-feature representations for comparison. [F2 report](docs/f2_session_implementation_report.md) Internal Test excludes documented targeted accounts and follows aggregate exploration of the supplied extract. Preserve the owner-only research identity key and exact locked manifest. [Common data and family contract](docs/session_common_contract.md) · [F0 report](docs/f0_session_implementation_report.md) · [F1 report](docs/f1_session_implementation_report.md)

### Roadmap after bounded verification

The owner accepted the game-aware F1 experiment alongside the original control, accepted marker Phases A and B and approved the scoped pilot amendment. [Research decisions](docs/research_decisions.md#accepted-phase-b-and-approved-marker-amendments)

1. Game-aware session F1 accepted. The original and game-aware representations remain available.
2. Behavioral markers Phase A accepted. Preserve both historical generations.
3. Behavioral markers Phase B accepted. The approved immutable amendment preserves the source publications and common keys.
4. The owner approved the exact Training freeze. Both locked holdouts were generated with the frozen dependencies. The final publication and bounded independent verification reconciled all 10,000 accounts. [Owner decision](docs/research_decisions.md#accepted-training-freeze-and-final-publication) · [Final results](docs/full_training_execution_plan.md#final-frozen-publication)
5. Data Engineering release cleanup requires separate authorization.
6. ML Engineer handoff with active reproduction code, final dictionaries and datasets, frozen dependencies, tests, instructions and research limitations. Historical development evidence is planned for a future `artifacts/` archive.

### Comparative evaluation (later)

The five primary comparisons are F0 Aggregated Statistics, F1 Hand-crafted Behavioral Features, F2 Time Series Feature Extraction, F3 Sequential Pattern Mining and F4 Hidden Markov Models. Each family publishes independent intrinsic state and transition matrices on shared indices for the bounded Training pilot. The approved portfolio uses game-aware F1 as the recommended F1 representation and the original F1 as its alternative control. The accepted Phase B pilot and amendment bind each selected indicator to its exact numerical representation. The approved portfolio preserves a standalone comparison for all five methodologies and reports scope-specific evaluability, thresholds and aliases. The 240-account replay and the completed 480- and 960-account Training profiles provide compatibility and resource evidence. Their results remain descriptive. Combined sets such as F0+F1, F0+F2, F0+F3, F0+F4 and all five together are supplementary experiments.

Downstream clustering, predictive modeling and comparative ML evaluation are outside Data Engineering. Any later evaluation requires a common cohort and index, a frozen protocol, training-only fitting and a separate review of the temporal and outcome design. If later inner Training cross-validation is used for performance claims, learn the vocabulary, transforms, models, thresholds and preprocessing within each fitting fold, or use a separately justified evaluation design. The full-Training freeze is for locked application.

## 8. Audit priorities and research-readiness gate

The historical audit found descriptive validation, EDA and feature engineering usable with limitations. The prospective research gate remains open.

| Finding | Current status |
| --- | --- |
| AUD-01 | Define prospective observation index and equal, justified windows; do not train on full-history descriptive matrices. |
| AUD-02 | Verify point-in-time availability of derived rounds, withdrawals, funding and reconciliation information, or restrict prospective inputs. |
| AUD-03 | Feature admission now rejects duplicate event identities and repeated account IDs in the admitted scope. Provider namespace and linkage questions remain. |
| AUD-04 | Malformed diagnostic balances no longer exclude otherwise valid observations. |
| AUD-05 | A witnessed order-gap barrier on the first loss resets the operational run. |
| AUD-06 | Blank and whitespace-only required identifiers are rejected. |
| AUD-07 | Feature generations publish atomically, with hashed artifacts and verified reading. Standalone EDA and behavioral report publication remain open. |
| AUD-08 | F2 retains residual action barriers and publishes coverage counts. Provider reconciliation and alternate barrier sensitivity remain open. |
| AUD-09 | Continuity preparation is shared, redundant window timestamp parsing was removed, baseline aggregates are reused across gaps, and export identity uses disk. Full-corpus F2 cost and EDA validation memory remain open. |
| AUD-10 | Feature runtime provenance and monetary dictionary units are corrected. Older EDA presentation findings remain open. |
| AUD-11 | Establish sampling, outcome ascertainment, eligibility and follow-up coverage. |

Prototype extractors can proceed on descriptive data. Resolve AUD-01, AUD-02 and AUD-11 before comparative predictive evaluation.

In particular, a timestamp cutoff alone cannot establish leakage-free data: the provider may retrospectively classify withdrawals or construct records and barriers. Lack of an event does not establish complete observation. Provider filename flags and recorded self-exclusion activations must be reconciled before label construction.
