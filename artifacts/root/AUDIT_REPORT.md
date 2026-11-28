# Independent technical and research methodology audit

## Executive Summary

**Decision for the current research stage.** The v4 results support descriptive analysis of observed events and complete rounds. Hold predictive modeling and the proposed four-method comparison. The current matrices include complete supplied histories of unequal duration. An explicit cutoff mode exists, but it does not establish what information was available at the cutoff, who was under observation, or when a valid outcome could be measured. Only the aggregated baseline of the four proposed methodologies exists.

I independently parsed 28,518,941 records across all 10,000 v4 histories, reproduced all 63 baseline feature definitions across the 30,000 observation rows, and reconciled core validation and EDA totals. A separate forward-scan implementation reproduced 4,320 behavioral feature cells and 8,241 behavioral EDA cells across 12 selected histories. All 93 existing automated tests passed. Fresh full-corpus runs reproduced the validation results, numerical EDA outputs and all feature bundle content hashes. Synthetic checks exposed inconsistencies in feature admission, optional-balance validation, required identifier validation and first-run censoring. Fault injection also demonstrated publication consistency failures in temporary test bundles. The audit also identified a point-in-time risk in provider-derived records that arithmetic reconciliation cannot resolve.

Scope was the working tree as supplied, including uncommitted project work. I inspected the Python modules, tests, configuration, README, research decisions, provider documentation, raw CSVs and current output tables, provenance and figures. The notebooks directory is empty. The ten demo histories and older reports document earlier data scope. The full independent audit uses the current v4 p1/p2 inputs and their matching outputs. Older full and compact reports were inspected as historical artifacts. Their earlier input scope was not reconstructed. The only workspace additions are audit files.

## Implementation Coverage

| Expected capability | Status | Evidence and scope |
| --- | --- | --- |
| CSV shape, UTF-8/BOM, missingness, type checks and SHA-256 | Implemented | Loader preserves source values and record order. Malformed records are reported separately from rectangular row counts. |
| Player and event identifiers, duplicates, chronology, source-order ties | Partially implemented | Validator checks row uniqueness, per-history player cardinality, ties, reversals and order gaps. Required whitespace-only IDs pass. Feature admission omits cross-history checks. See AUD-03 and AUD-06. |
| Explicit currency mapping, REAL/BONUS/MIXED and event semantics | Implemented for observed records | Separate monetary scopes, no project_id use, no standalone-action reconstruction. Settled cash flow and funding allocations are unverified. |
| Optional wallet diagnostics | Incorrectly implemented for malformed balances | Negative/missing balances are diagnostic. A nonempty unparseable balance blocks valid unrelated activity. See AUD-04. |
| Descriptive EDA | Implemented | UTC counts, funding totals, transactions, sessions and gap sensitivity, interval statistics, coverage windows and figures. |
| Loss streaks, deposit links and significant-win responses | Partially implemented | Runs, matched deposits, bounded stake and intensity responses exist. One left-censoring edge case fails. |
| Winning streaks and general stake increases/decreases | Partially implemented | Net-winning rounds are counted and stake changes are quantified around selected triggers. Consecutive winning streaks and general transition counts/distributions are absent. |
| Aggregated baseline and hand-defined behavioral features | Implemented for descriptive use | Baseline 63, loss/deposit 78, win response 42, exact combined union 183. One quality-control path differs from EDA. |
| Equal observation windows | Partially implemented | Explicit per-account cutoffs support half-open windows. Default matrices use entire histories. Eligibility, coverage and label horizons remain research decisions. |
| Time-series extraction, such as tsfresh or catch22 | Not implemented | There is no signal builder, event-indexed or resampled series contract, minimum-length policy or extraction runner. Gap and activity summaries are descriptive aggregates. |
| Sequential mining, such as PrefixSpan | Not implemented | There is no tokenizer, fitted pattern vocabulary, support definition, overlap policy or scoring of unseen histories. Hand-written behavioral rules do not mine patterns. |
| HMM | Not implemented | There is no observation encoding, sequence lengths at fit, state model, scaler, convergence diagnostics, transitions, occupancy or duration estimator. |
| Target and evaluation, training-only fitting | Not implemented | No labels, folds, imputer, scaler, feature selection, model fit or scoring pipeline. The feature reader separates context from numeric columns. |
| Provider claims of continuous coverage, exact wallet history and actual information availability | Not verified | The files contain neither a coverage ledger nor as-of revisions and withdrawal status times. |

## Findings

Severity applies to the stated scope. Critical findings below are blockers for the proposed predictive study. Confirmed software defects have a separately stated reproduction and affected scope.

### AUD-01 · Critical · Current matrices are unsuitable as prediction snapshots

