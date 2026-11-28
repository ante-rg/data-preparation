# Behavioral Markers and Thresholds · Phase B implementation

Phase B published 250 primary pilot definitions and 36 additional F3 variant aliases on the locked 240-account Training pilot. The 286 logical markers resolve from 172 physical columns, 72 references to frozen F3 columns, 36 pilot-specific F3 aliases and six F4 occupancy aliases. The owner accepted Phase A and authorized Phase B. Phase B owner acceptance and final representation selection remain pending. [Exact marker catalog](../data/processed/session_common/behavioral-markers-phase-b-v1/bundle/primary_catalog.md) · [Contract](behavioral_marker_contract.md)

## Population and calibration

The publication reused 697,402 source events, 693,343 eligible rounds, 2,083 activity sessions, 3,231 gaming blocks, 1,807 eligible adjacent links and 19 financial-only sessions via their accepted publications. The discovery and application groups contain 192 and 48 Training accounts, respectively. The partition is the existing `ad4476dd00129c6025da9f794d23fdc63157ae62e5401f37bbc80ece862c8bec`. Between them, the groups contain 1,733 and 350 sessions and 1,510 and 297 eligible links. The internal application data and Phase A transfer evidence were previously explored. The Phase B counts describe this pilot.

Both Phase A generations and the independent Phase A receipt were authenticated. The reviewed checkpoint contains 621 definitions, 606 executable definitions, 6,056 evaluated rules and 54,616 pair comparisons with a 508-test regression. Phase B verified 940 protected paths, including the 922 Phase A accepted dependencies, both Phase A generations and their receipts. The new selection lists all 621 definitions. It records 230 as primary, 36 as aliases, 228 as sensitivities, 94 as deferred, 33 as unsupported and zero as redundant. Added rule-level entries provide 20 primary and 17 deferred definitions. Redundancy evidence for physical and logical representations is in the comparative report. [Versioned selection registry](../data/processed/session_common/behavioral-markers-phase-b-v1/selection_manifest.json) · [Phase A verification](../reports/session_foundation/behavioral_marker_phase_a_independent_verification.json)

All promoted population thresholds were inherited from the authenticated Phase A discovery freeze. The replay reconciled exact discovery and application counts and threshold ties for 263 logical entries. Five loss-streak entries changed evaluability while keeping the fixed or calibrated thresholds. Eighteen entries implement new fixed cutoff/support combinations, comprising the 90-minute duration rule and 17 occupancy definitions at the required F4 floors. The existing F4-A2 state-2 occupancy rule had the same cutoff and support already. The selection was written before scoring, with SHA-256 `de5587b44de8157dd221737184c23eba7722ba8b176ed24f0ec833bc0270c1c2`. [Threshold registry](../data/processed/session_common/behavioral-markers-phase-b-v1/bundle/threshold_registry.json)

## Marker inventory and descriptive results

| Family | Primary definitions | Physical columns | Source references and aliases |
| --- | ---: | ---: | --- |
| F0 | 28 | 28 | |
| F1 | 84 | 84 | 40 primary definitions for the original F1 and 44 for the game-aware candidate |
| F2 | 48 | 48 | Eight per numerical representation |
| F3 | 72 | 0 | 72 references across eight primary variants plus 36 aliases across four sensitivity variants |
| F4 | 18 | 12 | Two directional aliases per successful two-state model |
| Total | 250 | 172 | 114 references and aliases, including the 36 additional F3 variants |

There are 24 state grids, 24 eligible-link grids, one session-history grid and four destination-history grids. They use 29 physical values tables and 53 coverage tables. The primary catalog includes 108 intrinsic state, 115 adjacent-link, seven session-history and 20 destination-history definitions. The detailed breakdown by funding, representation and scope, together with all partition-specific positive, negative and unresolved counts and contributing account counts, is in the comparative readiness report. That report covers 605 executable sensitivity or deferred comparisons and 12,400 same-scope primary pairs per partition. It displays 841 partition-specific pairs meeting the overlap reporting rule. Six algebraic F4 equivalences had identical values and identical NULL positions. The four F3 sensitivity variants are equivalent on the exact frozen pilot vocabularies and tables. [Comparative readiness](../data/processed/session_common/behavioral-markers-phase-b-v1/bundle/comparative_readiness.json)

