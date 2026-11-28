# Session architecture foundation, Phases 3 and 4

26 November 2026

The common layer, the 10,000-account lock, and the 240-account Training pilot are implemented and independently verified. Phase 1 and Phase 2 are accepted. Owner acceptance of Phases 3 and 4 is pending. [Research status](research_status.md) · [Common data and family contract](session_common_contract.md)

## Implementation

| Component | Delivery |
| --- | --- |
| Logical layer | `common_data.py` and `common_fields.py` reuse activity-v1 on a full-history `PlayerView`. Domain-separated HMAC-SHA256 keys identify accounts, sessions, gaming blocks, adjacent candidates, context and administrative activations. The reader validates keys, source positions, order and account ownership. |
| Physical layer | `common_parquet.py` publishes typed account batches, a field dictionary and a provenance manifest behind one atomic generation pointer. The reader verifies the exact bytes decoded and revalidates relationships. `monetary_export.py` applies the approved export rounding to already-computed Decimal aggregates with explicit overflow handling. |
| Split | `common_split.py` and `audit/session_split_prepare.py` reconcile the verified v4 roster and documented exposure, assign and verify the locked memberships, and keep provider mappings under owner-only access. |
| Pilot | `audit/common_session_pilot.py` selects accounts from the exact lock, runs the shared preparation and verifies read-back against source topology. It saves its roster, statistics and immutable Parquet generation under the ignored processed-data directory. |