- **Affected** [config/features.toml](config/features.toml#L3), [export_features](src/gambling_research/features/export.py#L107), [window_tables](src/gambling_research/eda/windows.py#L12).
- **Expected** Each prospective observation should use a predeclared, outcome-independent index time, a fixed lookback and a separate follow-up horizon with sufficient coverage. Split and score by research unit.
- **Actual and evidence** The published index has 30,000 full-history rows with blank cutoff fields and three parameter variants for each of 10,000 accounts. All eligible activity through the last recorded timestamp contributes. The observed span ranges from about five minutes to 1,768 days, with a median of 147 days. The EDA anchors its trailing windows at that last timestamp. Raw data contain post-activation rounds. The export documents these matrices as descriptive and currently carries no outcome column.
- **Impact** Pairing these matrices with same-history self-exclusion status can include post-outcome behavior and variable follow-up. Row-wise splitting can expose near replicas of the same account across partitions. No prospective evaluation or measured leakage effect currently exists.
- **Recommended solution** Define a common observation/target index, event eligibility and forward label rules, then recompute every method over that index with grouped, time-aware splits. Keep the descriptive artifacts outside the prospective evaluation.

### AUD-02 · Critical · Point-in-time availability is unverified for derived records

- **Affected** [provider p1 data contract](data/raw/p1/README.md#L27), [provider p2 data contract](data/raw/p2/README.md#L27), [prepare_window](src/gambling_research/features/extraction.py#L16), [financial_tables](src/gambling_research/eda/financial.py#L26), [continuity configuration](config/eda_v4.toml#L17).
- **Expected** A feature row at time T should use facts observable before T. Preserve occurrence time separately from status resolution or first availability wherever semantics differ.
- **Actual and evidence** The provider represents completed withdrawals at request time and distinguishes requests that eventually cancel. It also retrospectively combines some rounds, derives funding, and inserts reconciliation records used as continuity barriers. The code filters by a single timestamp and consumes these supplied classifications. No as-of status, revision time or source audit trail was supplied. The described request/completion timing alone permits a request before T and a completion after T to appear as a completed withdrawal in X at T. Frequency and direction of bias cannot be established from these CSVs.
- **Impact** Correct half-open filtering does not establish leakage-free predictors. Event-type and continuity features can inherit retrospective information even when they exclude all rows timestamped after T.
- **Recommended solution** Obtain event-level availability and status timestamps or auditable point-in-time exports. Restrict prospective experiments to fields and event classes with verified availability. Add a delayed-status cutoff test.

### AUD-03 · High · Feature export bypasses cross-history identity checks

- **Affected** [validate_dataset](src/gambling_research/validation.py#L191), [iter_prepared](src/gambling_research/eda/coverage.py#L32), [package_catalog](src/gambling_research/features/export.py#L25), [export_features](src/gambling_research/features/export.py#L107), [_prepare_selected](src/gambling_research/features/extraction.py#L44).
- **Expected** Apply the same declared account and event identity rules across feature families and descriptive EDA. Resolve namespace and grouping rules across packages before joining or splitting.
- **Actual and evidence** Two valid one-round histories with distinct player IDs and the same event ID produced zero eligible EDA histories and two exported accounts. Export checks file-local uniqueness and keys currency mappings by package and player, without a shared dataset-wide event-ID gate.
- **Impact** Future duplicate or overlapping histories can enter feature matrices, inflate evidence and yield train/test contamination. The supplied validation reports show no duplicates within either v4 package. No player ID is shared between packages in the raw scan. An exact external sort of the supplied event-ID column across both packages returned no duplicate IDs.
- **Recommended solution** Share an identity and admission contract that can be tested independently of label generation. Make scope explicit for windowed data and reject or explicitly resolve duplicates and repeated entities.

### AUD-04 · Medium · A malformed optional balance blocks valid behavioral data

- **Affected** [validate_file](src/gambling_research/validation.py#L53), [blocking_errors](src/gambling_research/eda/coverage.py#L13), [_prepare_selected](src/gambling_research/features/extraction.py#L44).
- **Expected** Report the invalid balance and exclude it from wallet comparisons. Preserve otherwise valid round and cash-event observations under the documented diagnostic-only balance policy.
- **Actual and evidence** One valid losing round with `balance_after=corrupted` produced `invalid_balance_after` as a blocking error. The same row with a blank balance remained usable. A comparable problem exists if a malformed, semantically unused monetary field on a non-round event receives a blanket type error.
- **Impact** Data availability and cohort membership can depend on a field that is excluded from the behavioral estimands. No invalid balance parse appeared in the current package reports.
- **Recommended solution** Classify validation by event and analytic use. Preserve a diagnostic and explicit excluded wallet transitions, without using balance to infer missing flows.

### AUD-05 · Medium · First losing round can be incorrectly left-censored

- **Affected** [_prepare_selected](src/gambling_research/features/extraction.py#L50), [iter_prepared](src/gambling_research/eda/coverage.py#L59), [analyze_context](src/gambling_research/behavioral/analysis.py#L39) and [run start](src/gambling_research/behavioral/analysis.py#L98).
- **Expected** Under the chosen continuity rule, a recorded order-gap barrier immediately before the first included losing round is an observed reset of the operational run. Keep source-history completeness separately unverified.
- **Actual and evidence** A status event at order 1 followed by a losing round at order 3 places the barrier on the round row. The first-run logic tests strictly smaller row positions. Expected left-censored count 0 under the chosen reset rule, actual 1. The independently sampled v4 behavior cells matched, so the current frequency is unquantified.
- **Impact** Can inflate left-censoring counts used in behavioral summaries and features, with no demonstrated change to loss totals.
- **Recommended solution** Treat a barrier on a round as occurring before that round, or document a distinct censoring policy for missing order spans. Test both gaps and barriers preceding the first round.

### AUD-06 · Medium · Whitespace-only required identifiers pass

- **Affected** [validate_file](src/gambling_research/validation.py#L46), [complete_round_mask](src/gambling_research/normalization.py#L36).
- **Expected** Preserve original strings and flag blank or all-whitespace required identities before they qualify a row for analysis. Apply any stricter format only once the provider confirms it.
- **Actual and evidence** A valid amount/funding ROUND with `event_id=' '` and `game_id=' '` passed with no error and qualified as a complete round. A literal empty string takes the missing-value path.
- **Impact** Invalid game IDs can affect game diversity, and invalid identity values can defeat deduplication or produce spurious grouping.
- **Recommended solution** Use explicit identifier validation with raw values retained in examples.

### AUD-07 · Medium · EDA and feature publication can leave mixed-generation artifacts

- **Affected** [write_eda](src/gambling_research/eda/report.py#L144), [write_behavioral](src/gambling_research/behavioral/report.py#L27), [export_features](src/gambling_research/features/export.py#L176), [load_feature_set](src/gambling_research/features/io.py#L8).
- **Expected** Readers should observe one complete generation. A failed publication or rerun should preserve a readable prior generation or unmistakably invalidate the output.
- **Actual and evidence** EDA and behavioral EDA open final CSV paths for truncating writes and only update provenance after processing. Their provenance lists paths without content hashes. Feature calculations are staged, but each file is independently renamed into the prior directory. A failure after one replacement or concurrent writers can leave mixed versions. The feature reader checks hashes for files it opens and will reject mismatching artifacts. Fault injection on the feature export reproduced this case. After changing a fixture stake and failing the combined CSV rename, the baseline had already been replaced and the previous manifest rejected it. A second injected interruption left the original EDA provenance beside a truncated financial table. Neither failure appeared on the supplied outputs.
- **Impact** A prior EDA provenance file can coexist with partial tables after failure. A previously valid feature bundle can become unreadable even though staging successfully protects against calculation failures.
- **Recommended solution** Publish an immutable versioned directory behind one atomic generation pointer. Include content hashes for EDA artifacts, test failure during publication, and document concurrent-writer behavior.

### AUD-08 · Medium · Residual events constrain financial and sequence interpretation

- **Affected** [complete_round_mask](src/gambling_research/normalization.py#L36), [financial_tables](src/gambling_research/eda/financial.py#L26), [config/eda_v4.toml](config/eda_v4.toml#L17), [provider limitations](data/raw/p1/README.md#L45).
- **Expected** Account for what each metric excludes and test sensitivity to source-specific gaps and barriers. Use settled cash-flow or whole-play claims only after source reconciliation.
- **Actual and evidence** The raw scan found 25,000 standalone `GameAction:*` rows, of which 24,622 have a populated bet or win field, including any zero-valued fields. The validator reports 102 unknown event rows and 2,569,655 heuristic balance residuals across both packages. None is automatically turned into a round. The funding split is unavailable for 20,549 MIXED rounds, and the provider documents 1,157 withdrawal exceptions. The generated reports describe these exclusions. A single ambiguous event, gap or configured correction can split an otherwise short interval.
- **Impact** Valid complete-round totals can underrepresent activity involving standalone actions or free spins. Session, run and response estimates can vary with the rate of provider-derived breaks. A deposit link can span days under the current definition.
- **Recommended solution** Retain per-account/category completeness indicators, compare alternate gap and correction rules, and ask the provider for trusted grouping identifiers and withdrawal lifecycle details. Do not pair standalone events by adjacency.

### AUD-09 · Medium · Repeated work and cohort-sized validation state limit scaling

- **Affected** [HistoryFiles](src/gambling_research/loader.py#L50), [validate_dataset](src/gambling_research/validation.py#L143), [activity_tables](src/gambling_research/eda/activity.py#L16), [analyze_context](src/gambling_research/behavioral/analysis.py#L26), [export_features](src/gambling_research/features/export.py#L119).
- **Expected** Stream account-sized event state and quantify where total workload or retained memory grows with the corpus.
- **Actual and evidence** The lazy loader and streamed detail tables avoid loading the whole event corpus into a DataFrame. Validation still builds a Counter over all event IDs and retains per-file findings. The audited packages contain about 17.3 million and 11.2 million events. Each normal EDA command revalidates and rereads inputs. Hourly counts scan rounds 24 times, and extraction repeats normalization or aggregations across contexts. Behavioral analysis materializes Python round dictionaries and prefix arrays for each analyzed context.
- **Impact** Validation memory is proportional to distinct events. Runtime increases with repeated window/gap passes and large individual histories. Runtime and memory measured on the audit host are reported below. No load limit beyond these packages was established.
- **Recommended solution** Profile before redesign. Consider bounded external duplicate detection, one-pass temporal bins and reusable gap-independent aggregates where measurements justify the change. EDA and extraction duplicate continuity preparation, which raises maintenance cost and already differs in dataset admission.

### AUD-10 · Low · Documentation and presentation have minor scope drift

- **Affected** [README.md](README.md#L64), [EDA summary](src/gambling_research/eda/report.py#L275), [behavioral summary](src/gambling_research/behavioral/report.py#L94), [feature provenance](src/gambling_research/features/export.py#L167).
- **Expected** Distinguish legacy and v4 profiles, state which outputs exist, and record the interpreter and dependency versions needed to rebuild outputs.
- **Actual and evidence** README event guidance calls `BalanceCorrection` unknown for the older profile, while v4 recognizes it and treats it as a barrier. The behavioral report says feature extraction remains deferred after a working export now exists. Compact EDA describes optional interval CSVs even when inactive. Feature provenance includes input/config and code hashes plus artifact hashes, but no exact runtime tuple. The requirements file provides pinned dependencies separately. The reviewed cohort and timeline plots use labeled UTC and native currency with descriptive selection notes. Long spans, overlapping stake marks and repeated exclusion markers can conceal short changes. Session `rounds_per_elapsed_minute` counts endpoint rounds over first-to-last elapsed time. Treat it as observed session density, especially for short sessions, and distinguish it from an inter-arrival frequency of `(n-1)/elapsed`.
- **Impact** Readers may mistake legacy assumptions, inactive files or short-span density for current findings. Reproduction across environments requires matching versions independently.
- **Recommended solution** Patch the scope descriptions and runtime provenance, label the session intensity denominator and use smaller time slices when inspecting individual sequences.

### AUD-11 · High · Target ascertainment and cohort selection are unresolved

- **Affected** [provider p1 scope](data/raw/p1/README.md#L1), [provider p2 scope](data/raw/p2/README.md#L1), [coverage preparation](src/gambling_research/eda/coverage.py#L74), [feature observation metadata](src/gambling_research/features/export.py#L135).
- **Expected** Establish who could have been included and who is observable through the outcome horizon. Verify labels against a defined source and scheme before estimating performance or prevalence.
- **Actual and evidence** The package descriptions count suffix-flagged accounts. Direct scanning found six disagreements between the supplied suffix and activation in the event table. The v4 histories all have at least 200 eligible rounds, but no minimum-activity admission rule was supplied. Package counts, extraction clocks and follow-up do not establish sampling probabilities or comparable candidate risk sets. The current code leaves coverage unverified and exports no labels.
- **Impact** Activations, absence of a recorded activation and suffix flags define potentially different cohorts. Selection on account activity and differential observation can limit prospective performance estimates and generalization. The specific inclusion mechanism and its effect remain unverified.
- **Recommended solution** Obtain the sampling and label protocol, adjudicate discordant records and build a cohort flow diagram with outcome ascertainment, eligibility and censoring checks. Treat any prevalence or external validity estimate as unsupported until the sampling frame is established.

## Independent Verification Results

Checks used the standard-library CSV, Decimal, datetime, statistics and hashing APIs for expected values. The behavioral oracle uses a forward event scan and direct round slices, independently of the production prefix sums and bisect approach. Floating summaries were compared at a tolerance of 1e-12 relative to the greater of 1 or the actual magnitude. Count checks in the corpus were also reconciled directly as integers. The sample takes the first three ordinary and first three SE-suffixed CSV paths in lexical order per package. It is a deterministic test sample with no population interpretation.

| Metric or feature and fixture | Expected value | Actual value | Status |
| --- | --- | --- | --- |
| v4 p1 / p2 histories and events from original CSVs | 4,532 / 5,468 histories and 17,321,240 / 11,197,701 events | Same | Match |
| Eligible rounds p1 / p2 and funding counts | 17,215,494 / 11,112,977. P1 REAL/BONUS/MIXED 10,624,079 / 6,579,854 / 11,561. P2 6,303,116 / 4,800,873 / 8,988 | Same | Match |
| Sessions at 15 / 30 / 60 minutes, from independent timestamp and barrier scan | P1 67,446 / 62,448 / 58,615. P2 71,654 / 67,448 / 49,080 | Same | Match |
| P1 first ordinary source path, REAL ROUND money and sample stake SD | 2,766 rounds, wager 1,694.40, win 2,833.59, net +1,139.19 EUR, SD ≈2.404116585 | Same | Match |
| Wallet diagnostic on 12 selected histories, adjacent orders and absolute residual >0.01 | P1 20,687 comparable / 2,769 flagged. P2 32,408 comparable / 1,049 flagged | Same. Flags are arithmetic diagnostics | Match |
| All baseline columns in current feature CSV | 63 × 30,000 = 1,890,000 cells from raw, including blanks and zeros | 0 differences | Match |
| Per-account loss-run round totals and significant-win triggers | Independently count losses and positive-stake gross payouts ≥10× by funding | Both agree on all row/gap/funding variants | Match |
| Additional descriptive EDA fields on 12 raw histories | Daily and hourly bins, observed spans, interval quantiles and pairs, session and funding details, retrospective boundaries and money | 13,962 checked cells agree | Match |
| Behavioral metrics on the same 12 histories | All loss/deposit and win-response columns for 36 feature observations, plus 7/14/30-day × 15/30/60-minute behavioral summaries | 4,320 feature and 8,241 EDA cells agree | Match |
| Aligned feature bundle and provenance | 30,000 unique IDs, identical row order, combined equals column union, 10,000 history hashes and four provider input-support hashes | Same, with all recorded feature artifact and source-code hashes matching | Match |
| Explicit-cutoff CLI on 12 copied raw histories at a fixed 2024-04-01 UTC smoke-test cutoff | 108 aligned rows, 72 empty rows and equivalent independently sliced sequences | Counts agree and 12,960 behavioral cells match | Match |
| One losing REAL round at stake 2 and no deposits | One round, zero deposits, undefined mean deposit gap and stake SD, session duration zero | Same | Match |
| Synthetic sequence 2→3→6→2→4 and a later REAL stake 1. One BONUS stake 1. One tied deposit and three unpaired GameActions | REAL 6 rounds, wager 18, net +14, 3 break-evens. BONUS 1 round, wager 1, net −1. Three actions excluded | Same | Match |
| Two consecutive losses, tied deposit 20, next eligible stake 6 after stake 3 | Longest run 2, observed loss 4, one link, 0 seconds delay, +100% continued-play stake change | Same | Match |
| Synthetic credit and debits | Deposit 20, withdrawal magnitude 5, bonus credit 7, bonus debit 2, free-round bonus payout 3 | Same | Match |
| Gross win 20 at stake 2, next stake 4 before ambiguity | One significant win, one truncated response, zero complete, +100% mean truncated stake change | Same | Match |
| Gross win 100 at stake 10, followed by ten break-even stake-5 rounds in the same block | 1 complete response, 0 truncated, −50% mean complete stake change | Same | Match |
| 15/30-minute session sensitivity with ambiguous actions and a later 16-minute gap, status event and resumed play | 3 / 2 sessions, one round after self-exclusion retained | Same | Match |
| Explicit 7-day window with two left-edge ties and two right-edge ties | Orders 2 and 3 only | Orders 2 and 3 | Match |
| Valid amounts with unparseable balance | One eligible round under diagnostic-only balance policy | History rejected | Mismatch, AUD-04 |
| Whitespace-only event and game ID | Invalid required identifiers | Eligible with no validation error | Mismatch, AUD-06 |
| First losing round with gap from order 1 to 3 | 0 left-censored runs under reset policy | 1 | Mismatch, AUD-05 |
| Two histories with the same event ID and different players | EDA 0 eligible and feature export 0 admitted under equivalent admission | EDA 0, features 2 | Mismatch, AUD-03 |
| Inject a rename failure during re-publication of a prior feature bundle | Prior baseline readable | Baseline hash differs from prior manifest and reader rejects it | Mismatch, AUD-07 |
| Inject a calculation interruption after EDA opens the final table paths | Prior financial table and provenance both preserved | Prior provenance retained, prior table truncated | Mismatch, AUD-07 |

Reusable evidence scripts are in [audit/](audit/). Run from the project root with Python 3.12. The scripts use the existing reports and feature matrices read-only, and the synthetic tests use a temporary directory. The first draft of the numeric comparator flagged integer-formatted means such as 1 vs 1.0. The final comparator treats those as equal and the reported behavioral results are from the corrected run.

### Pipeline execution and reproducibility

I ran the normal validation+EDA and behavioral EDA commands for each v4 package, and the default merged feature command, targeting fresh directories under `/tmp`. Runtime was Python 3.12.16, pandas 3.1.1, NumPy 2.5.4 and Matplotlib 3.11.2. All 93 existing tests passed in 2.59 seconds in this environment. I also ran the demo EDA against temporary copies of the ten pre-v4 raw histories and metadata, reproducing 49,973 events, 49,621 eligible rounds and 10 eligible histories.

| Full rerun | Wall time | Peak process RSS | Comparison with supplied v4 artifacts |
| --- | ---: | ---: | --- |
| p1 validation + EDA | 7m 48s | 2.42 GiB | Validation JSON contents identical. All 12 CSVs and 21 figures identical. Summary differs only in one recovery-provenance paragraph. |
| p2 validation + EDA | 5m 46s | 2.03 GiB | Validation JSON, current tables, figures and summary all match. |
| p1 validation + behavioral EDA | 8m 21s | 2.42 GiB | Validation JSON and all three behavioral CSVs plus Markdown summary match. |
| p2 validation + behavioral EDA | 6m 13s | 2.03 GiB | Validation JSON and all three behavioral CSVs plus Markdown summary match. |
| p1 and p2 merged descriptive feature export | 15m 51s | 189 MiB | All 30,000 rows reproduced. All seven published content files have identical SHA-256 digests. Source, input and configuration hashes or records agree. |

Measurements use `/usr/bin/time -v` with concurrent workloads and describe wall time and peak process memory on this host. Artifact comparisons omit time-varying provenance output. Matching source/manifests confirm snapshot identity, and a new run used CLI validation instead of the earlier p1 recovery path.

Reproduce the checks from the repository root with the documented Python environment:

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src MPLCONFIGDIR=/tmp/ante-audit-mpl
.venv312/bin/python -m pytest -q -p no:cacheprovider
.venv312/bin/python audit/raw_reconciliation.py
.venv312/bin/python audit/eda_oracle.py
.venv312/bin/python audit/behavior_oracle.py
.venv312/bin/python audit/synthetic_checks.py
.venv312/bin/python audit/real_cutoff_smoke.py
```

Use [compare_reruns.py](audit/compare_reruns.py) with a temporary run directory containing `eda-p1`, `eda-p2`, `behavior-p1`, `behavior-p2` and `features` as the CLI output roots.

Independent scanning reconciled per-file rows, eligible rounds, event and funding frequencies, blank counts, raw hashes, UTC endpoints and metadata identity. Findings such as provider completeness and the economic meaning of wallet diagnostics cannot be inferred from those checks. Visual review covered the plot code and representative output images. It verified the funding colors, signed cash flows, visible year and exclusion markers at presentation level. The EDA oracle verified the numeric inputs to these plot types. Individual PNGs were not all manually reviewed.

## Research Methodology Assessment

The project establishes a common language for completed rounds, UTC event order, funding categories and session gaps. The observation index and matrix reader give future implementations a usable join interface. They do not yet enforce a common prospective cohort or fitted evaluation pipeline. The three behavioral exports are feature groupings within a rule-based descriptive workflow. They do not supply the three additional methods proposed in the study.

**Outcome and eligibility.** Define the research event as a future recorded self-exclusion activation or another specifically justified outcome. Specify first versus recurrent activation, count actions tied at the cutoff consistently, and define at-risk eligibility and adequate outcome observation before classifying a record as negative. Identify and handle administrative censoring, left truncation, temporary exclusion and return to play. The raw scan found 1,474 / 1,736 activations in 648 / 346 p1/p2 histories. The provider filenames flag 652 / 348 histories, with four and two filename/event disagreements. Rounds after a prior activation number 608,122 / 1,855,575. None of these counts establishes prevalence, diagnosis, severity or causation. Selection and extract policies are unknown, and the observed separation of p1 and p2 account IDs does not make them valid train/test cohorts.

**Windows and available data.** Define a point-in-time ledger with account, cutoff, lookback start, source availability, eligibility, known exposures and follow-up end. The per-account cutoff option excludes all rows at or after cutoff, including ties, and clips the sequence before calculating follow-up and features. It parses timestamps and structure for the whole selected file to ensure safe placement. A malformed future timestamp can prevent a row from being produced, while post-cutoff monetary or identifier problems within structurally valid records are excluded from cutoff features. Descriptive EDA validates whole files before applying optional global bounds and may reject a history based on out-of-scope row quality. Its end-anchored windows and the feature extractor's explicit-cutoff windows serve different purposes. Provider coverage remains unverified even when a recorded span reaches the start. A zero event count can indicate an empty observed extract. Decide how to encode missing coverage, recorded inactivity, sparse histories, and positive stakes of different native currencies before modeling.

**Fair comparison.** Publish a single frozen account/window index, event/funding and timestamp rules, missing-data policy and training/validation/test assignments. Apply all four methods to the same underlying source records for each index row. Document the impact of minimum sequence lengths and report performance on a shared eligible set with an accounting of methods that cannot score some windows. Use a grouped outer evaluation and temporal holdout appropriate to the research question, with overlapping periods and repeated or linked accounts kept from leaking across folds. Predeclare the primary analysis or tune method/session choices on training folds. Use the same learner family, outcome horizon, tuning budget, metrics and test cohort for comparisons. Report uncertainty by account, including the effect of low event density and package/currency mix.

| Method | Required design before comparison |
| --- | --- |
| Aggregated statistics | Freeze the aggregate list and domains. Predeclare treatment of native-currency scale, missingness and coverage. Decide whether session gap variants are sensitivity runs or alternate feature columns. Fit all preprocessing on training data. |
| Time-series extraction | Specify signal(s) and clock. An event-indexed stake sequence measures changes per event and discards elapsed spacing unless represented explicitly. Regular sampling requires a bin width and distinctions among observed zero, no event and unknown coverage. Fit learned preprocessing and feature selection on training folds. Test minimum lengths, ties and constant signals. |
| Sequential pattern mining | Tokenize events with explicit funding, barriers, session/window scope and tie order. Define whether a pattern is adjacent or gapped, the support denominator, multiple occurrences and overlap rules. Discover and prune the vocabulary on training sequences, then score frozen patterns on unseen windows. Rule-defined deposit/win patterns can be interpreted alongside the mined output. |
| HMM | Define observations, transformations, sequence boundaries and model family. Fit global scaling and state parameters on training sequences using explicit lengths, seeded initializations and convergence checks. Justify the number of states and whether transition/duration means steps or elapsed time. Extract occupancy, transitions and duration with a frozen model on held-out windows. If generating online features, ensure inference uses only the observed prefix. Describe states statistically until external evidence supports an interpretation. |

The provisional 10× gross-win rule, next-10-round horizon and 15/30/60-minute gaps are deterministic and have documented interpretations. The audit found no fitted threshold in the current features. Their use should be treated as exploratory, with sensitivity analyses and preregistration or training-only selection for confirmatory work. Trigger windows overlap and can reach a common deposit. Longer histories contribute more triggers and may have better follow-up even when no underlying behavioral propensity changes. Self-exclusion is an administrative action that can be studied as an outcome. Loss runs, stake changes and deposits are descriptive indicators with no established clinical validity here.

## Test Coverage Assessment

The 93 tests exercise business logic as well as file plumbing. Direct assertions cover native-currency and funding separation, exact monetary arithmetic, missing values, duplicate IDs, unpaired actions, source-order ties, session thresholds, post-exclusion activity, and explicit cutoff/future append behavior. Behavioral fixtures cover funding switches, overlap-compatible response windows, complete and truncated denominators, zero stake and zero elapsed time. Feature tests cover merged exports, exact schema/row alignment, verified loading, future invalid amount or ID rows, and failed extraction before publication. The initial supplied-dataset integration test targets the demo via manifest selection. Most v4 tests use small fixtures.

The streamed-versus-in-memory EDA test reuses production logic. It is useful for serialization regressions, but agreement there cannot establish correct estimands or denominators. The suite missed the reproduced cross-history export admission, whitespace, invalid wallet value and barrier-on-first-round cases. It does not simulate late availability, account overlap across packages, cancellation lifecycle leakage, end-to-end label/fold isolation or a partial failure in the rename loop. Proposed feature methodologies have no implementation to test. Add small golden cases for each reproduced defect, independent raw reconciliation to routine audit runs, and controlled fault injection at publication. Prospectively test shared cohort keys, time and label censoring, and fit/transform isolation once those components exist.

## Recommended Action Plan

### Confirmed implementation defects

1. Align EDA and feature admission on corpus-level identity, metadata and an explicit duplicate policy. Add a fixture with a duplicate across files and one across packages. See AUD-03.
2. Separate optional wallet validity from behavioral eligibility. Reject whitespace-only required IDs with readable source examples. See AUD-04 and AUD-06.
3. Make first-round censoring consistent with the agreed continuity rule. Preserve both the boundary event and whether prior exposure is known. See AUD-05.
4. Publish report and feature bundles as coherent generations, including EDA artifact hashes. Test interruption and concurrent writers. See AUD-07.

### Research methodology decisions

1. Freeze predictive modeling until outcome horizons, point-in-time eligibility, follow-up coverage, identity resolution and cohort splits are documented and validated. See AUD-01, AUD-02 and AUD-11.
2. Design cohort coverage and label checks, including temporary exclusions and outcome-discordant filename and event records. Use a single frozen observation index for the four approaches.
3. Implement the three missing extractors on that shared index with explicit training-only fitting, held-out transform contracts and independent small-sequence tests. Predefine sensitivity to session/barrier rules, short histories, native currency and behavioral thresholds.
4. If winning streaks and general stake changes are intended EDA deliverables, define tie, funding, session and stake denominators before calculating them.

### Provider questions

- What collection periods, sampling rules, unilateral account removals and completeness guarantees apply to each package? Why do histories start and end where they do?
- Which accounts are observed and eligible for self-exclusion at each cutoff? Which activation, duration, expiry and repeat status events are available? What explains the six suffix/event disagreements?
- Can you provide request, cancellation, settlement and ingestion times plus a point-in-time revision ledger? What was knowable at the recorded timestamp for derived funding, reconciliation and merged rounds?
- Which authoritative identifiers link residual actions and settlements without double counting ROUND rows? Can mixed wagers and payouts be split by wallet? Which wallet exceptions may affect comparisons?
- Are account and event IDs stable across packages, product domains and revisions, and how should multiple accounts belonging to the same person be handled for evaluation?

### Optional engineering improvements

- Record versions in the feature manifest, clarify historical profile documentation and label session-based rate denominators. See AUD-10.
- Measure repeated normalization and ID storage before changing algorithms. Target the highest cost passes with bounded-memory or one-pass alternatives. See AUD-09.

## Final Assessment

| Project stage | Verdict | Reason |
| --- | --- | --- |
| Data Validation | **PASS WITH LIMITATIONS** | Raw validation inventory and current per-package identity, type, scope and currency checks largely reconcile. Whitespace and balance severity failures remain. Provider continuity and wallet semantics require additional evidence. |
| Exploratory Data Analysis | **PASS WITH LIMITATIONS** | Independent round, time, funding, transaction, session and sampled behavioral calculations match. Reports qualify descriptive interpretation. First-round censoring and absent general win/stake streak metrics limit this stage. |
| Feature Engineering | **PASS WITH LIMITATIONS** | The descriptive baseline and sampled behavioral matrices reconcile and align. Cross-history admission fails under a duplicate fixture. The current feature matrices and partial architecture do not satisfy the research-readiness gate for a prospective four-method comparison. |

**Prospective comparison gate: FAIL.** A descriptive export can support the next stage of research design. It cannot substantiate a prediction-performance or clinical-risk claim on this dataset.

## Appendix · Feature definition review

Each funding-specific definition applies separately to REAL, BONUS and MIXED. The checks below cover the exported feature families and their assumptions. The [feature dictionary](data/processed/features/feature_dictionary.json) gives the exact column names and units. Empty observed sums/counts use zero. Metrics without a usable denominator use blank. Individual account amounts stay in native currency. Numeric CSV readers can convert decimals to floating-point values. Do not use floating-point copies as an exact monetary ledger.

| Baseline family | Definition and edge behavior |
| --- | --- |
| Account observed deposits and withdrawals | Count signed `DepositWithdraw` records by positive, negative and zero. Sum positive deposit amounts and negative withdrawal magnitudes separately. No pairing with reserved/cancelled rows. |
| Bonus adjustments and free-round credits | Add positive bonus adjustments and absolute negative adjustments separately. Observed known-amount subtotals and missing count remain available when a blank amount makes the full total undefined. Sum `FreeRound.win_amount` separately. |
| Reserved and cancelled withdrawals | Separate counts and signed magnitudes. Missing amounts make the corresponding aggregate undefined if validation permits the view. No inference from balances or implied settlement. |
| Deposit-active days and mean gap | Count distinct UTC dates of positive deposits. Mean elapsed seconds between successive observed deposits, including ties and unverified calendar gaps. Fewer than two deposits leaves the mean blank. |
| Account sessions and elapsed durations | Count first-to-last complete-round intervals separated by continuity or strictly greater inactivity gaps. Sum, mean and median durations. Singletons contribute zero seconds. Zero sessions leave mean and median blank. |
| Round count, wager, payout and net | For each funding category count eligible rounds, sum stake, sum full payout and subtract stake from payout. No eligible rounds yield zero for these counts and totals. |
| Stake mean, extrema and sample variation | Arithmetic mean, minimum, maximum and sample standard deviation with denominator n−1. Empty category leaves all four blank. One round leaves sample deviation blank. |
| Distinct games, activity dates and round density | Count unique observed game IDs and round-active UTC dates. Divide round count by the count of round-active dates. Zero active dates leaves density blank. This is conditional on recorded play. |
| Losing, winning and break-even counts | Partition eligible rounds by payout below, above or equal to stake. A break-even is a separate outcome and resets a loss run. |

| Behavioral family | Definition and edge behavior |
| --- | --- |
| Observed loss runs and censoring | Consecutive losing rounds within a session/funding block. A positive deposit, non-loss or barrier ends a run. Count runs, rounds in runs, maximum observed length, left/right-censored runs and sum stake less payout over losing rounds. Mean length divides observed rounds in runs by the run count. First-row barrier behavior has the AUD-05 exception. |
| Loss-to-deposit links | First subsequent observed positive deposit while the run remains open. Count links and those with delay strictly above the selected session gap. Mean delay uses linked deposits only. The selected mode allows a beyond-gap link when no witnessed reset occurs before the deposit. |
| Continued play and first stake change | First post-deposit round must have the prior losing round's session and funding. Count qualifying links and average first new stake divided by last losing stake, minus one. The losing stake must be positive by construction. |
| Trigger counts and zero stakes | A positive stake with payout below stake triggers a loss response. A positive stake with gross payout at least the configured multiple triggers a win response. Count zero stakes separately. |
| Follow-up classification and means | Next N eligible rounds in the same contiguous session/funding block. Count complete, truncated, zero follow-up and observed truncated responses. The two response means average `mean(post stakes) / trigger stake − 1` over their respective eligible trigger sets. Zero-follow-up triggers do not enter a response mean. |
| Paired stake and intensity | Count pairs with N rounds on each side and positive prior stake sum for stake changes, or positive preceding and following elapsed durations for intensity. Average post/pre stake-sum ratio minus one and pre/post duration ratio minus one using their own denominators. |
| Deposit during complete response | Count triggers with at least one positive deposit after the trigger and at or before the last response round in source order. Mean timing uses the first such deposit and only triggers with a qualifying deposit. |

Some columns repeat information directly. For example, per-funding losing-round counts appear in both the baseline and loss/deposit groups, and loss-run round counts equal the total losing rounds under current rules. In v4 the observed and complete bonus subtotals coincide because there are no missing amounts. The combined file is an exact union, so retain group scope and account-level dependence when reporting feature contributions.