The table below gives positive / negative / unresolved counts. Parentheses give the number of accounts with at least one evaluable row. The complete catalog gives these figures for every logical marker. The dictionary gives the formula behind each indicator comparison. [Marker dictionary](../data/processed/session_common/behavioral-markers-phase-b-v1/bundle/marker_dictionary.json)

| Pilot rule or sensitivity | Discovery | Application |
| --- | ---: | ---: |
| F0 recorded duration ≥90 minutes | 179 / 1,554 / 0 (192) | 39 / 311 / 0 (48) |
| F0 REAL median stake >€2, one-round minimum | 73 / 787 / 873 (143) | 27 / 175 / 148 (42) |
| F0 REAL median stake >€2, five-round minimum | 50 / 677 / 1,006 (135) | 22 / 154 / 174 (41) |
| F0 REAL play intensity >19.6583 rounds/minute, one-round minimum | 102 / 696 / 935 (140) | 29 / 164 / 157 (42) |
| F0 REAL play intensity >19.3798 rounds/minute, five-round minimum | 86 / 641 / 1,006 (135) | 22 / 154 / 174 (41) |
| F1 observed REAL loss streak ≥10 | 666 / 22 / 1,045 (134) | 152 / 7 / 191 (41) |
| F1 observed BONUS loss streak ≥10 | 879 / 28 / 826 (173) | 157 / 5 / 188 (40) |
| F1 MIXED loss streak ≥1, inclusive discovery P90 | 291 / 28 / 1,414 (119) | 52 / 9 / 289 (26) |
| F1 MIXED loss streak >1, strict sensitivity | 13 / 101 / 1,619 (66) | 1 / 26 / 323 (16) |
| F0 duration above own earlier-session median | 383 / 578 / 772 (103) | 60 / 105 / 185 (24) |
| F1 REAL adjacent-game destination stake above frozen prior P95 | 123 / 637 / 2,995 (75) | 11 / 150 / 876 (26) |
| F1 REAL adjacent-game ten-round median above frozen prior P95 | 70 / 555 / 3,130 (72) | 9 / 125 / 903 (25) |
| F4-A2 within-fragment switching ≥0.10 with 50 modeled rounds and 50% coverage, deferred | 159 / 1,034 / 540 (192) | 22 / 212 / 116 (48) |

The REAL and BONUS discovery loss maxima cutoffs are 56 and 49. Fixed and population loss streaks are physically distinct on this pilot. The ten-round MIXED rule had no confirmed pilot positives, and the inclusive MIXED P90 cutoff is dominated by tied one-round runs. A strict comparison both removes ties from positives and leaves censored ties unresolved. The duration and play intensity thresholds have distinct measurement clocks. The play-intensity values above are rounded for display. The F0 absolute median uses the accepted fixed-FX cent-precision state, and relative monetary change uses the accepted unrounded endpoint computation.

## Owner decisions and limits

- F1 game-controlled signed 25% comparisons remain sensitivity evidence at the structural, 50% and 80% shared-round support floors. The REAL increase was evaluable on 256, 107 and 65 discovery links and 75, 48 and 31 application links, respectively. Owner selection of a principal support floor is open. The versioned selection registry carries the corrected source mapping for each of the four cross-game five-pair sensitivities. It records total primary unavailable pairs and the separate signed unavailable counter alongside the exact Phase A rule.
- F2 personal thresholds, unstable stronger-support thresholds and unverified directional pNN40 changes remain outside the primary catalog. F2 retains all six numerical representations and the unsupported MIXED scope. Finite discovery and stability support can change on broader Training.
- F4 switching at the higher rounds and coverage floor was compared with positive modeled-edge support and at least four modeled edges, plus the Phase A lower support variants. The two stricter-floor alternatives give the same labels on this pilot. The modeled fragments have at least five modeled rounds, which supply at least four edges. The minimum edge count for a principal switching marker remains an owner decision.
- Destination windows after the destination round are retrospective persistence statistics with frozen references. Phase A covered longer medians against P95. Longer persistence against the historical median, context/funding combinations with fewer than ten evaluable discovery accounts and individual event-level trigger magnitudes remain deferred. Fixed completed histories passed future-append checks. A retrospective terminal session can extend when later activities arrive.
- AUD-01, AUD-02 and AUD-11 continue to govern prospective research. Full-Training calibration, final representations and full-population extraction require separate authorization.

## Verification and reproduction

