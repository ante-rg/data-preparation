# Independent audit of common sequence preparation and catch22 (F2)

24 November 2026

## Executive summary

The shared sequence layer and catch22 exporter reproduced the documented descriptive calculations on synthetic histories and sampled v4 records. An independent raw-CSV oracle matched all **277,200 F2 cells and 115,920 coverage diagnostics** in a fresh 40-account export. A separate comparison reproduced all 17,568 sampled F0/F1 cells from source records and matched the stored pre-F2 outputs. The first-loss censoring correction behaved as documented in a fixture that exercises it.

Coverage is the main constraint on the initial F2 experiment. At a 30-minute gap and 24-sample minimum, **51.2%** of full-history cells and **4.8%** of fixed-cutoff cells were available in the 240-account sensitivity sample. Empty recorded windows explained most cutoff blanks. Absent funding, short blocks, and missing differences at block starts explained most full-history blanks. MIXED yielded no descriptor at any tested gap or minimum, even though it appeared in 127 full histories. Length weighting also changed many otherwise available estimates.

The most consequential verified engineering defect is a reader race during the first migration of a flat feature bundle. A reader can return new features with old observation metadata after successfully checking an old CSV hash. Other verified exceptions involve malformed chronology, submicrosecond precision, out-of-contract amounts, and the interpretation of finite backend fallback values.

| Area | Verdict | Basis |
| --- | --- | --- |
| Common Sequence Preparation | **PASS WITH LIMITATIONS** | Source order, mapping, and segmentation agree on validated v4 and synthetic cases. Cutoff selection can hide malformed interleaved chronology. Timestamp parsing loses precision below a microsecond. |
| Catch22 Feature Extraction | **PASS WITH LIMITATIONS** | Signal values, run eligibility, medians, and cell alignment reproduce. Coverage varies substantially with the observation, funding, and characteristic. Extreme accepted amounts and dictionary omissions need correction. |
| Integration and backward compatibility | **PASS WITH LIMITATIONS** | Opt-in exports preserve the sampled F0/F1 values and observation keys. The verified-reader guarantee fails during a concurrent first flat-bundle migration. Standalone EDA publication remains vulnerable to interruptions. |
| Readiness for F3 and F4 development | **PASS WITH LIMITATIONS** | The shared timeline and mapping are suitable for descriptive prototypes. Each method needs an explicit representation and boundary policy. Prospective evaluation remains gated by AUD-01, AUD-02, and AUD-11. |

## Scope and verification

