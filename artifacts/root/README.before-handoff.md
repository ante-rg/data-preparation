# Behavioral risk research in online gambling

This project develops descriptive features from chronological account activity for responsible-gambling research and harm prevention. The primary workflow uses activity sessions and adjacent-session observations. The owner accepted bounded experiments for all five session feature families on the locked Training pilot. The owner also accepted the game-aware F1 experiment as a separate candidate alongside the original control. The owner accepted both behavioral marker pilots and approved a scoped Phase B amendment on the same locked Training accounts.

[Common data and split](#common-session-data-and-training-pilot) · [Environment and runtime](#environment-and-runtime) · [Artifact reading](#read-and-verify-existing-artifacts) · [Behavioral markers](#behavioral-marker-phase-b) · [Representation review](#representation-review-and-population-extraction-design) · [Research readiness](#research-readiness) · [Legacy workflows](#legacy-workflows-and-evidence)

## Provider v4 and the Common Data Layer

The two provider-v4 packages contain 10,000 account histories and 28,518,941 recorded events. Each package supplies UTC source events, original event order and account-currency metadata. A `ROUND` records a complete logical round with gross payout. Signed net gambling result is gross payout minus stake. REAL, BONUS and MIXED remain distinct. Source reconciliation records and reported wallet balances provide context and diagnostics. [p1 provider contract](data/raw/p1/README.md) · [p2 provider contract](data/raw/p2/README.md)

The Common Data Layer derives `activity-v1` from normalized, admitted histories. Eligible rounds and nonzero signed deposit/withdrawal records define activity. A gap strictly above 60 minutes or a source-order interruption resets activity. Nested gaming blocks use a separate 60-minute gaming gap, funding boundaries and conservative continuity breaks. Bonus and other source context remain addressable, and administrative outcomes have a separate table. The accepted fixed FX snapshot converts native amounts offline to nominal EUR using exact Decimal arithmetic. The snapshot supplies a common measurement scale for specified features. It represents 26 November 2026 rates. [Topology](docs/session_architecture_phase1_report.md) · [Common data contract](docs/session_common_contract.md) · [Fixed FX](docs/session_architecture_phase2_report.md)

The locked account split contains 7,000 Training, 1,500 Validation and 1,500 Internal Test accounts. The session experiments use the same **240 Training accounts**, **2,083 activity sessions** and **1,807 structurally eligible adjacent links**. Their intrinsic state matrices use `(player_id, session_id)` and their transition matrices use `(player_id, transition_id)`. Coverage, context and provenance travel separately from predictors. The lock and row-level data remain in restricted processed storage. [Locked split and pilot](docs/session_architecture_phases3_4_report.md)

## Published session representations

| Family and representation | Published | State predictors each | Transition predictors each | Status |
| --- | ---: | ---: | ---: | --- |
| F0 Aggregated Statistics | 1 | 66 | 117 | Owner accepted |
| F1 Hand-crafted Behavioral Features, original control | 1 | 156 | 213 | Owner accepted |
| F1 Hand-crafted Behavioral Features, game-aware candidate | 1 | 177 | 240 | Owner accepted the bounded experiment |
| F2 Catch22 Time-Series Features | 6 | 330 | 330 | Owner accepted the bounded experiment |
| F3 Sequential Pattern Mining | 12 | 300 | 400 | Owner accepted the bounded experiment |
| F4 Hidden Markov Models | 3 | 22 | 22 | Owner accepted the bounded experiment |

All published session representations use the same ordered 2,083 activity-session keys and 1,807 structurally eligible adjacent-link keys.

F2 compares two sequence policies and three run-weighting rules. F3 retains twelve variants spanning token, gap and vocabulary choices. Its four stake-threshold sensitivity variants have identical vocabularies and numerical payloads to their primary partners on this pilot. F4 retains the independently verified two-state F4-A1, F4-A2 and F4-B2 representations. F4-B1 remains inconclusive under the matched GMM stability gate, with its diagnostic evidence preserved. The owner subsequently approved a portfolio of recommended, alternative and conditional population representations. [F0](#session-based-f0-aggregated-statistics) · [F1](#session-based-f1-behavioral-features) · [F2](#session-based-f2-catch22-experiment) · [F3](#session-based-f3-sequential-pattern-experiment) · [F4](#session-based-f4-hidden-markov-models)

## Environment and runtime

Run commands from the repository root with Python 3.12.16. Use a separate environment for the common Parquet workflow and another for the optional native F4 dependencies. The commands below use fresh paths so existing verified environments can be reused as they are.

```bash
install -d -m 700 data/processed/session_common
common_env=data/processed/session_common/.venv-replay
f4_env=data/processed/session_common/.f4-session-replay-venv
python3.12 -m venv "$common_env"
"$common_env/bin/python" -m pip install -r requirements-research.txt -e '.[dev,common]'
python3.12 -m venv "$f4_env"
"$f4_env/bin/python" -m pip install -r requirements-research.txt -e '.[dev,common,f4]'
common_python="$common_env/bin/python"
f4_python="$f4_env/bin/python"
```

Use `python -m gambling_research.runtime <module> [arguments]` for the session commands. The launcher selects Python-backed pandas strings before loading the target, so source admission and nanosecond cutoff checks use the verified behavior even with PyArrow installed. The option is active for the command and inherited by the current fork workers. Invoke the launcher again for a fresh interpreter. Imported code can opt in through the nestable `python_string_storage()` context manager. Importing it leaves pandas settings intact. The launcher is separate from the fingerprinted runners and readers. [Runtime source](src/gambling_research/runtime.py)

Run the complete regression in the combined environment to include the optional native F4 tests.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  "$f4_python" -m gambling_research.runtime pytest -q -p no:cacheprovider
```

To reuse the existing verified environments, set `common_python=data/processed/session_common/.venv/bin/python` and `f4_python=data/processed/session_common/.f4-session-venv/bin/python` instead. Use the existing verified bundles for read-only work. The reproduction commands below use fresh outputs and are for separately authorized reproductions.

## Read and verify existing artifacts

The common reader pins a generation and verifies its digest, Parquet schema and relationships. Use the bound family reader with the exact common generation and the family's declared schema. It verifies artifact digests, split identity, and all ordered state and transition keys. F2 additionally binds its run cache. F3 binds its frozen vocabulary and internal partition. F4 binds its frozen model and transformation to the discovery, fit-sample and common checkpoints.

| Published artifact under `data/processed/session_common/` | Verified reader or schema | Checkpoint evidence |
|---|---|---|
| `pilot-v1/common` | `features.common_parquet.read_common` | [Common manifest and lock](docs/session_architecture_phases3_4_report.md) |
| `f0-pilot-v1-verified`, `f1-pilot-v1` | `features.family_publication.read_family` with `TABLE_SPECS` from each pilot module | [F0](docs/f0_session_implementation_report.md) · [F1](docs/f1_session_implementation_report.md) |
| `f1-game-aware-v1` | `read_family` with `audit.f1_game_aware_pilot.TABLE_SPECS` | [Experimental F1](docs/f1_game_aware_implementation_report.md) |
| `f2-pilot-v1/F2-*` | `audit.f2_session_pilot.read_f2_family` with the pinned cache digest | [Derivation statistics](data/processed/session_common/f2-pilot-v1/derivation_statistics.json) |
| `f3-session-v1/F3-*` | `read_family` with `features.f3_session_matrices.table_specs(vocabulary)` | [Comparison and vocabulary binding](data/processed/session_common/f3-session-v1/comparative_analysis.json) |
| `f4-session-v1/F4-{A1,A2,B2}` | `read_family` with `features.f4_session_matrices.table_specs(2)` | [Publication index](data/processed/session_common/f4-session-v1/publication_summary.json) · [Freeze summary](data/processed/session_common/f4-session-v1/freeze_summary.json) |
| `behavioral-markers-phase-b-v1` | `features.marker_publication.open_markers` and `read_markers` | [Marker contract](docs/behavioral_marker_contract.md) · [Implementation report](docs/behavioral_marker_implementation_report.md) |
| `behavioral-markers-phase-b-amended-v1` | `audit.behavioral_marker_review_amendment.open_amended_markers` | [Approved amendment](docs/behavioral_marker_policy_amendment.json) · [Publication manifest](data/processed/session_common/behavioral-markers-phase-b-amended-v1/bundle/manifest.json) |

For F3, obtain each ordered vocabulary from the verified freeze checkpoint. For F4, authenticate the standalone frozen model with `features.f4_session_fit.read_frozen(path, expected_sha256)` and the digest recorded in the freeze summary. Use a pinned manifest from the listed checkpoint when verifying a specific accepted representation. Each published family includes typed predictor and coverage tables, a feature dictionary and a provenance manifest.

## Research readiness

Acceptance covers bounded, retrospective implementation and verification. The owner accepted the representation portfolio and extraction design and authorized the bounded population implementation and profiles. The F4 audit independently reconstructed a bounded Training sample and checked saved fit evidence, likelihoods and feature calculations. Full optimizer replay and independent robust quantile estimation on the fitting population were outside its scope. Prospective predictive validity remains unestablished. AUD-01, AUD-02 and AUD-11 remain open for prediction design, point-in-time availability and outcome follow-up. [Research status](docs/research_status.md) · [F4 audit scope](docs/f4_session_implementation_report.md#resource-profile-and-verification) · [Audit priorities](research_roadmap.md#8-audit-priorities-and-research-readiness-gate)

## Common session data and Training pilot

The retrospective common layer uses the accepted `activity-v1` topology and fixed EUR snapshot. It publishes typed Parquet tables for players, sessions, gaming blocks, adjacent links, context, separate administrative outcomes, and split membership. The complete 10,000-account split is a separate immutable artifact. The pilot contains at most 240 Training accounts and pins the complete split by SHA-256. [Common data contract](docs/session_common_contract.md)

The restricted key, prior-exposure evidence, and published data belong under the ignored processed-data directory. Preserve the existing owner-only key to reproduce the same research identifiers and membership. The key-creation command is only for initial setup and refuses to overwrite an existing key. Use a new destination to reproduce a locked manifest or pilot.

```bash
"$common_python" -m gambling_research.runtime audit.session_split_prepare create-key \
  --key data/processed/session_common/identity.key
"$common_python" -m gambling_research.runtime audit.session_split_prepare lock \
  --key data/processed/session_common/identity.key \
  --out data/processed/session_common/split-replay
"$common_python" -m gambling_research.runtime audit.common_session_pilot \
  --key-file data/processed/session_common/identity.key \
  --split data/processed/session_common/split-v1 \
  --split-sha256 d97d005609a6cdf2617f9fab9da5dec4062a19d4d54a7f19f59c57d9a2aa72c6 \
  --out data/processed/session_common/pilot-replay --limit 240
```

Use `gambling_research.features.common_parquet.read_common(pilot_directory / "common")` to verify and read a pinned generation. Keep account-level data restricted. `statistics.json` in the pilot directory gives the aggregate reconciliation, sample coverage, artifact fingerprints and resource measurements. The common layer treats coverage and point-in-time availability as unverified.

## Session-based F0 aggregated statistics

`F0/session-aggregates-v1` uses the accepted common generation and its exact 240 Training accounts. The state matrix has 66 intrinsic features per common activity session. The transition matrix has 117 change features per structurally eligible adjacent link. The family generation contains both typed matrices, two aligned coverage tables, the versioned feature dictionary, the complete legacy mapping, and per-feature analytical results. [F0 implementation report](docs/f0_session_implementation_report.md)

Reproduce the bounded publication with the same common environment and a new restricted destination.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 "$common_python" \
  -m gambling_research.runtime audit.f0_session_pilot --out data/processed/session_common/f0-pilot-replay
```

Use `features.family_publication.read_family(directory, common, TABLE_SPECS)` with the verified common generation and `TABLE_SPECS` from `audit.f0_session_pilot`. The reader checks the common and split identity and the complete ordered keys. The independently verified family directory is `data/processed/session_common/f0-pilot-v1-verified`. Its `run_statistics.json` records resource measurements and the generation manifest fingerprint. Keep row-level artifacts under the ignored processed-data directory.

## Session-based F1 behavioral features

`F1/session-behavior-v1` uses the same locked 240-account Training pilot. It describes within-session loss, win-response, deposit and bonus-credit observations and direct adjacent-link relations. Use `audit.f1_session_pilot.TABLE_SPECS` with the corrected family reader. [F1 implementation report](docs/f1_session_implementation_report.md)

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 "$common_python" \
  -m gambling_research.runtime audit.f1_session_pilot --out data/processed/session_common/f1-pilot-replay
```

### Experimental game-aware F1

`F1/session-behavior-game-aware-v1` carries the accepted control columns forward on all 2,083 session and 1,807 eligible-link keys. It adds game-conditioned adjacent stake changes, strict and matched-game loss and significant-win responses, and direct adjacent-link composition. The aligned coverage tables include the original windows and financial associations, observed game switches, rule sensitivities and denominator availability. The restricted historical-context Parquet and its manifest live under the candidate's `checkpoint/` directory. The candidate manifest binds both. Historical context is separate from the intrinsic state and transition predictor matrices. The owner accepted the independently verified experiment and retained both F1 representations for comparison. [Experimental contract](docs/f1_game_aware_contract.md) · [Results and verification](docs/f1_game_aware_implementation_report.md)

Use the combined environment and fresh restricted destinations to profile and reproduce the experiment.

```bash
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  "$f4_python" -m gambling_research.runtime audit.f1_game_aware_pilot \
  --profile-accounts 10 --out data/processed/session_common/f1-game-aware-profile-replay
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  "$f4_python" -m gambling_research.runtime audit.f1_game_aware_pilot \
  --out data/processed/session_common/f1-game-aware-replay
```

The full command can resume an unpublished checkpoint under the same output path when all saved input and source fingerprints match. Keep all row-level evidence under the ignored processed-data directory.

## Session-based F2 catch22 experiment

The owner accepted the independently verified F2 experiment and retained all six standalone representations for comparison on the same locked 240 Training accounts. The A variants use common gaming blocks. The B variants split monetary signals at game changes and keep the same pace signal. For each policy, suffixes 1, 2 and 3 identify the equal-run, sample-count and square-root sample-count medians. Each variant contains 2,083 state rows, 1,807 eligible adjacent-link rows and 330 predictors in each matrix. [F2 contract](docs/f2_session_contract.md) · [Results and verification](docs/f2_session_implementation_report.md)

Reproduce with the isolated common environment and a new destination. Profile on a deterministic subset first. The cache stage reads the accepted Training histories once and writes a verified immutable dependency. The derive stage uses that dependency to publish all six variants and their aggregate analytical report.

```bash
f2_output=data/processed/session_common/f2-pilot-replay

OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 "$common_python" -m gambling_research.runtime audit.f2_session_pilot profile \
  --accounts 12 --out data/processed/session_common/f2-profile-replay
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 "$common_python" -m gambling_research.runtime audit.f2_session_pilot cache \
  --out "$f2_output"
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 "$common_python" -m gambling_research.runtime audit.f2_session_pilot derive \
  --out "$f2_output" --cache-sha256 "$(cat "$f2_output/cache/provenance.sha256")"
```

The existing pilot is under `data/processed/session_common/f2-pilot-v1`. Its `derivation_statistics.json` pins the six variant manifests and the comparative report. To read a published variant, use the [research runtime](#environment-and-runtime) and call `audit.f2_session_pilot.read_f2_family(variant_directory, "A1", expected_cache_sha256=cache_digest)`, passing the matching variant and its pinned cache manifest digest. The reader authenticates the run cache, family manifest and exact observation keys. Keep the cache and all row-level Parquet outputs under the ignored processed-data directory.

## Session-based F3 sequential-pattern experiment

Session F3 applies the v1 token vocabulary and the verified v2 matching and discovery methods to accepted activity envelopes. A 192-account discovery partition freezes twelve vocabularies. All 240 Training accounts, including the 48 internal application accounts, supply complete aligned state and eligible-link matrices for each representation. The application results describe transfer within Training. [Contract](docs/f3_session_contract.md) · [Implementation and results](docs/f3_session_implementation_report.md)

The bounded runner reuses verified checkpoints. Use the pinned common environment and a fresh owner-only destination under the ignored processed-data directory. Run the deterministic profile first, then the twelve-variant experiment.

```bash
f3_output=data/processed/session_common/f3-session-replay
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 "$common_python" -m gambling_research.runtime audit.f3_session_pilot \
  --out "$f3_output" --profile-only
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 "$common_python" -m gambling_research.runtime audit.f3_session_pilot \
  --out "$f3_output"
```

Each directory with an F3 variant ID contains a frozen vocabulary, feature dictionary, analysis, provenance and four Parquet tables behind one generation pointer. Read it with `features.family_publication.read_family(directory, common, table_specs(vocabulary))` and `table_specs` from `features.f3_session_matrices`. Use the exact common generation and vocabulary pinned in the experiment. Keep row-level matrices, token checkpoints and account support masks under the ignored processed-data directory.

The owner accepted the session F3 experiment and retained all twelve representations for comparison. Each of the four stake-threshold sensitivity variants has the same frozen vocabulary and numerical matrices as its primary partner on this pilot. The owner approved F3-A2 for the primary population comparison along with four alternatives and two conditional sensitivity representations.

## Session-based F4 hidden Markov models

The four variants compare accepted gaming blocks with resets at observed game switches, and currency-specific scaling with common nominal EUR. Discovery uses the previously verified 192-account partition and three grouped folds. Frozen pairs are applied across all 240 Training accounts, with the 48 internal application accounts reported separately. Session states and signed adjacent-link changes use the accepted common keys. The [contract](docs/f4_session_contract.md) defines the emissions, selection gates and matched comparisons.

Use the isolated F4 environment from [Environment and runtime](#environment-and-runtime). The runner authenticates the common, split, FX and earlier-family artifacts and performs the structural preflight and discovery-only profile before fitting. Its output directory is owner-only and supports authenticated candidate checkpoint recovery.

```bash
f4_out=data/processed/session_common/f4-session-replay
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 "$f4_python" \
  -m gambling_research.runtime audit.f4_session_pilot --out "$f4_out"
```

Use `--phase preflight` to stop after structural counting or `--phase profile` to stop after the fit-cost profile. A complete replay stores `discovery_comparison.json`, `freeze_summary.json` and `application_comparison.json`. `publication_summary.json` pins each successful family generation. Read it with `features.family_publication.read_family(directory, common, table_specs(selected_states))` and `table_specs` from `features.f4_session_matrices`. Keep the models, fitting identities and row-level tables in restricted processed storage. [Implementation and verification](docs/f4_session_implementation_report.md)

The owner accepted the independently verified experiment. It published F4-A1, F4-A2 and F4-B2 with 22 predictors per matrix. F4-B1 remains inconclusive under the matched GMM stability gate. The owner approved F4-A2 for the primary population comparison and F4-A1 and F4-B2 as alternatives. [Independent audit](reports/session_foundation/f4_session_independent_verification.json)

## Behavioral marker Phase A

Phase A uses the verified published matrices and aligned coverage, plus the authenticated destination-game history checkpoint. Discovery estimates candidate thresholds on 192 locked Training accounts. Application scoring uses the frozen rules on the other 48 Training accounts. State, adjacent-session and historical-context candidates preserve their originating family and representation. [Design](docs/behavioral_marker_design.md) · [Threshold analysis](docs/behavioral_marker_threshold_analysis.md) · [Owner decisions](docs/behavioral_marker_owner_decisions.md)

Use the combined environment and a dedicated ignored destination. The profile authenticates inputs and measures read cost. The analysis freezes discovery rules on disk before scoring application and verifies protected artifacts before publishing aggregate evidence.

```bash
marker_out=data/processed/session_common/behavioral-markers-phase-a-replay
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  "$f4_python" -m gambling_research.runtime audit.behavioral_marker_phase_a \
  --profile --out "$marker_out"
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  "$f4_python" -m gambling_research.runtime audit.behavioral_marker_phase_a \
  --out "$marker_out"
```

Open `aggregate/manifest.json` for the artifact inventory and hashes. `marker_dictionary.json`, `threshold_registry.json`, `coverage_distributions.json`, `cooccurrence.jsonl` and `decision_cards.json` give the detailed aggregate evidence. This is the owner-accepted Phase A evidence. The Phase B selection records which definitions were carried into the bounded pilot. [Reviewed aggregate bundle](data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/aggregate/manifest.json)

## Behavioral marker Phase B

The owner accepted the original bounded bundle with 250 primary pilot definitions and 36 F3 variant aliases across 53 grids on the 240-account Training pilot. A versioned selection freezes discovery rules before application scoring. State and eligible-link outputs use their common keys, with personal history available on separate scopes. The reader materializes authenticated F3 references and verified aliases alongside physical nullable indicators. The source numerical feature families remain the five standalone comparisons. Population thresholds are pilot estimates. Final representation selection and full-Training calibration require separate authorization. [Contract](docs/behavioral_marker_contract.md) · [Implementation report](docs/behavioral_marker_implementation_report.md)

Use the combined environment and a fresh restricted destination for a replay.

```bash
marker_out=data/processed/session_common/behavioral-markers-phase-b-replay
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
"$f4_python" -m gambling_research.runtime audit.behavioral_marker_phase_b --mode profile --out "$marker_out"
"$f4_python" -m gambling_research.runtime audit.behavioral_marker_phase_b --out "$marker_out"
```

Open the [primary catalog](data/processed/session_common/behavioral-markers-phase-b-v1/bundle/primary_catalog.md) for exact rules and coverage. The [manifest](data/processed/session_common/behavioral-markers-phase-b-v1/bundle/manifest.json) authenticates the selection, dictionary, threshold registry, comparison and typed Parquet tables. Open the restricted bundle with `features.marker_publication.open_markers(output_path)` and call `bundle.read("F0/session-aggregates-v1", "state")`. Pass `coverage=True` to retrieve the aligned diagnostics.

### Approved Phase B amendment

An immutable amendment promotes the approved F1 50% shared-game link rules and F4 four-edge switching rules and defers the inclusive one-round MIXED long-loss rule. The active pilot catalog contains 264 primary definitions and 300 logical markers across the same 53 grids. The amended reader binds the original Phase B bundle and resolves both generations on the verified common keys. In the combined research environment, call `audit.behavioral_marker_review_amendment.open_amended_markers(output_path)` and use the same `bundle.read(representation, scope, coverage=False)` interface. [Approved policy](docs/research_decisions.md#accepted-phase-b-and-approved-marker-amendments) · [Amended inventory](docs/final_feature_representation_review.md#amended-pilot-inventory)

Replay only the approved pilot change into a fresh restricted destination.

```bash
amendment_out=data/processed/session_common/behavioral-markers-phase-b-amended-replay
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  "$f4_python" -m gambling_research.runtime audit.behavioral_marker_review_amendment --out "$amendment_out"
```

## Representation review and population extraction design

The owner approved the complete F0 baseline, game-aware F1, F2-A2, F3-A2 and F4-A2 for the primary population comparisons. The portfolio retains the exact F1 control, all six F2 variants, four F3 alternatives, two conditional F3 sensitivities and two F4 alternatives. These are descriptive research comparisons. [Approved portfolio](docs/population_representation_plan.json) · [Owner decision record](docs/research_decisions.md#accepted-representation-review-and-authorized-population-profiles)

### Bounded population pipeline

Use the combined environment and run `python -m gambling_research.runtime gambling_research.population plan --scope pilot --config config/population.toml` to authenticate and persist a plan. The CLI supports `run --stage prepare`, `run --stage parity`, `profile`, and `verify` against the returned plan digest. The 240-account replay passed exact parity for the approved portfolio and amended marker catalog. P480 and P960 published restricted verified profiles. The profile reader returns ordered Parquet shard batches with explicit feature, marker, coverage and history roles. [Commands, grants and recovery](docs/population_pipeline_contract.md) · [Implementation](docs/population_pipeline_implementation_report.md) · [Resource evidence](docs/population_profiling_report.md)

### Final frozen population datasets

The final verified publication covers 7,000 Training, 1,500 Validation and 1,500 Internal Test accounts. Each partition exposes 19 numerical representations, 234 marker columns, and separate coverage and history views. The holdouts use the approved Training freeze, including all 56 calibrated thresholds and the three two-state F4 extractors. F4 coverage records zero MIXED fitting support, native-currency limitations and missing TRY × REAL in fold 3. [Final dataset index, counts and verification](docs/full_training_execution_plan.md#final-frozen-publication)

## Legacy workflows and evidence

The workflows below describe earlier validation, EDA and full-history experiments. Each section retains its historical parameters, commands and evidence.

### Current provider-v4 workflow

```bash
.venv312/bin/python -m gambling_research.cli validate --raw data/raw/p1 --out reports/v4/p1 --config config/validation_v4.toml
.venv312/bin/python -m gambling_research.cli eda --raw data/raw/p1 --out reports/v4/p1 --config config/validation_v4.toml --eda-config config/eda_v4.toml
.venv312/bin/python -m gambling_research.cli behavioral --raw data/raw/p1 --out reports/v4/p1 --config config/validation_v4.toml --eda-config config/eda_v4.toml
# Repeat with p2, or merge both packages in the feature exporter:
.venv312/bin/python -m gambling_research.features.cli --out data/processed/features
```

Each package contains `csv/<NetID>/<UserID>[SE].csv`, `README.md` and `account_currency.csv`. The loader resolves currency maps relative to their package and retains currency-basis metadata and source README text. All currencies are mapped in v4; amounts are not converted or pooled across accounts/currencies/funding. Residual standalone actions are not regrouped. Funding labels are provider-derived; SE filenames are not used as predictors or labels. Provider-computed reconciliation records are not player actions.

V4 reports: [p1 validation](reports/v4/p1/validation.md), [p2 validation](reports/v4/p2/validation.md), [p1 EDA](reports/v4/p1/eda/summary.md), [p2 EDA](reports/v4/p2/eda/summary.md), [p1 behavioral EDA](reports/v4/p1/behavioral/summary.md), [p2 behavioral EDA](reports/v4/p2/behavioral/summary.md). The original ten demo histories remain at the raw root, so use explicit package roots to avoid mixing them into a v4 run.

V4 has no structural/required-value/metadata errors or missing bonus amounts in the completed audit. Wallet discrepancies remain diagnostic; the provider documents 535 withdrawal exceptions in p1 and 622 in p2. DepositWithdraw aggregates describe observed records, not verified settled cash flow. Reservations/cancellations are kept separate. Exact per-package results and limitations remain in the report provenance.

### Run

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

Validation, EDA, feature extraction and the automated tests run on Python 3.12.16. Exact dependency versions are in `requirements-research.txt`, including `pycatch22==1.0.2`. In this workspace, the Python 3.12 environment is `.venv312`.

### Historical datasets inspected before v4

The original ten demo histories contain 49,973 events and 49,621 ROUND events. Five added folders (`1385`, `154`, `2440`, `2716`, `3218`) contain 5,468 additional histories. The full recursive audit covers 5,478 files, 11,770,667 events and 11,090,881 ROUND events, sharing the same eleven columns. `status` is absent and not required. `account_currency.csv` and `issues.csv` are metadata, not player histories. The demo has eight EUR accounts and two BRL accounts. The 5,468 new accounts have no currency mapping and are explicitly UNKNOWN; no currency is inferred from numeric directory names. All amounts remain in their original account currency; there is no exchange-rate conversion or cross-currency total. The demo source notes say its player IDs and filenames contain original account IDs, despite the initial description calling them anonymized. The added folders have no matching provider metadata.

The report compares file sizes/counts/hashes with the manifest, discovers additional histories independently, and checks missing manifest files. It includes file-level event distributions, date coverage, funding distributions, missing cells and validation findings. See the report for per-player differences.

### Modules and data contract

- `loader.py`: discovers history CSVs, loads original strings, preserves source order and SHA-256 hashes, reads supporting metadata separately. UTF-8/UTF-8 BOM accepted. Structural errors are explicit; malformed-width records are excluded from the rectangular view and reported, and the unmodified source remains authoritative. `rows` counts rectangular records, not malformed records. Bad CSV syntax yields a partial view with an error; never treat it as a complete history.
- `normalization.py`: creates a separate in-memory typed view. Monetary values use exact `Decimal`; nonfinite/invalid/missing values are `None`, never zero. Orders must be unsigned integer strings. Timestamps require an explicit timezone and are converted to UTC in the typed view. Original timestamp strings remain intact. No sorting, deduplication, imputation or round pairing occurs.
- `validation.py`: checks schema, missingness, invalid types, duplicate IDs/rows/orders, timestamp reversals, order gaps/reversals, event semantics, unknown values and incomplete rounds. Event-specific rules are below. Checks apply to source row order. Equal timestamps are allowed. Order gaps/start differences are warnings because partial histories are possible.
- `config.py` and `config/validation.toml`: explicit schema, accepted event/funding types, order start, balance tolerance and example cap.
- `cli.py`: writes JSON and Markdown reports outside raw data. It refuses output directories within raw data and symlink report targets.

Raw and normalized events are separate from derived data. Current feature exports are written under `data/processed`; report tables remain under `reports`. Raw CSVs and provider metadata are never overwritten by the pipeline.

### Event-specific rules and uncertainties

A complete ROUND has valid nonnegative bet/win amounts, a game ID and recognized funding (`REAL`, `BONUS`, `MIXED`). Zero bets/wins are allowed. MIXED is an observed source value: preserve it separately and warn that the REAL/BONUS allocation is unknown. It is not an incomplete round. Non-round GameAction events are never included in complete-round counts, even if they contain monetary fields.

DepositWithdraw and UpdateBonusBalance require signed `amount`. A zero DepositWithdraw is a warning. Deposits are positive and withdrawals negative, and EDA summarizes their counts and amounts separately from round results. The original ten-history demo contained twelve FreeRound events. The validator requires nonnegative `win_amount` for FreeRound credits and preserves blank fields. `selfexclusevOn` requires no financial values and subsequent activity is allowed.

Residual `GameAction:*` rows remain ambiguous. Under the v4 profile, both `BalanceCorrection` and `balance_reconciliation` are recognized and interrupt round continuity. The older profile treats them as unknown. All such rows are retained. An unusable reported balance is diagnostic only. A malformed amount in a field unused for the event's implemented analyses is reported separately from missing or invalid required monetary values.

Wallet diagnostics compare each eligible event's reported balance with the previous source row only when both balances exist and event orders are contiguous. Expected deltas are win minus bet for complete ROUND, signed amount for deposits/bonus updates, and win_amount for FreeRound. Unknown and self-exclusion deltas are skipped, and no initial balance is inferred. Residuals greater than the configurable absolute tolerance (default 0.01 account-currency units) are diagnostics. This is not wallet reconciliation: reservation behavior, partial history and known source issues can affect balances. Balances must not drive financial behavior features.

The original demo manifest declares `training_ready=false`, `source_admission=false`, `wallet_reconciliation_verified=false`, and pending wallet issues for every account. Reproducing source counts does not override these limitations. Self-exclusion is not a clinical diagnosis; descriptive patterns will not establish harmful gambling.

### EDA suite

`validate` writes the validation reports only. Both `eda` and `all` run fresh validation on the same loaded dataset before creating EDA outputs; they currently perform the same pipeline. This deliberately avoids cached-report freshness problems. The legacy command without a subcommand still runs validation. `--raw`, `--out`, and `--config` (alias `--validation-config`) remain supported. `--out` is the report root; EDA goes into its `eda/` subdirectory.

```bash
.venv/bin/python -m gambling_research.cli eda --raw data/raw --out reports --eda-config config/eda.toml
```

History discovery is recursive. Each report/CSV `file` field is a root-relative POSIX path (for example `<NetID>/<UserID>.csv`), so equal basenames in different directories remain distinct. Supporting CSV references are relative to their own metadata directory. A manifest applies to its listed files and direct-folder membership; an existing root demo manifest does not implicitly claim new descendant cohorts. Cross-file duplicate event/player checks still span the full selected input root.

The loader exposes a lazy, repeatable file sequence. CLI EDA writes large interval/session CSV tables one history at a time; only compact summaries are retained. The in-memory `build_tables` convenience API is intended for small datasets. The validation pass retains a global event-ID counter for duplicate detection; memory therefore still scales with unique event IDs. Progress is printed every 100 files for large inputs.

The EDA modules are separate from validation:

- `eda/coverage.py` prepares eligible histories and reports coverage and exclusions.
- `eda/activity.py` exports daily event/round counts, UTC-hour round counts and observed round intervals.
- `eda/financial.py` calculates exact-decimal round summaries by player/currency/funding and separate financial flows, bonus adjustments, free-round credits and deposit intervals.
- `eda/sessions.py` compares 15/30/60-minute gaps and exports session details, session financials by funding, and sensitivity summaries.
- `eda/plots.py` generates headless matplotlib figures: coverage/session sensitivity and per-player timelines of rounds, stakes, deposits and withdrawals.
- `eda/report.py` orchestrates analysis, CSV exports, Markdown reporting and provenance.

`config/eda.toml` controls session thresholds, an optional primary threshold (currently unset), optional observation bounds, maximum player plots (default 20), and Markdown table row limit (default 50). CSV tables contain every eligible history; plot examples are selected round-robin across directories, taking largest-round histories first within each directory. They are descriptive examples, not a representative sample. Large-dataset overview plots summarize counts by directory instead of putting thousands of player IDs on an axis. Set explicit timezone-aware `observation_start` and `observation_end` to analyze `[start, end)`; leave them blank for full available histories. Filtering happens before descriptive calculations. Descriptive EDA includes retrospective 7/14/30-day windows. The current feature export uses full histories; optional explicit-cutoff extraction is supported separately. No target labels are inferred.

A session comprises eligible ROUND events separated by at most the configured inactivity gap. A strictly greater gap starts a new session. Ambiguous GameAction events, unknown event types and missing event_order spans also break continuity; financial events do not extend a round session. Equal timestamps preserve source order. Sessions may cross midnight. Duration is first-to-last-round elapsed time, including pauses; singletons have zero duration and an undefined (blank) rate. Sessions at observation or continuity boundaries may be truncated. Session monetary summaries stay separate by funding.

Structural, chronological and required-round validation errors exclude the affected history. The explicit exception is missing UpdateBonusBalance amounts: those validation errors remain reported, full bonus-credit/debit totals are blank, observed known-amount subtotals and missing counts are exported, and otherwise valid rounds remain eligible. Cross-file duplicate event IDs or repeated player IDs exclude affected histories. Global metadata errors block all histories; file-specific errors affect their own histories. Missing manifests/currency mappings are warnings; report outputs still explain the exclusions. Wallet diagnostics do not block amount-based analysis. Unknown and GameAction events are preserved in the source and event counts but excluded from round-based summaries. Recognized non-round events are simply outside the round definition. Every table identifies its player and currency; no monetary totals mix currencies. MIXED rounds remain their own category.

Outputs are under `reports/eda/`: `summary.md`, eleven CSV tables in `tables/`, one overview and up to `max_player_plots` example timelines in `figures/`, and `provenance.json`. The provenance records raw/support-file hashes, analyzer source hashes, both configurations, runtime versions and the current artifact list. Existing generated files are overwritten on rerun; the artifact list identifies current outputs if fewer histories are analyzed later. Raw inputs and normalized events are not written. Files such as spreadsheet lock files are not treated as histories or provenance inputs.

Coverage is unverified: empty calendar dates are not filled with zero, calendar spans are not exposure, and UTC hours are not inferred local hours. Stake standard deviation is the sample statistic (n−1), blank for fewer than two rounds. Deposits/withdrawals with blank funding are not assigned to REAL or BONUS; free-round credits are separately reported as bonus credits according to supplied semantics. Float conversion is restricted to chart rendering; monetary tables retain Decimal values. Rates and elapsed times are floating point.

### Historical nested-data run

The completed combined reports are in [reports/full/validation.md](reports/full/validation.md), [reports/full/validation.json](reports/full/validation.json), and [reports/full/eda/summary.md](reports/full/eda/summary.md). The earlier demo reports remain available under `reports/`.

```bash
.venv312/bin/python -m gambling_research.cli all --raw data/raw --out reports/full
# A single cohort uses the same loader and commands:
.venv312/bin/python -m gambling_research.cli all --raw data/raw/154 --out reports/cohort-154
```

The full audit found 216,496 missing bonus-adjustment amounts affecting 5,205 histories. These values are not reconstructed from `balance_after`. New event types such as `MainBet`, `FreeRoundBet`, `LockedWithdrawals` and `balance_reconciliation` remain unresolved and excluded from round-based calculations; no new cash-flow or round interpretation is inferred from their names. Provider clarification is needed before complete financial flow accounting. UNKNOWN currency is an explicit lack of information, not a common unit; only individual-account monetary results are reported.

### Next research steps

The earlier full-history roadmap used the shared sequence view for the [descriptive F3 pilot](#descriptive-sequential-pattern-pilot-f3) and future HMM experiments. The F2 catch22 export supports descriptive coverage and sensitivity analysis. Prospective evaluation requires a frozen observation and follow-up design, verified source availability, and grouped, time-aware evaluation. See the [research decisions](docs/research_decisions.md) and [provider questions](docs/provider_questions.md).


### Reusable feature extraction

The default p1/p2 bundle contains four aligned predictor tables.

| File | Numeric features | Purpose |
|---|---:|---|
| `baseline.csv` | 63 | Conventional activity, session, stake and observed financial aggregates |
| `loss_deposit.csv` | 78 | Loss runs, next-deposit links, continued play and bounded loss responses |
| `win_response.csv` | 42 | Significant wins, complete/truncated responses and paired stake/intensity changes |
| `combined.csv` | 183 | Exact column union of the preceding groups |

Every table has identical observation IDs and row order. On both complete v4 packages, default full-history mode produces one row per account × session threshold, or **30,000 rows** at 15, 30 and 60 minutes. There is no selected primary gap. REAL, BONUS and MIXED have separate feature columns.

```bash
.venv312/bin/python -m gambling_research.features.cli --mode full_history --raw-root data/raw --packages p1 p2 --out data/processed/features
```

`config/features.toml` defaults to `history_mode="full_history"`. All supplied rows are validated and included, including every row at the last timestamp. No synthetic end cutoff or trailing-day window is created. Window/cutoff fields in `observation_index.csv` are blank. Actual first/last event timestamps, recorded span, source package, player ID, currency and session-gap context are metadata, not predictor columns. Coverage remains unverified even if the source calls its history complete.

Feature sets omit SE filenames, raw file paths, target/status counts, balances and identifiers. The shared `observation_id` is a join key, not a predictor. Monetary values retain native account currency and separate funding categories. Histories differ in length; full-history features should not be treated as prospective prediction snapshots. History endings may depend on later outcomes.

Counts and sums describe observed data. Undefined means, insufficient follow-up and unavailable bonus totals remain blank. Withdrawal features summarize observed negative DepositWithdraw records; reserves/cancellations are separate and provider exceptions remain unresolved. No wallet reconstruction, learned imputation, scaling, label creation or model fitting occurs.

Export rejects ambiguous repeated account IDs across requested histories and duplicate event IDs across admitted source records. In explicit-cutoff mode, this event-ID check covers the union of records selected by the requested windows. Overlapping windows may reuse the same physical record. A failed admission or calculation leaves the last published bundle readable.

The exporter stages immutable generations under `.generations/` and publishes by atomically switching `.current`. Publication uses POSIX file locking and symlinks. Writers serialize publication and the last completed publication becomes current. Direct filenames stay available for compatibility. Verified readers pin a generation at the start of each load. During the first migration of a legacy flat bundle, the reader hashes and parses each artifact from the same open file. It retries against a pinned generation if migration invalidates the flat read. Retained generations allow an in-progress read to finish after publication and consume disk space on reruns. The provenance manifest records configuration, runtime versions, input/source hashes and artifact hashes. Generated files under `data/processed` are ignored by Git.

```python
from pathlib import Path
from gambling_research.features.io import load_feature_set
X, metadata = load_feature_set(Path("data/processed/features"), "combined")
```

The reader verifies hashes and row alignment, returning numeric predictors in `X` and context and identifiers in `metadata`. `feature_dictionary.json` supplies exact group membership, units, roles and definitions. Account and overlapping-window variants are correlated.

#### Optional catch22 feature group

```bash
.venv312/bin/python -m gambling_research.features.cli --time-series --raw-root data/raw --packages p1 p2 --out data/processed/features_catch22
```

Enable F2 with `--time-series` or `time_series_enabled = true` in the feature config. The default minimum is 24 consecutive finite samples per signal run. Set `--catch22-min-length` or `catch22_min_length` for sensitivity runs. F2 writes `time_series.csv` with 330 predictors across the default three funding sources, and `combined.csv` expands to 513 predictors. `time_series_coverage.csv` carries aligned boundary, signal and estimability counts separately. Use `load_feature_set(path, "time_series")` for predictors and `load_time_series_coverage(path)` for those diagnostics.

Catch22 uses the successive eligible round as its clock. It describes five signals within uninterrupted same-funding blocks of a round session. UTC seconds between rounds are one of the signals. The observation-level statistic is the median of each characteristic's finite run estimates. Short and constant runs, missing samples and unestimable characteristics have explicit coverage counts. See the [signals, sequence contract and verification](docs/research_decisions.md#shared-sequences-and-catch22-f2).

#### Optional explicit-cutoff mode

Use explicit cutoff mode for timestamp-bounded analysis. It also accepts `--time-series`.

```bash
.venv312/bin/python -m gambling_research.features.cli --mode explicit_cutoff --cutoffs data/processed/cutoffs_to_fill.csv --out data/processed/prospective_features
```

The cutoff CSV columns are `source_package,player_id,cutoff_utc`. Supply explicit timezone-aware values. Each window uses `[cutoff - days, cutoff)` and is sliced before computation. All ties at the right endpoint are excluded. Source timestamps must be representable without loss of precision. Invalid timestamps, malformed CSV structure, and a selected span interrupted by an out-of-window source row stop extraction. The filter establishes recorded-time scope. Point-in-time availability remains unverified for provider-derived rounds, funding, withdrawals and continuity barriers.

### Descriptive sequential-pattern pilot (F3)

```bash
.venv312/bin/python -m gambling_research.features.sequence_pilot --out data/processed/f3_pilot_rerun
```

The runner selects a deterministic file-size-stratified panel of up to 240 provider-v4 accounts and prepares their full histories with the shared feature pipeline. It freezes a vocabulary for each 15-, 30- and 60-minute gap using the discovery accounts and applies it to the separate application accounts. The 30-minute gap is the exploratory reference. See the [approved F3 design](docs/research_decisions.md#descriptive-f3-sequential-pattern-pilot).

The destination must be new. The verified pilot is in `data/processed/f3_pilot/`. `pattern_presence_15m.csv`, `pattern_presence_30m.csv` and `pattern_presence_60m.csv` contain the gap-specific predictors. Join them to `observation_index.csv` using `observation_id`. A value of one records a match, zero records absence from a scoreable sequence, and blank means no segment can fit that pattern. Split assignments and coverage are separate. The local bundle also contains the frozen vocabulary, feature dictionary, provenance with artifact hashes, and an aggregate summary. Keep account-level artifacts under the ignored `data/processed/` directory.

### Descriptive sequential-pattern extension (F3 v2)

The verified extension is in `data/processed/f3_v2/`, with the discovery-only profile in `data/processed/f3_v2_profile/`. It uses the preserved F3 v1 panel, independent candidate evidence and 30-minute observation keys. The [implementation report](docs/f3_v2_implementation_report.md) covers vocabulary, scoring, performance and independent acceptance.

For an authorized reproduction, use a new destination. Add `--profile` to run the fixed ten-account discovery profile only.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  .venv312/bin/python -m gambling_research.features.f3_v2_pilot --out data/processed/f3_v2_rerun
```

Each job emits global and category-based selections. Each selection has separate presence, count, normalized-frequency and session-support CSVs. Join by `observation_id`. Use `feature_dictionary.json` for those metrics and `provenance.json` for output hashes, input identities and runtime measurements. Keep split, coverage and bridge diagnostics separate from the motif matrices.

### Descriptive round-indexed HMM pilot (F4)

The [F4 implementation report](docs/f4_implementation_report.md) covers the bounded HMM versus GMM comparison, selection gates, state summaries and feature coverage. F4 uses the optional `f4` dependency extra in addition to the pinned research environment.

For an authorized reproduction, prepare an isolated Python 3.12 environment and use a new destination. The sampling flag reproduces the owner-approved whole-sequence fitting plan for the frozen study panel.

```bash
python3.12 -m venv .venv-f4
.venv-f4/bin/python -m pip install -r requirements-research.txt
.venv-f4/bin/python -m pip install -e '.[f4]'
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  .venv-f4/bin/python -m gambling_research.features.f4_pilot \
  --sample-whole-fit-sequences --out data/processed/f4_rerun
```

The fit requires the preserved `data/processed/f3_pilot/` bundle and the v4 packages. The runner skips application when the discovery selection or final refit is inconclusive. For a selected run, join `observation_features.csv` with the application index by `observation_id` and keep `feature_coverage.csv` separate. `discovery_comparison.json` carries fold and start diagnostics. `frozen_models.json` stores the frozen HMM, matched GMM and transforms, and `provenance.json` records source, artifact and resource information.
