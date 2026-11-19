# Gambling behavioral research: validation and EDA

The project implements reusable ingestion, validation, and descriptive EDA. EDA lives in a separate module suite and shares the validated event definitions. No predictive models, risk scores, behavioral features or target labels are implemented. The generated [EDA report](reports/full/eda/summary.md) contains tables, figures and initial observations. Validation findings are in [reports/full/validation.md](reports/full/validation.md); the full machine-readable audit is in [reports/full/validation.json](reports/full/validation.json).

## Run

Use Python 3.12:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-research.txt
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m gambling_research.cli validate
.venv/bin/python -m gambling_research.cli eda
# Alternatively, run validation and EDA together:
.venv/bin/python -m gambling_research.cli all
.venv/bin/python -m pytest -q
```

The CLI generates reports even when data problems are found. Exit success means the audit completed, not that data is suitable for training. Inspect `findings`, `metadata_issues`, `structural_issues` and manifest checks. Errors concern invalid required data; warnings concern ambiguity; diagnostics concern the unreliable wallet field. The JSON contains capped examples with source CSV record numbers (header is record 1), event IDs and event orders, plus full counts. Counts may overlap. Blank cells in event-inapplicable columns are reported in missingness statistics and are not errors.

Validation, EDA, and the automated tests run on Python 3.12.16. Exact dependency versions are in `requirements-research.txt`. In this workspace, the verified environment is `.venv312` (its interpreter was provisioned under `/tmp/ante-python`); recreate it with the commands above if temporary files are cleared.

## Dataset inspected

The original ten demo histories contain 49,973 events and 49,621 ROUND events. Five added folders (`1385`, `154`, `2440`, `2716`, `3218`) contain 5,468 additional histories. The full recursive audit covers 5,478 files, 11,770,667 events and 11,090,881 ROUND events, sharing the same eleven columns. `status` is absent and not required. `account_currency.csv` and `issues.csv` are metadata, not player histories. The demo has eight EUR accounts and two BRL accounts. The 5,468 new accounts have no currency mapping and are explicitly UNKNOWN; no currency is inferred from numeric directory names. All amounts remain in their original account currency; there is no exchange-rate conversion or cross-currency total. The demo source notes say its player IDs and filenames contain original account IDs, despite the initial description calling them anonymized. The added folders have no matching provider metadata.

The report compares file sizes/counts/hashes with the manifest, discovers additional histories independently, and checks missing manifest files. It includes file-level event distributions, date coverage, funding distributions, missing cells and validation findings. See the report for per-player differences.

## Modules and data contract

- `loader.py`: discovers history CSVs, loads original strings, preserves source order and SHA-256 hashes, reads supporting metadata separately. UTF-8/UTF-8 BOM accepted. Structural errors are explicit; malformed-width records are excluded from the rectangular view and reported, and the unmodified source remains authoritative. `rows` counts rectangular records, not malformed records. Bad CSV syntax yields a partial view with an error; never treat it as a complete history.
- `normalization.py`: creates a separate in-memory typed view. Monetary values use exact `Decimal`; nonfinite/invalid/missing values are `None`, never zero. Orders must be unsigned integer strings. Timestamps require an explicit timezone and are converted to UTC in the typed view. Original timestamp strings remain intact. No sorting, deduplication, imputation or round pairing occurs.
- `validation.py`: checks schema, missingness, invalid types, duplicate IDs/rows/orders, timestamp reversals, order gaps/reversals, event semantics, unknown values and incomplete rounds. Event-specific rules are below. Checks apply to source row order. Equal timestamps are allowed. Order gaps/start differences are warnings because partial histories are possible.
- `config.py` and `config/validation.toml`: explicit schema, accepted event/funding types, order start, balance tolerance and example cap.
- `cli.py`: writes JSON and Markdown reports outside raw data. It refuses output directories within raw data and symlink report targets.

No normalized files or derived features are written in this phase. `data/processed` and `notebooks` are reserved for later work. Raw CSVs and provider metadata are never overwritten by the pipeline.

## Event-specific rules and uncertainties

A complete ROUND has valid nonnegative bet/win amounts, a game ID and recognized funding (`REAL`, `BONUS`, `MIXED`). Zero bets/wins are allowed. MIXED is an observed source value: preserve it separately and warn that the REAL/BONUS allocation is unknown. It is not an incomplete round. Non-round GameAction events are never included in complete-round counts, even if they contain monetary fields.

DepositWithdraw and UpdateBonusBalance require signed `amount`; a zero DepositWithdraw is a warning. Deposits are positive and withdrawals negative, and EDA summarizes their counts and amounts separately from round results. All twelve observed FreeRound events carry credits in `win_amount`, not `amount`: the validator requires nonnegative `win_amount` for these events. This follows the inspected files and the supplied free-round credit semantics. No amount is copied into a blank field. `selfexclusevOn` requires no financial values and subsequent activity is allowed.

`GameAction:bet` and `GameAction:win` are recognized but ambiguous. `GameAction:terminal`, `BalanceCorrection`, and `UpdateFreebetsAwarded` remain unknown event types pending clarification. Their rows are retained. The provider issue for the freebet event is copied into the JSON report; its missing values are not zero and no cash credit is inferred. Unexpected monetary fields and unrecognized funding values are warnings.

Wallet diagnostics compare each eligible event's reported balance with the previous source row only when both balances exist and event orders are contiguous. Expected deltas are win minus bet for complete ROUND, signed amount for deposits/bonus updates, and win_amount for FreeRound. Unknown and self-exclusion deltas are skipped, and no initial balance is inferred. Residuals greater than the configurable absolute tolerance (default 0.01 account-currency units) are diagnostics. This is not wallet reconciliation: reservation behavior, partial history and known source issues can affect balances. Balances must not drive financial behavior features.

The provider declares `training_ready=false`, `source_admission=false`, `wallet_reconciliation_verified=false`, and pending wallet issues for every account. Reproducing source counts does not override these limitations. Self-exclusion is not a clinical diagnosis; descriptive patterns will not establish harmful gambling.

## EDA suite

`validate` writes the validation reports only. Both `eda` and `all` run fresh validation on the same loaded dataset before creating EDA outputs; they currently perform the same pipeline. This deliberately avoids cached-report freshness problems. The legacy command without a subcommand still runs validation. `--raw`, `--out`, and `--config` (alias `--validation-config`) remain supported. `--out` is the report root; EDA goes into its `eda/` subdirectory.

```bash
.venv/bin/python -m gambling_research.cli eda --raw data/raw --out reports --eda-config config/eda.toml
```

History discovery is recursive. Each report/CSV `file` field is a root-relative POSIX path (for example `154/301937237.csv`), so equal basenames in different directories remain distinct. Supporting CSV references are relative to their own metadata directory. A manifest applies to its listed files and direct-folder membership; an existing root demo manifest does not implicitly claim new descendant cohorts. Cross-file duplicate event/player checks still span the full selected input root.

The loader exposes a lazy, repeatable file sequence. CLI EDA writes large interval/session CSV tables one history at a time; only compact summaries are retained. The in-memory `build_tables` convenience API is intended for small datasets. The validation pass retains a global event-ID counter for duplicate detection; memory therefore still scales with unique event IDs. Progress is printed every 100 files for large inputs.

The EDA modules are separate from validation:

- `eda/coverage.py` prepares eligible histories and reports coverage and exclusions.
- `eda/activity.py` exports daily event/round counts, UTC-hour round counts and observed round intervals.
- `eda/financial.py` calculates exact-decimal round summaries by player/currency/funding and separate financial flows, bonus adjustments, free-round credits and deposit intervals.
- `eda/sessions.py` compares 15/30/60-minute gaps and exports session details, session financials by funding, and sensitivity summaries.
- `eda/plots.py` generates headless matplotlib figures: coverage/session sensitivity and per-player timelines of rounds, stakes, deposits and withdrawals.
- `eda/report.py` orchestrates analysis, CSV exports, Markdown reporting and provenance.

`config/eda.toml` controls session thresholds, the primary descriptive threshold, optional observation bounds, maximum player plots (default 20), and Markdown table row limit (default 50). CSV tables contain every eligible history; plot examples are selected round-robin across directories, taking largest-round histories first within each directory. They are descriptive examples, not a representative sample. Large-dataset overview plots summarize counts by directory instead of putting thousands of player IDs on an axis. Set explicit timezone-aware `observation_start` and `observation_end` to analyze `[start, end)`; leave them blank for full available histories. Filtering happens before descriptive calculations. EDA does not yet generate repeated 7/14/30-day feature windows or target labels.

A session comprises eligible ROUND events separated by at most the configured inactivity gap. A strictly greater gap starts a new session. Ambiguous GameAction events, unknown event types and missing event_order spans also break continuity; financial events do not extend a round session. Equal timestamps preserve source order. Sessions may cross midnight. Duration is first-to-last-round elapsed time, including pauses; singletons have zero duration and an undefined (blank) rate. Sessions at observation or continuity boundaries may be truncated. Session monetary summaries stay separate by funding.

Structural, chronological and required-round validation errors exclude the affected history. The explicit exception is missing UpdateBonusBalance amounts: those validation errors remain reported, full bonus-credit/debit totals are blank, observed known-amount subtotals and missing counts are exported, and otherwise valid rounds remain eligible. Cross-file duplicate event IDs or repeated player IDs exclude affected histories. Global metadata errors block all histories; file-specific errors affect their own histories. Missing manifests/currency mappings are warnings; report outputs still explain the exclusions. Wallet diagnostics do not block amount-based analysis. Unknown and GameAction events are preserved in the source and event counts but excluded from round-based summaries. Recognized non-round events are simply outside the round definition. Every table identifies its player and currency; no monetary totals mix currencies. MIXED rounds remain their own category.

Outputs are under `reports/eda/`: `summary.md`, eleven CSV tables in `tables/`, one overview and up to `max_player_plots` example timelines in `figures/`, and `provenance.json`. The provenance records raw/support-file hashes, analyzer source hashes, both configurations, runtime versions and the current artifact list. Existing generated files are overwritten on rerun; the artifact list identifies current outputs if fewer histories are analyzed later. Raw inputs and normalized events are not written. Files such as spreadsheet lock files are not treated as histories or provenance inputs.

Coverage is unverified: empty calendar dates are not filled with zero, calendar spans are not exposure, and UTC hours are not inferred local hours. Stake standard deviation is the sample statistic (n−1), blank for fewer than two rounds. Deposits/withdrawals with blank funding are not assigned to REAL or BONUS; free-round credits are separately reported as bonus credits according to supplied semantics. Float conversion is restricted to chart rendering; monetary tables retain Decimal values. Rates and elapsed times are floating point.

## Running all nested raw data

The completed combined reports are in [reports/full/validation.md](reports/full/validation.md), [reports/full/validation.json](reports/full/validation.json), and [reports/full/eda/summary.md](reports/full/eda/summary.md). The earlier demo reports remain available under `reports/`.

```bash
.venv312/bin/python -m gambling_research.cli all --raw data/raw --out reports/full
# A single cohort uses the same loader and commands:
.venv312/bin/python -m gambling_research.cli all --raw data/raw/154 --out reports/cohort-154
```

The full audit found 216,496 missing bonus-adjustment amounts affecting 5,205 histories. These values are not reconstructed from `balance_after`. New event types such as `MainBet`, `FreeRoundBet`, `LockedWithdrawals` and `balance_reconciliation` remain unresolved and excluded from round-based calculations; no new cash-flow or round interpretation is inferred from their names. Provider clarification is needed before complete financial flow accounting. UNKNOWN currency is an explicit lack of information, not a common unit; only individual-account monetary results are reported.

## Next research steps

Review the unresolved event semantics, MIXED allocation and history coverage first. Then agree on configurable session gaps, win thresholds, loss-run definitions and response horizons. Introduce explicit half-open observation windows `[cutoff - days, cutoff)` for 7/14/30 days; truncate before all computations and test invariance to appended future events. Do not select cutoffs using a future outcome in the feature module. Keep target construction separate.

EDA should begin with player/funding/currency-specific activity, round intervals, sessions, stake distributions, deposit intervals and time plots. Show exclusions and coverage next to results. Only after reviewing those definitions should aggregated, loss-to-deposit and win-response numeric features be implemented. Automated time-series features, sequential mining, HMM and predictive models remain future work.
