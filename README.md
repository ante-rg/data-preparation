# Gambling behavioral research: validation foundation

Phase 1 implements reusable ingestion and validation only. No predictive models, risk scores, behavioral features or target labels are implemented. The initial findings and proposed EDA are in [reports/validation.md](reports/validation.md); the full machine-readable audit is in [reports/validation.json](reports/validation.json).

## Run

Use Python 3.12:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-validation.txt
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m gambling_research.cli --raw data/raw --config config/validation.toml --out reports
.venv/bin/python -m pytest -q
```

The CLI generates reports even when data problems are found. Exit success means the audit completed, not that data is suitable for training. Inspect `findings`, `metadata_issues`, `structural_issues` and manifest checks. Errors concern invalid required data; warnings concern ambiguity; diagnostics concern the unreliable wallet field. The JSON contains capped examples with source CSV record numbers (header is record 1), event IDs and event orders, plus full counts. Counts may overlap. Blank cells in event-inapplicable columns are reported in missingness statistics and are not errors.

The initial run and all 19 tests passed on Python 3.12.16. Exact dependency versions are in `requirements-validation.txt`. In this workspace, the verified environment is `.venv312` (its interpreter was provisioned under `/tmp/ante-python`); recreate it with the commands above if temporary files are cleared.

## Dataset inspected

Ten histories contain 49,973 events and 49,621 ROUND events, with the same eleven columns in every history. `status` is absent and not required. `account_currency.csv` and `issues.csv` are metadata, not player histories. There are eight EUR accounts and two BRL accounts. All amounts remain in their original account currency; there is no exchange-rate conversion or cross-currency total. Source notes say that player IDs and filenames contain original account IDs, despite the initial description calling them anonymized.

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

DepositWithdraw and UpdateBonusBalance require signed `amount`; a zero DepositWithdraw is a warning. Deposits are positive and withdrawals negative, but this phase does not produce financial aggregates. All twelve observed FreeRound events carry credits in `win_amount`, not `amount`: the validator requires nonnegative `win_amount` for these events. This follows the inspected files and the supplied free-round credit semantics. No amount is copied into a blank field. `selfexclusevOn` requires no financial values and subsequent activity is allowed.

`GameAction:bet` and `GameAction:win` are recognized but ambiguous. `GameAction:terminal`, `BalanceCorrection`, and `UpdateFreebetsAwarded` remain unknown event types pending clarification. Their rows are retained. The provider issue for the freebet event is copied into the JSON report; its missing values are not zero and no cash credit is inferred. Unexpected monetary fields and unrecognized funding values are warnings.

Wallet diagnostics compare each eligible event's reported balance with the previous source row only when both balances exist and event orders are contiguous. Expected deltas are win minus bet for complete ROUND, signed amount for deposits/bonus updates, and win_amount for FreeRound. Unknown and self-exclusion deltas are skipped, and no initial balance is inferred. Residuals greater than the configurable absolute tolerance (default 0.01 account-currency units) are diagnostics. This is not wallet reconciliation: reservation behavior, partial history and known source issues can affect balances. Balances must not drive financial behavior features.

The provider declares `training_ready=false`, `source_admission=false`, `wallet_reconciliation_verified=false`, and pending wallet issues for every account. Reproducing source counts does not override these limitations. Self-exclusion is not a clinical diagnosis; descriptive patterns will not establish harmful gambling.

## Incremental plan after validation

Review the unresolved event semantics, MIXED allocation and history coverage first. Then agree on configurable session gaps, win thresholds, loss-run definitions and response horizons. Introduce explicit half-open observation windows `[cutoff - days, cutoff)` for 7/14/30 days; truncate before all computations and test invariance to appended future events. Do not select cutoffs using a future outcome in the feature module. Keep target construction separate.

EDA should begin with player/funding/currency-specific activity, round intervals, sessions, stake distributions, deposit intervals and time plots. Show exclusions and coverage next to results. Only after reviewing those definitions should aggregated, loss-to-deposit and win-response numeric features be implemented. Automated time-series features, sequential mining, HMM and predictive models remain future work.