The combined regression passed 522 tests, including 14 new focused checks, with 13 existing F3 multiprocessing deprecation warnings. The selection profile took 4.13 seconds and reached 1,104,580 KiB peak RSS. Bounded publication took 15.72 seconds through staging and reached 1,131,120 KiB peak RSS there. Verified read-back and all protected-path checks passed before activation. The documented reader reopened the immutable bundle with its pinned manifest, resolved all 53 grids, and returned the aliased F3 link grid and F0 coverage grid with their expected ordered row counts. The published manifest SHA-256 is `deaf67abe76aa798f6c24abdfa956a1e33561e16ac85f253cdf38e18a2da13b4`. [Reproduction commands](../README.md#behavioral-marker-phase-b) · [Regression log](../reports/session_foundation/behavioral_marker_phase_b_regression.txt) · [Manifest](../data/processed/session_common/behavioral-markers-phase-b-v1/bundle/manifest.json)

The independent audit reconstructed 557,342 marker cells, checked the aligned coverage statuses, and directly verified the 341,408 physical cells, exact ordered keys for all 53 grids, all 286 registry rules and the alias and model identities. It authenticated 170 earlier family payloads, reconstructed 18 stronger-floor modeled-edge comparisons and 26 other support comparisons, verified two future-append fixtures and rejected an altered scratch artifact. The audit passed with no material findings. The receipt binds the published manifest and selection hashes. It took 7.65 seconds at 1,248,004 KiB peak RSS. [Independent verification](../reports/session_foundation/behavioral_marker_phase_b_independent_verification.json) · [Oracle and command interface](../audit/behavioral_marker_phase_b_oracle.py)

```bash
"$f4_python" -m gambling_research.runtime audit.behavioral_marker_phase_b_oracle \
  --bundle data/processed/session_common/behavioral-markers-phase-b-v1/bundle \
  --out /tmp/ante-phase-b-audit-replay.json
```

## Documentation synchronization

| Reviewed section | Result |
| --- | --- |
| Repository entry points and component responsibilities | Added runner, selectors and reader to the root agent guide. Existing common and numerical entry points remain consistent with their published schemas. |
| Shared data flow and dependencies | Added the authenticated Phase A-to-Phase B selection, freeze, scoring and access path. Reviewed the common keys, phase-specific histories, fixed FX, catch22 cache, vocabularies and frozen models against their contracts. |
| Numerical and marker representations and counts | Retained descriptions and counts for the five numerical families. Added marker scope, grid and storage counts, with the detailed per-funding inventory in the comparative report. |
| Operational commands and artifact access | Added bounded Phase B reproduction, the verified reader and the combined environment required to open the sources. Existing commands and runtime launcher remain consistent. |
| Calibration, approval and stage handoff | Recorded Phase A acceptance, Phase B authorization, exploratory pilot limits and separate owner acceptance. Documented future authorization gates and unresolved supports. |
| Roadmap and comparative evaluation | Retained the five standalone primary family comparisons and deferred downstream evaluation under the existing audit gates. |

## Complete assignment file inventory

All task paths are relative to the assignment's starting workspace. Phase A code and both generations were preserved. Existing uncommitted research files remain in place. No task files were deleted.

| Group | Status | Paths |
| --- | --- | --- |
| Source code | Created | `audit/behavioral_marker_phase_b.py`, `audit/marker_phase_b_f01.py`, `audit/marker_phase_b_f234.py`, `src/gambling_research/features/marker_publication.py` |
| Tests | Created | `tests/test_marker_phase_b_f01.py`, `tests/test_marker_phase_b_f234.py`, `tests/test_marker_publication.py` |
| Configuration | None | |
| Documentation | Created | `docs/behavioral_marker_contract.md`, `docs/behavioral_marker_implementation_report.md` |
| Documentation | Modified | `README.md`, `README_AGENTS.md`, `docs/research_decisions.md`, `docs/research_status.md` |
| Independent audit evidence | Created | `audit/behavioral_marker_phase_b_oracle.py`, `reports/session_foundation/behavioral_marker_phase_b_independent_verification.json` |
| Generated artifacts | Created | `reports/session_foundation/behavioral_marker_phase_b_regression.txt` and the restricted files listed below |

The following created files are relative to `data/processed/session_common/behavioral-markers-phase-b-v1/`. The run also used ignored temporary staging directories, a draft selection moved to `/tmp/ante-phase-b-draft-selection-f19abaa.json` and the workspace status captures at `/tmp/ante-phase-b-start-status` and `/tmp/ante-phase-b-final-status`.

- `.publication.lock`
- `bundle/comparative_readiness.json`
- `bundle/grid-01-coverage.parquet`
- `bundle/grid-01-values.parquet`
- `bundle/grid-02-coverage.parquet`
- `bundle/grid-02-values.parquet`
- `bundle/grid-03-coverage.parquet`
- `bundle/grid-03-values.parquet`
- `bundle/grid-04-coverage.parquet`
- `bundle/grid-04-values.parquet`
- `bundle/grid-05-coverage.parquet`
- `bundle/grid-05-values.parquet`
- `bundle/grid-06-coverage.parquet`
- `bundle/grid-06-values.parquet`
- `bundle/grid-07-coverage.parquet`
- `bundle/grid-07-values.parquet`
- `bundle/grid-08-coverage.parquet`
- `bundle/grid-08-values.parquet`
- `bundle/grid-09-coverage.parquet`
- `bundle/grid-09-values.parquet`
- `bundle/grid-10-coverage.parquet`
- `bundle/grid-10-values.parquet`
- `bundle/grid-11-coverage.parquet`
- `bundle/grid-11-values.parquet`
- `bundle/grid-12-coverage.parquet`
- `bundle/grid-12-values.parquet`
- `bundle/grid-13-coverage.parquet`
- `bundle/grid-13-values.parquet`
- `bundle/grid-14-coverage.parquet`
- `bundle/grid-14-values.parquet`
- `bundle/grid-15-coverage.parquet`
- `bundle/grid-15-values.parquet`
- `bundle/grid-16-coverage.parquet`
- `bundle/grid-16-values.parquet`
- `bundle/grid-17-coverage.parquet`
- `bundle/grid-17-values.parquet`
- `bundle/grid-18-coverage.parquet`
- `bundle/grid-18-values.parquet`
- `bundle/grid-19-coverage.parquet`
- `bundle/grid-19-values.parquet`
- `bundle/grid-20-coverage.parquet`
- `bundle/grid-20-values.parquet`
- `bundle/grid-21-coverage.parquet`
- `bundle/grid-21-values.parquet`
- `bundle/grid-22-coverage.parquet`
- `bundle/grid-22-values.parquet`
- `bundle/grid-23-coverage.parquet`
- `bundle/grid-23-values.parquet`
- `bundle/grid-24-coverage.parquet`
- `bundle/grid-25-coverage.parquet`
- `bundle/grid-26-coverage.parquet`
- `bundle/grid-27-coverage.parquet`
- `bundle/grid-28-coverage.parquet`
- `bundle/grid-29-coverage.parquet`
- `bundle/grid-30-coverage.parquet`
- `bundle/grid-31-coverage.parquet`
- `bundle/grid-32-coverage.parquet`
- `bundle/grid-33-coverage.parquet`
- `bundle/grid-34-coverage.parquet`
- `bundle/grid-35-coverage.parquet`
- `bundle/grid-36-coverage.parquet`
- `bundle/grid-37-coverage.parquet`
- `bundle/grid-38-coverage.parquet`
- `bundle/grid-39-coverage.parquet`
- `bundle/grid-40-coverage.parquet`
- `bundle/grid-41-coverage.parquet`
- `bundle/grid-42-coverage.parquet`
- `bundle/grid-43-coverage.parquet`
- `bundle/grid-44-coverage.parquet`
- `bundle/grid-45-coverage.parquet`
- `bundle/grid-46-coverage.parquet`
- `bundle/grid-47-coverage.parquet`
- `bundle/grid-48-coverage.parquet`
- `bundle/grid-48-values.parquet`
- `bundle/grid-49-coverage.parquet`
- `bundle/grid-49-values.parquet`
- `bundle/grid-50-coverage.parquet`
- `bundle/grid-50-values.parquet`
- `bundle/grid-51-coverage.parquet`
- `bundle/grid-51-values.parquet`
- `bundle/grid-52-coverage.parquet`
- `bundle/grid-52-values.parquet`
- `bundle/grid-53-coverage.parquet`
- `bundle/grid-53-values.parquet`
- `bundle/manifest.json`
- `bundle/manifest.sha256`
- `bundle/marker_dictionary.json`
- `bundle/primary_catalog.md`
- `bundle/selection_manifest.json`
- `bundle/threshold_registry.json`
- `selection_manifest.json`
