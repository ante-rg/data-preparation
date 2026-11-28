# F0 session-based aggregated statistics

26 November 2026

`F0/session-aggregates-v1` is implemented and independently verified on the accepted 240-account Training pilot. The owner accepted Phases 3 and 4 and authorized this F0 adaptation. Owner acceptance of F0 is pending. [F0 contract](f0_session_contract.md) · [Research decisions](research_decisions.md#approved-session-based-f0-baseline)

## Implementation and semantics

| Files | Result |
| --- | --- |
| `features/f0_state.py` | 66 intrinsic features, formed by nine session-level transaction, bonus and duration measures plus 19 separate measures for each of REAL, BONUS and MIXED. State coverage tracks source opportunities and missing or incomplete monetary inputs. |
| `features/f0_transition.py` | 66 signed absolute and 51 relative changes on eligible common links. The separate coverage table tracks missing endpoints and evaluable zero-origin denominators. |
| `features/family_publication.py` | Reusable typed Parquet publication and exact-byte verified reading. It pins the common generation and split, checks ordered observation keys and activates complete immutable generations. |
| `features/f0_legacy_mapping.py` and `features/f0_readiness.py` | The 63 legacy definitions map to 44 scoped adaptations, eight diagnostic fields and 11 removed historical summaries. The analytical document reports published distributions, opportunity counts and redundancy. |
| `audit/f0_session_pilot.py` | Reads each accepted Training source once against its locked SHA-256, resolves the published common positions, calculates both matrices and verifies Parquet read-back. |

Native monetary sums and outcome classification use exact Decimal values. Sample stake variance uses rational intermediates. Decimal means and standard deviations use at least 80 significant digits before snapshot conversion and final serialization. State wagering and gross payout totals use their approved directed rounding. Signed money changes are calculated on unrounded endpoints and use half-up export rounding. Exported total payout minus exported total stake can therefore differ from exported net result. Ratios use positive unrounded denominators where required. [Monetary policy](research_decisions.md#absolute-eur-aggregate-export-rounding)

## Published Training pilot

The exact accepted roster yielded 697,402 source events, 693,343 eligible rounds and 19 financial-only sessions. Source admission verified the original file digests. All 2,083 session keys and 1,807 eligible link keys matched the accepted common generation in order. The common table has 1,843 candidate links. The final generation SHA-256 is `a1f942f9327cabbab69e399023f50110ceee3cb9aff192f0de283844ba8a0e64`. It references common manifest `3be7c4088b64cdd0121662113b99e6789756a687bc8ac7d9c6a52cfbd0108cec` and split manifest `d97d005609a6cdf2617f9fab9da5dec4062a19d4d54a7f19f59c57d9a2aa72c6`. [Generation resources and hashes](../data/processed/session_common/f0-pilot-v1-verified/run_statistics.json)

| Matrix | Rows | Numerical features | Available cells | Null cells | Published zero cells |
| --- | ---: | ---: | ---: | ---: | ---: |
| States | 2,083 | 66 | 98,444 | 39,034 | 48,785 |
| Transitions | 1,807 | 117 | 105,721 | 105,698 | 38,628 |

| Funding | Eligible rounds | Sessions with an eligible round | Sessions with a round-gap pair | Eligible round-gap pairs | Available state cells | Available transition cells |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| REAL | 423,185 | 1,062 | 950 | 421,900 | 28,911 | 32,555 |
| BONUS | 269,655 | 1,279 | 1,238 | 268,170 | 31,290 | 36,684 |
| MIXED | 503 | 380 | 16 | 42 | 21,369 | 18,686 |

There were 607 compatible adjacent deposit pairs in 210 sessions. Every state feature varied somewhere in the pilot. Five MIXED transition columns were constant among their one to ten available values. `rel_change__MIXED_std_stake_sample_eur` was unavailable on every eligible link. The published transition values include 29,409 positive changes, 37,684 negative changes and 38,628 zeros. Rounding can contribute to zero counts on monetary columns. Among relative changes with both endpoints available, 38,004 cells had a zero origin. The pilot recorded zero nonfinite values, unrepresentable continuous state calculations, monetary overflows or serialization failures. [Per-feature distributions and denominator coverage](../data/processed/session_common/f0-pilot-v1-verified/.current/analysis.json)

The descriptive redundancy screen flags pairs with at least 30 jointly available values and an absolute Pearson correlation of at least 0.98 or exact numerical agreement on at least 99% of paired values. It found six state and 23 transition pairs, with zero pairs meeting the equality rule. REAL round counts and losing-round counts had r = 0.9994 across all 2,083 states and share the eligible-round partition. MIXED mean and median stake had r = 0.9999 across 380 sessions with MIXED rounds. The sparse MIXED observations often give the two statistics similarly small samples. The full analytical document lists the paired sample sizes and correlations. Feature membership follows the approved contract.

The final generation occupies 1,642,746 bytes. The state and transition Parquet files are 408,171 and 557,979 bytes. The state and transition coverage files are 181,790 and 163,942 bytes. Preparation, analysis, initial publication and verified read-back completed in 9.64 seconds at 288,576 KiB peak RSS. The corrected publisher verified and republished the materialized payload in 0.56 seconds at 217,928 KiB peak RSS.

## Verification

The complete integration suite passed 349 tests, with the optional F4 binaries supplied from their preserved isolated dependency directory. The 80 existing F0/F1, F3 and F4 output hashes still match. [Complete test log](../data/processed/session_common/f0_integration_tests.txt)

The independent audit found that a substituted in-memory common key could pass the initial writer's alignment check under the genuine common manifest identity. The pilot used the genuine keys. The publisher and reader now authenticate common observation and membership projections from pinned Parquet bytes. The corrected family and common Parquet suites passed 49 focused tests. The master republished all seven payload files byte-for-byte into a new generation with corrected provenance, using the already published matrices and documents. The auditor reproduced rejection of four substituted common projections in both paths and rechecked interruption and corruption handling. [Final provenance and payload hashes](../data/processed/session_common/f0-pilot-v1-verified/.current/provenance.json)

The independent replay matched 28,790 feature and diagnostic cells across six Training histories with 23,092 source events. This included 5,901 monetary values and 80 changes that distinguish rounding after subtraction from subtracting exported cents. Two synthetic currencies exercised 756 unrounded and 756 serialized cells. Across all 240 accounts, the audit reconciled 2,880 funding count groups exactly and 2,160 monetary groups within exact rounding bounds using the preserved full-history reference. It independently verified all 183 feature summaries, 214 schema fields, 63 mappings, seven payload hashes and every observation key. No material findings remain. [Independent evidence](../reports/session_foundation/f0_independent_verification.json) · [Audit replay](../audit/f0_session_oracle.py)

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 data/processed/session_common/.venv/bin/python \
  -m audit.f0_session_oracle --out data/processed/session_common/f0-independent-replay.json
```

## Reproduction and scope

Run from the repository root with the pinned common environment. The command verifies the accepted split, common generation, FX and roster fingerprints before loading the Training inputs and writes a new destination.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 data/processed/session_common/.venv/bin/python \
  -m audit.f0_session_pilot --out data/processed/session_common/f0-pilot-replay
```

The feature dictionaries specify units, null and zero rules, comparability and rounding. `analysis.json` gives per-feature distributions, availability, zeros, transition signs and redundancy at 30 or more paired observations. Flagged associations describe the published Training pilot. The accepted common observation and split contracts apply, and AUD-01, AUD-02 and AUD-11 remain open for prospective research.