The audit used the supplied working tree, including pre-existing uncommitted work. I reviewed the repository instructions, operational README, research handoff, historical audit, current research decisions, and both v4 provider contracts. The provider describes complete `ROUND` rows with gross payout, residual actions, derived funding, and two-decimal native-currency amounts. A merged `ROUND` is placed at the last constituent row. The audit uses that recorded placement and leaves source coverage unverified. [AGENTS.md](AGENTS.md) · [README.md](README.md) · [README_AGENTS.md](research_roadmap.md) · [Historical audit](AUDIT_REPORT.md) · [Research decisions](docs/research_decisions.md#shared-sequences-and-catch22-f2) · [v4 p1 contract](data/raw/p1/README.md) · [v4 p2 contract](data/raw/p2/README.md)

| Check | Independent evidence | Result |
| --- | --- | --- |
| Common topology | Hand-worked synthetic timelines and a standard-library CSV scan of 16 accounts, eight per package and two per file-size quartile | Matched event IDs, UTC times, source records, flags, round positions, and block slices across 96 contexts. The full histories contained 58,909 events, 58,573 rounds, and 4,282 adjacent ties. |
| F2 synthetic export | Hand-derived signal vectors, a raw CSV and `Fraction` oracle, direct `pycatch22` calls, and a separate pNN40 calculation | Matched 2,970 F2 cells and 1,242 diagnostics across nine observations, including three empty rows. Verified the exact combined predictor union and cutoff append behavior. |
| F2 v4 exporter | 40 histories from the sensitivity panel, selecting four hash ranks per package and size stratum | Matched 39,600 F2 cells and 16,560 diagnostics in 120 full-history rows. Matched 237,600 F2 cells and 99,360 diagnostics in 720 cutoff rows. The observation index and the three legacy group CSVs were byte-identical with F2 on and off in each mode. |
| Legacy calculations | Raw CSV and `Decimal` F0 oracle and existing independent forward-scan F1 oracle run fresh on 32 accounts stratified by package, size quartile, and EUR versus other currencies | Compared 6,048 F0 and 11,520 F1 cells across 96 observations. All matched their independent values, the stored snapshot, and the F2 on/off comparison. Matched the filtered stored index, all seven stored artifact hashes, and all 32 sampled input hashes. |
| Automated suite | Current repository tests, with caches disabled | **119 passed**. |

The numerical comparisons used a `1e-12` relative and absolute tolerance for catch22 floats. Blank cells, coverage counts, schemas, alignment, and compatibility hashes were checked directly. Calling the same pinned backend independently verifies integration and aggregation. The audit rederived pNN40 and probed backend edge behavior, with the other C implementations outside the scope of an independent mathematical reimplementation. [Topology oracle](audit/sequence_topology_checks.py) · [Synthetic F2 oracle](audit/catch22_oracle.py) · [v4 export oracle](audit/f2_v4_export_check.py) · [Historical finding and compatibility checks](audit/prior_findings.py)

## Common sequence preparation

- **Order and source mapping.** The view preserves CSV order. UTC ties, including offset timestamps representing the same instant, retain their source order. A round's positional mapping references its original event, with event ID, numeric source order, and original CSV record available. Equivalent EDA and feature windows matched even though their DataFrame indexes differed. An overlapping-window fixture preserved the same original CSV record number.
- **Continuity, sessions, and funding.** Order gaps, residual `GameAction:*`, unknown events, configured barriers, and ineligible rounds in a prepared view mark a break before the flagged row. Overlapping flags count once as a boundary. Standard feature admission rejects invalid required round values. A witnessed barrier or a round-to-round gap strictly above the threshold starts a session. A gap equal to the threshold stays in the same session, and intervening financial events do not extend it. Every funding switch begins a new block, including a return to an earlier category. MIXED remains a single provider category.
- **Financial and ambiguous events.** Each block's event slice covers both endpoint rounds and the rows between them. The full timeline retains leading, trailing, between-block, and event-only activity. The hand-worked fixture verified signed cash movements, bonus adjustments, unknown and residual rows, and the distinction between missing money and an observed zero. Residual bets and wins kept their payload and their boundary effect without inferred pairing. Recognized self-exclusion rows remain in the timeline and supply no F2 samples. The exporter prevents configuring the event type as an F2 barrier.
- **Window scope.** Full history includes both recorded endpoint rows. Explicit cutoffs include the left edge and exclude the right edge, including all ties there. Empty windows emit no blocks and remain in the index. A first source order above one after clipping supplies no witnessed reset. Structurally valid later records with parseable timestamps left the selected prefix and feature rows unchanged. Whole-file structural and timestamp parsing is still required for cutoff placement.

The shared layer provides both an event timeline and round-aligned numerical inputs. `event_segments()` groups by continuity and can contain multiple round sessions and funding blocks. Round block slices alone leave between-block and event-only activity outside their bounds. Later extractors can recover that context from the full timeline and position map. [Shared preparation](src/gambling_research/eda/coverage.py) · [Sequence view](src/gambling_research/features/sequences.py) · [Session rule](src/gambling_research/eda/sessions.py) · [Window preparation](src/gambling_research/features/extraction.py)

## Catch22 calculation and integration

| Signal | Independently checked definition and edge cases |
| --- | --- |
| Stake | Current `bet_amount` in native account units. Zero is an observed stake. |
| Net result | Current gross `win_amount` less `bet_amount`, calculated before float conversion. Break-even gives zero. |
| Stake change | `(current stake − preceding stake) / preceding stake` within a block. Undefined at block start and after zero stake. Zero after a positive stake gives −1. |
| Inter-round seconds | UTC difference to the preceding round in the block. Undefined at block start. Tied timestamps give observed zero. |
| Payout ratio | Current gross payout divided by current positive stake. Undefined for zero stake. A zero payout gives zero and break-even gives one. |

The oracle tested cent-valued money, ties, undefined denominators, missing samples that split runs, and short versus constant classification. The first sample of each difference signal is missing per block. A short constant run enters the short category. The suite explicitly checked ordinary Float64 overflow and nonzero-to-zero conversion, and matched all 44 oracle positions from 22 characteristics at each of two binary scales, `2**996` and `2**−996`. Float64 can still erase variation near machine precision, so a constant-run count describes the numerical values received by this stage. The v4 sample contained ordinary cent-valued amounts. [Signal conversion and run estimation](src/gambling_research/features/time_series.py#L63) · [Synthetic F2 oracle](audit/catch22_oracle.py)

The backend was `pycatch22` 1.0.2 with its internal z-scoring, `catch24=False`, and `mask_nans=False`. Direct irregular probes returned 20 finite values at 8, 24, and 39 samples, 21 at 40, 48, and 78, and 22 at 79 and 100. The rescaled-range descriptor first appeared at 40 and detrended fluctuation analysis at 79. Signal shape can matter independently of length. A 100-sample alternating run still gave a nonfinite embedding-distance characteristic. The exporter kept each finite characteristic and used its unweighted median across supplying runs. [Versioned backend](https://pypi.org/project/pycatch22/1.0.2/) · [Upstream characteristics](https://github.com/DynamicsAndNeuralSystems/catch22Documentation/blob/main/information-about-catch22/feature-descriptions/feature-overview-table.md)

The 330 `time_series__<FUNDING>_<signal>__<characteristic>__median` columns follow the dictionary order and join to 183 F0/F1 columns for 513 total predictors. The dictionary exposes the raw signal unit, characteristic unit, funding, round-index clock, aggregation, and blank-value rule. The 138 coverage diagnostics and their join key are separate from the predictor matrix. For each funding and signal, observed plus missing samples equal the funding round count. Short, constant, and evaluated counts partition finite runs. Boundary reasons can overlap, and finite estimates across runs differ from features available on an observation. The observation index distinguishes recorded events from unverified source coverage. [Exporter](src/gambling_research/features/export.py) · [Verified reader](src/gambling_research/features/io.py) · [Characteristic catalog](src/gambling_research/features/time_series.py#L168)

An explicit-cutoff fixture included rows tied at the cutoff and appended additional same-cutoff and later records. The append included a bad amount, reused event ID, bad order, and status and residual events outside the window. All predictor, coverage, and index CSVs and the dictionary stayed byte-identical. The provenance input hash changed as expected. A malformed CSV structure or an unparseable future timestamp can still prevent cutoff placement. Full-history values may legitimately change when new history is supplied. These checks establish recorded-prefix invariance within valid file structure. Point-in-time availability of provider revisions remains an independent question. [Future-append fixture](audit/catch22_oracle.py#L392) · [Cutoff placement](src/gambling_research/features/extraction.py#L28)

## Confirmed defects and exceptions

| Finding | Reproduction and consequence |
| --- | --- |
| **First-migration verified-reader race** | Fault injection committed an ordinary first publication after the reader hashed the legacy `baseline.csv` and before it opened that path. The call returned the new wager total of 18 with the old metadata reporting one round. The new generation correctly reported two rounds and retained the same observation ID because the endpoints were tied. The verified read reported success. Already-pinned generation reads passed the analogous interruption and concurrent writer checks. [Reproduction](audit/prior_findings.py#L219) · [Reader](src/gambling_research/features/io.py#L15) · [Migration](src/gambling_research/features/publication.py#L55) |
| **Malformed interleaved chronology can bridge a cutoff segment** | For times `[start, cutoff, start + 10s]` and orders `[1, 3, 2]`, cutoff selection removes the middle row. The remaining orders appear consecutive and form a run across CSV records 2 and 4. Full-history validation rejects the same input. This is a malformed-input robustness defect. All scanned v4 histories used for this audit had ordered timestamps and source orders. [Reproduction](audit/sequence_topology_checks.py#L155) · [Selection before validation](src/gambling_research/features/extraction.py#L39) |
| **Submicrosecond timestamps are silently truncated** | A 15-minute gap plus 100 ns was handled as exactly 15 minutes and stayed in the session. The v4 topology sample had second-resolution timestamps. The consequence applies to histories accepted with finer precision. [Reproduction](audit/sequence_topology_checks.py#L176) · [Timestamp parser](src/gambling_research/normalization.py#L19) |
| **Out-of-contract amount exponents can bypass the float guard** | Validation accepts finite Decimal exponent forms outside the v4 money format. A payout-to-stake ratio from `1e600000` and `1e-600000` raised `decimal.Overflow` before the Float64 guard. The inverse rounded to Decimal zero and was counted as observed. The ordinary-cent and tested Float64 conversion cases passed. [Reproduction](audit/catch22_oracle.py#L298) · [Ratio arithmetic](src/gambling_research/features/time_series.py#L70) |
| **Dictionary omits finite fallback semantics** | On a 24-sample ramp the Gaussian AMI feature supplied its search-limit value of 12 and periodicity supplied zero for no qualifying peak. Both counted as available. The dictionary describes detected lags without specifying these fallbacks. Treat coverage as availability of a finite backend result and document what fallback values mean before interpreting individual columns. [Reproduction](audit/catch22_oracle.py#L241) · [Upstream characteristic descriptions](https://github.com/DynamicsAndNeuralSystems/catch22Documentation/blob/main/information-about-catch22/feature-descriptions/feature-overview-table.md) |

Remaining admission, diagnostic validation, and standalone publication exceptions are recorded in the historical-finding review below. The audit varied segmentation and weighting as research alternatives. Those differences are expected changes in what the feature measures.

## Feature coverage and segmentation sensitivity

### Sampling and denominators

Within each v4 package, I sorted histories by CSV byte size and divided them into five equal-count strata. I selected the 24 lowest SHA-256 ranks per stratum using a fixed namespace, package, and relative path. The 240 histories cover nine currencies, 693,737 recorded events, and 688,746 eligible rounds (423,239 REAL, 265,002 BONUS, and 505 MIXED). The raw scan found 37,829 adjacent timestamp ties, 906 residual actions, 81 configured adjustments, and three unknown events. It found no order gaps or zero stakes. Synthetic checks cover those cases. The aggregate artifact includes an ordered sample content digest. [Sampling and coverage script](audit/f2_coverage_sensitivity.py) · [Aggregate evidence](audit/f2_coverage_sensitivity.json)

I used all 240 full histories and 1,440 fixed-cutoff observations before gap expansion. The cutoffs were 1 March and 1 September 2026 at midnight UTC, each with 7-, 14-, and 30-day lookbacks, applied uniformly. The sample gives equal weight to the packages and to the size strata within each package. The cutoffs and sample contain repeated or overlapping records. File size is a proxy for the amount recorded. These comparisons describe the selected panel and dates. They provide no population estimate or independent sample of person-windows.

### Missingness by reason

The table uses the middle configured gap of 30 minutes for reference and the configured default minimum of 24 samples. The unit is one observation × funding × signal. Categories are applied in order after checking whether any characteristic is finite. A channel without any finite characteristic contributes 22 blank cells. Among otherwise available channels, backend-specific omissions contribute the additional blanks below.

| Reason or result | Full history, 3,600 channels | Cutoff, 21,600 channels |
| --- | ---: | ---: |
| No recorded events in the window | 0 | 18,195 |
| Recorded events, no eligible rounds | 0 | 390 |
| Funding absent among eligible rounds | 985 | 1,510 |
| Funding present, no finite sample for the signal | 234 | 98 |
| Finite samples exist, all round blocks too short | 506 | 327 |
| Block can reach minimum, finite runs become too short after missing values | 0 | 2 |
| All length-eligible finite runs constant | 29 | 40 |
| Evaluated runs, every backend characteristic nonfinite | 0 | 0 |
| At least one finite characteristic | 1,846 | 1,038 |
| **Additional backend-specific blank cells within available channels** | **93** | **166** |

At the same setting, the full-history panel had 38,681 blank cells out of 79,200. The cutoff panel had 452,530 out of 475,200. The 1,213 cutoff windows with no recorded event account for 400,290 of those blanks. Another 26 windows had events but no eligible round. Of the 201 windows with a round, 172 had at least one F2 value. The missing samples in this panel were the first differences or first time gaps within blocks. The zero-stake and numeric conversion paths did not occur in the panel. Among evaluated runs, all nonfinite estimates at the reference setting were the two fluctuation descriptors. DFA was nonfinite in 2,954 full-history and 569 cutoff runs. Rescaled-range analysis was nonfinite in 1,062 and 190, respectively.

Funding coverage differs even in complete supplied histories. At the reference setting REAL supplied 17,589 of 26,400 possible cells and was present in 180 histories. BONUS supplied 22,930 of 26,400 and was present in 216. MIXED was present in 127 histories and had 505 rounds in 470 blocks. Its longest block had five rounds at 15 and 30 minutes and six at 60 minutes. Three histories had at least 24 MIXED rounds but lacked a block of 24. Cutoff funding presence was 95 REAL, 161 BONUS, and 45 MIXED among windows with eligible rounds. Their finite cell counts were 7,908, 14,762, and zero. Absent funding and fragmentation have different interpretations and should be reported separately.

Coverage also varies by the amount and timing of recorded data. In full histories, finite cells averaged 62.2% in the largest byte-size quintiles pooled across both packages, versus 41.0% in the smallest. The fixed cutoffs yielded at least one descriptor in 55 of 720 p1 and 117 of 720 p2 windows. Across both packages and the two dates, 33 of 480 seven-day windows and 93 of 480 thirty-day windows had any descriptor. These differences can reflect the observed calendars and sample composition. [Per-stratum data](audit/f2_coverage_sensitivity.json)

### Gap, minimum length, and boundary alternatives

Each cell below reports the number of finite predictors, with 79,200 possible in each full-history setting and 475,200 in each cutoff setting. Full-history observations all had at least one finite predictor at every setting.

| Session gap | Full history, min 8 | Min 24 | Min 48 | Cutoff, min 8 | Min 24 | Min 48 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 15 min | 41,057 | 40,517 | 39,951 | 23,565 | 22,665 | 21,429 |
| 30 min | 41,059 | 40,519 | 39,953 | 23,570 | 22,670 | 21,534 |
| 60 min | 41,059 | 40,519 | 39,953 | 23,570 | 22,670 | 21,534 |

- **Session gap.** Widening from 15 to 60 minutes reduced full-history blocks from 4,112 to 3,652 and cutoff blocks from 937 to 845. At minimum 24, the settings had almost equal cell availability. The wider gap changed 11,454 of 40,517 shared full-history estimates and 3,404 of 22,665 shared cutoff estimates at the audit tolerance. At 30 minutes, 2,221 time-only breaks and 428 continuity-triggered breaks separated successive full-history rounds. Funding added 982 same-session splits. The reason counts are hierarchical, with a continuity-triggered break counted there even when elapsed time also exceeds the gap.
- **Minimum length.** At 30 minutes, reducing the minimum from 24 to 8 raised the number of cutoff observations with any F2 value from 172 to 183. Raising it to 48 reduced the count to 165. Evaluated full-history signal runs fell from 12,224 to 10,878 to 9,322 across minima 8, 24, and 48. Full-history REAL supplied 17,969, 17,589, and 17,247 cells, while BONUS supplied 23,090, 22,930, and 22,706. In cutoff windows the corresponding sequences were 8,088, 7,908, and 7,668 for REAL and 15,482, 14,762, and 13,866 for BONUS. MIXED stayed at zero. Shorter eligibility increases the contribution of runs that still lack backend descriptors with stricter length requirements. The audit measured availability and estimate changes.
- **Reconciliation-only bridge.** I treated `balance_reconciliation` as a visible annotation when it was the sole continuity reason, keeping all other barriers, the 30-minute rule, and funding blocks. Full-history blocks fell from 3,871 to 3,856 and cutoff blocks from 890 to 887. At minimum 24, this changed 289 full-history estimates and zero cutoff estimates, with no cells gained or lost. The test isolates a provider-computed adjustment and leaves uncertain real-world continuity unresolved.
- **Pooled funding comparison.** I preserved original order and every round while allowing adjacency across observed funding switches within the same session and continuity segment. Relative to the union of characteristics supplied by any strict funding category, this added 44 full-history and 93 cutoff observation × signal × characteristic cells, with none lost. Pooling reduced full-history blocks from 3,871 to 2,889 and cutoff blocks from 890 to 701. The pooled value measures a different process and may capture shifts between funding regimes. This experiment supplies no new MIXED-specific values and implies no wallet allocation.

### Unequal run lengths and aggregation

At 30 minutes and minimum 24, I compared the exported unweighted median to a median weighted by the number of finite samples per contributing run. Exact half-weight ties average the adjacent ordered values, reproducing the ordinary median under equal weights. The comparison was restricted to cells with at least two finite run estimates.

| Scope | All multirun cells changed at absolute tolerance `1e-12` | Cells with longest run at least 10× shortest changed |
| --- | ---: | ---: |
| Full history | 23,741 / 29,972 (79.2%) | 11,564 / 13,737 (84.2%) |
| Cutoff | 8,361 / 10,618 (78.7%) | 1,177 / 1,470 (80.1%) |

Tiny numerical differences count in this table. The bounded pNN40 statistic also showed material changes. For full-history REAL time gaps with at least 10× run-length disparity, 59 of 69 pNN40 medians changed. The median absolute difference was 0.036 and the maximum 0.501 on a 0–1 scale. A hand-worked 25- versus 90-sample stake example gave pNN40 values of 1 and `11/89`. Its equal-run median was 0.561798 and its length-weighted median was 0.123596. Equal weighting can let many short runs dominate an observation. Length weighting makes long runs more influential, and can make an especially long session dominate. Neither weighting reconstructs a pooled subsequence or the temporal order of the runs. Selecting a weighting requires defining whether the observation should describe a typical eligible run or favor runs containing more recorded round steps. [Synthetic unequal-run check](audit/catch22_oracle.py) · [Per-characteristic sensitivity data](audit/f2_coverage_sensitivity.json)

## Historical findings

| ID | Current status | Independent evidence and remaining scope |
| --- | --- | --- |
| AUD-03 | **Partially resolved** | The original duplicate-event bypass is fixed in requested export scope. Synthetic full and cutoff cases rejected duplicate source records with the same event ID and repeated requested player IDs. Repeated use of the same source record in overlapping windows passed. A legacy optional manifest claiming two rows for a one-row file still caused EDA to reject the history while feature export admitted it. Provider ID namespace and cross-account linkage remain unverified. |
| AUD-04 | **Resolved for the original balance defect** | `balance_after=corrupted` stayed diagnostic. The valid rounds and money events remained eligible and both affected adjacent wallet comparisons were omitted. A malformed, unused FreeRound bet warns, while a parseable negative unused bet remains blocking. This is a residual analytic-field validation inconsistency. |
| AUD-05 | **Fully resolved** | A gap attached to the first losing round gave zero left-censored runs under the operational reset rule. Clipping away the preceding witness yielded one. Both cases kept two losing rounds and loss of seven. Completeness stayed unverified. |
| AUD-06 | **Fully resolved** | Whitespace-only player, event, and required round game IDs were independently rejected. Original identifier strings remained available in source records. |
| AUD-07 | **Partially resolved, with a reproduced migration defect** | Failure at an already-pinned feature commit preserved the prior readable generation. Two competing writers produced coherent pinned outputs. The first-migration reader race described above returned mixed data silently. Injected standalone EDA and behavioral interruptions left stale provenance beside truncated CSVs. |
| AUD-08 | **Partially resolved** | Residual and adjustment events stayed visible, produced distinct coverage flags, and supplied no fabricated complete rounds or cash flows. MIXED stayed separate and the sensitivity experiment quantified selected boundary effects. Whole-play completeness, wallet splits, and withdrawal lifecycles remain unresolved provider questions. |
| AUD-09 | **Partially resolved** | Shared continuity preparation, gap-independent F0 reuse, and SQLite identity storage are present. Instrumentation on two overlapping three-event windows counted three source placement parses and 12 additional selected-event parses for validation and normalization. The EDA validator retains corpus-sized event-ID state. Full-corpus F2 cost remains unmeasured. |
| AUD-10 | **Partially resolved** | Fresh feature provenance reports Python, pandas, and NumPy plus the F2 backend version when enabled. Nine historical account-money dictionary units now say native currency. README correctly scopes the legacy `BalanceCorrection` profile, but its 12-event `FreeRound` example lacks a legacy label. Stored v4 validations list 12,240 and 9,665 FreeRound events. Generated EDA and behavioral prose still defers implemented methods or refers to disabled interval outputs. Session rate is `n / elapsed time` and should be described as observed density. |

The legacy F0/F1 comparison covered all feature definitions on the sampled 96 rows. The intentional change in AUD-05 was verified synthetically, and the sample had no additional numerical drift. A fresh full-corpus F0/F1 export was outside this audit's bounded rerun. [Independent finding checks](audit/prior_findings.py) · [Stored feature bundle documentation](data/processed/features/README.md)

**Prospective constraints remain unresolved.** AUD-01 still applies because the stored 30,000 rows are full-history descriptive observations with blank cutoff fields and roughly 0.004 to 1,768 observed days. AUD-02 still applies because round assembly, funding classification, reconciliation, and withdrawal status can reflect later information. The contracts supply no as-of revision clock. AUD-11 still applies because the sampling frame, outcome ascertainment, coverage, and at-risk cohort are unverified. The stored validation evidence still records four p1 and two p2 suffix/activation disagreements. The audit's fixed dates have no target or eligibility definition. [Historical prospective findings](AUDIT_REPORT.md#findings) · [Provider questions](docs/provider_questions.md)

## Research methodology and readiness for F3 and F4

**F2 representation.** Event index is a reasonable starting clock for a descriptive experiment on the order of recorded complete rounds. It supports questions about within-run changes in stake, return, and inter-round spacing. A lag in the index is measured in round steps. The inter-round channel measures the sequence of elapsed gaps inside a block. Its within-run normalization removes absolute tempo levels and scales, and gaps across sessions or funding blocks are absent. catch22 describes several kinds of structure in normalized time series and includes marginal-distribution features. Its general benchmark performance does not establish risk validity for this dataset. [Original catch22 study](https://doi.org/10.1007/s10618-019-00647-x) · [Upstream characteristic reference](https://github.com/DynamicsAndNeuralSystems/catch22Documentation/blob/main/information-about-catch22/feature-descriptions/feature-overview-table.md)

**Loss of context.** Fragmentation protects local adjacency at provider boundaries and prevents joining rounds across intervening funding categories. It removes transitions across those boundaries, and short fragments may contribute no information. Financial events between rounds are retained in the shared timeline while supplying no F2 samples. Within-run z-scoring removes the absolute levels and variation scales of stake, net result, gap, and ratio signals. Constant runs also disappear from descriptors even when constant play is observed. The final median removes differences in ordering between runs, their recency, their number, and the spread of their estimates. F0 records some absolute account amounts. F2 coverage can indicate support for a median while remaining quality metadata.

**Missingness and elapsed-time experiment.** Availability varies with recorded density, funding, timing, and segmentation. Comparing only scoreable observations could select a different cohort for F2. Report every observation on a common index, stratify availability by package, timing, density, and funding, and predefine how method-specific missingness enters a later evaluation. An additional regular-time experiment is warranted for questions about recorded activity and intensity over elapsed time. Use prespecified UTC bins aligned to the observation window and represent observed zeros, bins without a recorded signal, and unknown exposure distinctly. Declare how continuity and boundaries affect the bins. Provider coverage limits the interpretation of long gaps.

| Method | What the shared layer supplies | Design needed before a prototype is interpreted |
| --- | --- | --- |
| F3 · Sequential pattern mining | Source-ordered atomic events, ties, amounts, type, funding, continuity, and a round-to-source map. | Define included tokens, event versus round sessions, treatment of financial-only segments and boundary rows, and atomic encoding of same-event properties. Define gapped or adjacent patterns and the support denominator. Exclude target/admin labels, IDs, and balance predictors. Derive source gaps before any administrative-row filtering. A later evaluation must discover an immutable vocabulary on training sequences and score held-out sequences with it. |
| F4 · HMM | Round observations and lengths, timestamps, funding, and source events before, between, and after rounds. | Define the emission clock and whether financial context is assigned before or after a round. Specify boundary resets, treatment of financial-only intervals, missingness masks, funding representation, and currency-aware scaling. Separate round steps from elapsed duration. A later evaluation must fit transformations and state parameters only in training, verify convergence, and apply the frozen model to held-out sequences. |

The common view is ready for descriptive F3 and F4 development under those explicit contracts. The provider timeline cannot recover the separate constituent actions of a merged round or verify what was known at its recorded timestamp. Neither method should treat derived barriers or retrospectively assigned funding as prospective facts until availability has been established.

## Prioritized recommendations

1. **Fix the verified-reader migration race before migrating a bundle with active readers.** Pin and verify the exact bytes consumed, or coordinate legacy flat reads and first migration. Keep the deterministic race reproduction. Apply coherent-generation publication to standalone EDA and behavioral outputs.
2. **Harden cutoff admission and document backend edge values.** Guard against selected source records spanning holes caused by malformed chronology, preserving valid chronological future appends. Enforce or preserve declared timestamp precision and monetary bounds. Record characteristic-specific backend fallbacks and minimum support in the dictionary.
3. **Choose F2 settings against the intended descriptive index.** Publish a coverage funnel by funding and run type, report sample counts behind medians, and predeclare the minimum and gap sensitivity. Report MIXED availability separately. Compare equal-run and length-weighted summaries against the stated estimand and retain regular-time modeling as a separate experiment with explicit exposure assumptions.
4. **Define F3 and F4 representations before fitting.** Use the full timeline plus the round mapping for financial context. Specify boundary and identity scope, coverage accounting, method-specific eligibility, and frozen fit/transform interfaces. Establish the prospective index, source availability, and outcome follow-up before comparative modeling.
5. **Profile the intended export before a full corpus F2 run.** Measure per-window normalization, scratch identity storage, and catch22 cost under the selected panel and settings. Reconcile the EDA and feature manifest policy and clean up the outstanding EDA scope descriptions.

## Reproduction and artifacts

Run from the repository root with Python 3.12.16, pandas 3.1.1, NumPy 2.5.4, Matplotlib 3.11.2, and pycatch22 1.0.2. The aggregate sensitivity run took about 17 seconds with 66 MiB peak RSS on the audit host. The 40-account export and comparison took about 20 seconds with 111 MiB peak RSS reported by `/usr/bin/time`. These are bounded runs. Full-corpus export cost and coverage remain unverified.

```bash
export PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=/tmp/ante-f2-audit-mpl
.venv312/bin/python -m pytest -q -p no:cacheprovider
.venv312/bin/python audit/sequence_topology_checks.py
.venv312/bin/python audit/catch22_oracle.py
.venv312/bin/python audit/f2_v4_export_check.py
.venv312/bin/python audit/prior_findings.py
.venv312/bin/python audit/f2_coverage_sensitivity.py > audit/f2_coverage_sensitivity.json
```

The durable audit outputs are this report, five audit scripts, and the aggregate-only sensitivity JSON. A second run reproduced the JSON byte-for-byte. Staged histories, cutoff tables, and temporary export bundles were removed by their temporary-directory contexts. Production code, source histories, research configuration, and existing feature datasets were left unchanged.