The monetary utility uses a `decimal128(38, 2)` export boundary. The topology and F0–F4 research outputs retain their existing precision. The common pilot verifies frozen FX and directed export rounding on the first eligible round from each selected account, for 480 successful conversions. Synthetic fixtures cover signed net result, GGR, half-up and directed rounding, overflow and scale-preserving Parquet serialization. [Owner-approved rounding](research_decisions.md#absolute-eur-aggregate-export-rounding)

PyArrow 26.0.1 is pinned in the optional `common` extra and isolated from the legacy environment. In the pinned pandas version, temporarily adding PyArrow to the legacy environment changed the string backend and surfaced two cutoff regression failures. The restored legacy environment passed all six temporal-integrity checks. The pilot scopes source admission to the previously verified Python-backed string storage. The accepted phase fingerprints and the 26 preflight source/evidence fingerprints matched. All 80 retained F0/F1, F3 v1, F3 v2 and F4 artifact hashes matched after integration.

## Locked split

The split preparation used verified roster, validation and research artifact metadata. It reconstructed 20 documented targeted-exposure rosters with a deduplicated union of 594 accounts. These accounts were assigned 472 to Training and 122 to Validation. The historical integration smoke selector was recovered from its archived command and reconciled to the verified report order and recorded counts. The lock binds the canonical roster, evidence, assignment configuration and identity policy to dataset fingerprint `a25f57f453f6fc01e4f4ef39fec33f7ecd2f78b732b746022762da59890f3885`. The complete manifest SHA-256 is `d97d005609a6cdf2617f9fab9da5dec4062a19d4d54a7f19f59c57d9a2aa72c6`. [Recovered exposure evidence](../reports/session_foundation/common_split_smoke_evidence.json) · [Restricted lock manifest](../data/processed/session_common/split-v1/manifest.json)

| Currency | Training | Validation | Internal Test |
| --- | ---: | ---: | ---: |
| AUD | 78 | 16 | 30 |
| BRL | 226 | 61 | 50 |
| CAD | 241 | 58 | 52 |
| CHF | 87 | 25 | 20 |
| DKK | 30 | 5 | 4 |
| EUR | 4,908 | 980 | 1,038 |
| IDR | 24 | 7 | 3 |
| KZT | 3 | 0 | 1 |
| MXN | 49 | 14 | 9 |
| NOK | 56 | 15 | 17 |
| PLN | 717 | 179 | 162 |
| RUB | 107 | 25 | 19 |
| TRY | 8 | 2 | 1 |
| UAH | 1 | 0 | 0 |
| USD | 465 | 113 | 94 |
| **Total** | **7,000** | **1,500** | **1,500** |

The standalone membership Parquet is 637,371 bytes. Split preparation took 3.07 seconds with 523,608 KiB peak RSS. Recorded activation is a balancing stratum and belongs in restricted assignment provenance. The lock is internal to an extract that has already undergone population-level descriptive exploration. Its targeted exposure inventory covers the documented evidence available in this workspace. Account grouping is established within the unified v4 roster. Person-level linkage and an external evaluation population require additional evidence.

## Training-only pilot

The runner selected 120 accounts per package across five history-size bands per package with a fixed hash rank. Input histories ranged from 31,601 to 2,941,375 bytes. The selected roster SHA-256 is `8f7ad96a0ba742050cc575afa6e7444d087cb2206857f1c9c9afdbcaaae0b46d`. The common generation manifest SHA-256 is `3be7c4088b64cdd0121662113b99e6789756a687bc8ac7d9c6a52cfbd0108cec`. It pins the same complete split. [Pilot statistics and artifact hashes](../data/processed/session_common/pilot-v1/statistics.json)

| Measure | Count |
| --- | ---: |
| Training accounts | 240 |
| Source events | 697,402 |
| Eligible rounds | 693,343 |
| Activity sessions | 2,083 |
| Gaming blocks | 3,231 |
| Financial-only sessions | 19 |
| Single-activity sessions | 124 |
| Two-activity sessions | 39 |
| Candidate adjacent links | 1,843 |
| Structurally eligible links | 1,807 |
| Structurally unavailable links | 36 |
| In-session context | 1,139 |
| Intersession context | 1,342 |
| Unassigned context before first or after last session | 142 / 101 |
| Separate recorded activations | 56 |

All 36 unavailable links had a conservative continuity break. The context table includes 1,376 observed bonus balance credits, 343 debits, 521 free-round payout records, eight free-round status records and four free-bet award records. These are source classifications. The sample covered 12 currencies and all 240 accounts had a frozen rate. Counts by currency are EUR 160, PLN 30, USD 17, CAD 11, RUB 6, BRL 5, CHF 3, NOK 3, IDR 2, AUD 1, DKK 1 and TRY 1.

The conservative preflight algorithm produced 2,251 activity sessions on these same histories. Activity-v1 removed 168 technical or residual-event activity boundaries across 53 accounts while reproducing all 3,231 gaming blocks. The most frequent removed-boundary witness was `GameAction:win`, present in 111 of these boundary intervals. Multiple source barrier types can contribute to one interval.

The immutable generation occupies 6,933,404 bytes across the seven Parquet tables, schema dictionary and provenance files. Preparation, publication and verified read-back took 9.18 seconds and peaked at 210,948 KiB RSS. Read-back matched published row counts, schemas, foreign keys, locked membership and source positions, timestamps and order projected from the accepted topology. [Reproduction commands](../README.md#common-session-data-and-training-pilot)

## Verification and remaining research work

The complete suite ran once after integration and returned 291 passed and four skipped. A focused run with the preserved pinned optional F4 dependencies passed all four native-kernel tests. Separate restored-environment temporal verification passed six tests. The test suite contains synthetic exact-arithmetic and nanosecond boundary checks, cross-account and orphan rejection, corruption rejection, interrupted activation with a previous valid generation, and generation pinning under concurrent publication. [Integration log](../data/processed/session_common/integration_tests.txt) · [Native kernel regression](../data/processed/session_common/f4_optional_regression.txt)

The independent audit reproduced all 10,000 assignments and all 240 selected Training accounts. It verified 107 schema fields, eight published artifact hashes, 17 code and five source fingerprints, and 13 aggregate statistics. A separate metadata review reproduced the membership of all 20 exposure rosters and checked 37 evidence hashes. The raw replay matched every common field across eight selected Training histories, including 35,292 source events, 152 sessions, 322 gaming blocks, 144 adjacent links, 187 context records, and 11 activations. Hand-calculated synthetic fixtures, rational currency arithmetic and eight failure-injection scenarios passed. The audit recorded no material findings and took 0.78 seconds. [Aggregate independent evidence](../reports/session_foundation/common_independent_verification.json) · [Audit replay](../audit/common_foundation_oracle.py)

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 data/processed/session_common/.venv/bin/python \
  -m audit.common_foundation_oracle --out data/processed/session_common/independent-replay.json
```

Feature adaptation and marker definitions require a separate assignment after owner acceptance. The session, link and feature contracts are retrospective. AUD-01, AUD-02 and AUD-11 remain open for observation design, verified availability, ascertainment and follow-up.
