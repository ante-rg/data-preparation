# Session-based F2 catch22 experiment

The six session-based F2 representations are implemented, published and independently verified on the exact 240-account Training pilot. Each contains 2,083 state rows and 1,807 structurally eligible adjacent-link rows with 330 predictors per matrix. All variants share the ordered common keys, including 19 financial-only state rows. The owner accepted F1 and authorized these experimental comparisons. F2 is verified and awaits owner acceptance. [F2 contract](f2_session_contract.md) · [Operational commands](../README.md#session-based-f2-catch22-experiment)

## Implementation

| Component | Responsibility |
| --- | --- |
| `f2_session_signals.py` | Resolves authenticated common block positions to the admitted native-currency source and builds finite round-indexed runs. Adds game boundaries and predecessor resets under B for monetary signals. |
| `f2_session_cache.py` | Stores one typed row per unique source-aligned finite run. Binds ordering, predecessor, sample, configuration and native backend fingerprints. Calculates the three run medians. |
| `f2_session_matrices.py` | Aggregates finite estimates by funding, signal, characteristic and activity session. Computes destination minus origin on each eligible link. Publishes contributing-run counts and endpoint status separately. |
| `f2_session_readiness.py` and `f2_game_analysis.py` | Describe structural length and finite yield, game switches, sensitivity and individual feature readiness. |
| `audit/f2_session_pilot.py` | Profiles a subset, stages the verified cache, and publishes and verifies all six independent generations using the existing family publisher. |

Decimal signal arithmetic uses 80 working digits, ample for this pilot's provider-cent precision. Nonterminating ratios round in that context before Float64 conversion. The legacy extreme-scale guard and catch22 normalization apply within each finite run. Synthetic tests verified positive-scale invariance on suitable native-price sequences. Finite-precision effects remain possible near a numerical limit or a backend decision boundary.

The median midpoint uses the exact binary endpoint values before rounding to Float64. The square-root method compares twice the cumulative Float64 weight with the compensated total and detects close comparisons. The close case uses independent radical groups to detect exact cancellation and enclosing integer intervals to resolve unequal sums. Each characteristic only uses weights of runs with finite values for that characteristic. Transition coverage records endpoint availability and subtraction status. The common links locate the corresponding endpoint run counts in state coverage.

## Coverage and segmentation

| Policy | Available state cells | Sessions with any value | Available transition cells | Links with any value | Accounts with a finite state / transition |
| --- | ---: | ---: | ---: | ---: | ---: |
| A, common gaming blocks | 182,481 / 687,390 | 1,631 / 2,083 | 88,719 / 596,310 | 918 / 1,807 | 240 / 193 |
| B, same-game monetary runs | 169,976 / 687,390 | 1,629 / 2,083 | 79,870 / 596,310 | 917 / 1,807 | 240 / 193 |

The six variants share 110 all-null MIXED state columns and 110 all-null MIXED transition columns. F0 recorded 503 MIXED rounds in 380 sessions. F1 observed 461 MIXED blocks, with all 439 loss and seven win follow-ups truncated. The longest MIXED block in this pilot had eight rounds, below the 24-sample F2 minimum. Coverage separately counts runs of at least 8, 24, 40, 48 and 79 samples and estimates actually returned. The cache records 10,864 characteristic estimates unavailable because of the 40- or 79-sample requirements. No evaluated characteristic was nonfinite above its length floor. The published matrices recorded no nonfinite values or invalid differences. [F0 comparison](f0_session_implementation_report.md) · [F1 comparison](f1_session_implementation_report.md) · [Coverage and readiness](../data/processed/session_common/f2-pilot-v1/analysis.json)

For every aggregation method, game-aware segmentation removed 12,505 available state cells and 8,849 available transition cells. All joint availability, values, and coverage for `inter_round_seconds` matched exactly between A and B. The same-game restriction raised the count of eligible nonconstant REAL stake runs from 797 to 1,516, while the number of sessions with a finite REAL stake characteristic fell from 725 to 624. The corresponding BONUS counts moved from 853 to 1,038 runs and from 795 to 668 sessions. An increase in run count can coexist with lower session availability when the added runs occur in sessions that already contributed. The report lists length and contributing-weight distributions by characteristic. [Segmentation sensitivity](../data/processed/session_common/f2-pilot-v1/analysis.json)

## Game switching and aggregation

There were 4,792 game changes among 690,112 compatible adjacent pairs in 1,009 sessions and 220 accounts. The pooled pair rate was 0.694% and the equal-account rate was 0.700%. Median distinct games per session was one, and the 95th percentile was ten, including zero-game sessions in the distribution.

| Funding | Game changes / pairs | Median same-game run | Stake changed within game | Stake changed across switch | Median elapsed seconds within / across |
| --- | ---: | ---: | ---: | ---: | ---: |
| REAL | 3,107 / 421,900 | 36 | 2.69% | 74.54% | 2 / 66 |
| BONUS | 1,685 / 268,170 | 38 | 1.85% | 70.03% | 2 / 68 |
| MIXED | 0 / 42 | 1 | 7.14% | Unavailable | 4 / unavailable |

Equal-account stake-change rates within and across games were 2.63% and 74.14% for REAL, and 2.42% and 73.81% for BONUS. Exact Decimal inequality determines whether the stake changed. Absolute native changes are described within each currency and funding category. Relative changes use positive previous stake. The pilot had zero zero-denominator exclusions in this compatible-pair analysis. Record-weighted quantiles use linear interpolation. Equal-account quantiles use the inverse empirical CDF with one unit of mass per contributing account. The game and stake results describe recorded behavior in the bounded pilot. [Detailed game-switch statistics](../data/processed/session_common/f2-pilot-v1/cache/game_switching.json)

| Comparison | A state cells changed | A transition cells changed | B state cells changed | B transition cells changed |
| --- | ---: | ---: | ---: | ---: |
| Equal-run vs. sample count | 5.36% | 8.87% | 26.55% | 42.02% |
| Equal-run vs. square root | 5.09% | 8.34% | 23.95% | 38.99% |
| Sample count vs. square root | 0.42% | 0.85% | 4.93% | 9.00% |

Rates use jointly finite cells. Under equal-run aggregation, changing A to B changed 42.05% of jointly finite states and 54.18% of jointly finite transitions. The report provides per-characteristic differences, paired denominators and correlations, agreement across the three methods, and sensitivity by contributing count and run-length ratio. Feature-readiness tables include nulls, zeros, distinct values, quantiles and redundancy. The correlation screen requires 30 paired values with absolute Pearson correlation of at least 0.98 or equality of at least 99%. Descriptive changes and coverage answer different questions. [Comparative report](../data/processed/session_common/f2-pilot-v1/analysis.json)

## Resources and provenance

| Stage | Elapsed time | Peak RSS | Evidence |
| --- | ---: | ---: | --- |
| 12-account profile | 1.26 s | 182 MiB | 915 unique runs, 577 backend calls and 168 reused estimates. The profile estimated about 14 MB for the cache and 83 MB for six Parquet payloads via account-count extrapolation. |
| 240-account cache | 18.77 s | 434 MiB | 38,183 unique runs, 20,503 backend calls, 10,185 repeated run requests and 4,846 reused backend results. Actual cache size was 24.4 MB. |
| Six-variant derivation and read-back | 12.65 s | 814 MiB | All six families used the persisted cache. The six published generations total about 30.1 MB, including matrices, coverage, dictionaries, reports and manifests. |

The active family manifests bind the accepted common generation, split, roster, source fingerprints, preserved F0 and F1 references, study design and immutable cache SHA-256 `ffc72617f9796436d46096993e99778fbd88259a797038b12e8e3a9b18608053`. The comparison report is externally pinned by every family report. A temporary contract wording edit overlapped the first publication. All six families were republished with the restored contract fingerprint, and every payload hash was identical to the initial publication. The initial immutable generations and their pins are preserved. [Profile](../data/processed/session_common/f2-profile-v1/cache_statistics.json) · [Cache statistics](../data/processed/session_common/f2-pilot-v1/cache_statistics.json) · [Final family pins](../data/processed/session_common/f2-pilot-v1/derivation_statistics.json)

## Verification and limits

The full integration suite in the isolated common environment passed 388 tests with four optional F4 skips. The existing F3 suite reported 13 multiprocessing deprecation warnings. Focused regressions cover signed transition arithmetic, characteristic-specific nulls, fixed common alignment, numerical safeguards, all three medians, repeat-run integrity and Training admission before source access. [Integration test log](../data/processed/session_common/f2-verification/integration_tests.txt)

The independent oracle replayed six deterministic Training histories, three per provider package. It reconstructed 29,611 source events, 29,426 eligible rounds and 3,928 signal-run memberships. Using 831 direct backend calls, it matched 23,100 estimate and availability checks. It independently recovered 4,124,340 state cells, 3,577,860 transition cells, the corresponding coverage cells and all 46,680 ordered keys across the family tables. The oracle also checked 660 characteristic coverage rows, 408 readiness distributions and 612 sensitivity distributions. A forged family dependency, an incorrect cache pin and corrupted cache Parquet were rejected. It found no material issues in the bounded scope. [Independent evidence](../reports/session_foundation/f2_independent_verification.json) · [Replay source](../audit/f2_session_oracle.py)

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 data/processed/session_common/.venv/bin/python \
  -m audit.f2_session_oracle \
  --cache-sha256 ffc72617f9796436d46096993e99778fbd88259a797038b12e8e3a9b18608053 \
  --derivation-sha256 335654996f073cef0a487e18c07c9f6125a63f050901e56fb3db9a62905b7a31 \
  --out /tmp/f2-audit-replay.json
```

Direct source and catch22 reconstruction covered the six sampled histories. The full-pilot matrix checks used authenticated common data and persisted runs. Game-distribution arithmetic was directly replayed on the same sample. The full-pilot game-switch and pair counts were reconciled against common blocks and cache diagnostics.

The study leaves all six representations available for owner review. The approved data scope is retrospective and limited to the Training pilot. Game-specific segmentation supplies a sensitivity comparison. AUD-01, AUD-02 and AUD-11 remain open. F3 adaptation requires separate authorization.
