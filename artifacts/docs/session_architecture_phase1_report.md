# Session architecture foundation, Phase 1

The owner approved the retrospective session design, five standalone feature families, a fixed EUR FX snapshot for later work, and a locked account-grouped Internal Test split. Phase 1 delivers the topology foundation. The verified preflight and legacy F0–F4 methods serve as reproducible references. [Approved decisions](research_decisions.md#approved-session-architecture-foundation) · [Preflight](session_architecture_preflight.md)

## Implemented

`prepare_activity_topology(view, gaming_gap_minutes=60)` returns `activity-v1` from one admitted, normalized full-history `PlayerView`. It records 1-based per-account session IDs and source row positions. The first and last eligible round or valid nonzero signed `DepositWithdraw` delimit each session. A qualifying gap of exactly 60 minutes stays inside the session. Extract-edge, single-event, and financial-only sessions are admitted under the approved retrospective assumption. Source-order gaps split sessions and stay visible as boundary reasons. Clipped observation views are rejected so the complete-history assumption cannot be applied through this entry point to prospective windows. [Component](../src/gambling_research/features/activity_topology.py)

Gaming blocks reuse the existing round and continuity logic and remain inside one activity session. The separate gaming gap defaults to 60 minutes. Funding switches, residual gaming events and configured or unresolved breaks still split the blocks. Known non-extending status or bonus events already outside those rules can occur between rounds in a block. A balance correction or reconciliation remains a conservative gaming break and can occur inside one activity session. Finance can keep the activity session open across a large round-to-round gap. Conservative continuity segments retain the originating source reason and can serve both gaming and adjacent-link diagnostics.

The topology keeps activity, in-span context, intersession context and unassigned edge context addressable in source order. Non-extending bonus records remain available in the appropriate context. Adjacent links record whether the endpoints share a conservative continuity segment. This flag describes a recorded barrier check. Future relation eligibility and any effect of a bonus on later behavior require separate evidence. Administrative self-exclusion is exposed only through separate outcome positions. The source-order gap flag can still mark a discontinuity at the same position as an outcome record.

## Verification

The focused suite passed **45 tests**, including **11 new cases** and 34 existing topology, time-series and temporal regressions. New checks cover exact UTC boundaries through one nanosecond, source-order ties, separate activity and gaming gaps, technical and residual events, funding switches, confirmed gaps, short and financial-only histories, context retention and administrative outcomes. [Focused tests](../tests/test_activity_topology.py)

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 .venv312/bin/python -m pytest -q -p no:cacheprovider \
  tests/test_activity_topology.py tests/test_session_preflight_topology.py \
  tests/test_feature_temporal_integrity.py tests/test_eda.py tests/test_time_series.py
```

**Independent verification passed.** The auditor admitted six synthetic CSV histories containing 42 events through the normal full-history loading path. Eight runs reproduced independently derived activity membership, boundaries, gaming blocks, continuity spans, links, context and outcome positions at 60- and 120-minute gaming settings. No significant defects were observed. The evidence contains the fixtures, reviewed source fingerprints and replay command. The preflight evidence and all 80 prior bundle output hashes matched after implementation. [Independent verification](../reports/session_foundation/independent_verification.json)

## Scope and remaining decisions

Retrospective completeness is an assumption about the supplied account histories. Point-in-time event availability, outcome ascertainment and coverage remain open under AUD-01, AUD-02 and AUD-11. Phase 1 leaves relation rules, adapted features and markers, the FX snapshot, split assignments and Parquet publication for separately authorized work. No full-population scan or model run was needed.

The affected files are the new topology module and its tests, this report, the independent audit evidence, and the [agent handoff](../root/research_roadmap.md), [research decisions](research_decisions.md) and [research status](research_status.md). **Implemented and verified.** Owner acceptance of Phase 1 and authorization for Phase 2 are pending.
