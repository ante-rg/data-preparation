# Game-aware session F1 experiment

26 November 2026

`F1/session-behavior-game-aware-v1` is a separately published retrospective candidate on the exact locked 240-account Training pilot. It carries all 369 original predictors and adds 21 intrinsic state descriptors, their 21 signed changes and six direct link descriptors. The owner accepted this independently verified experiment and retained `F1/session-behavior-v1` as the control. The game-aware representation remains a separate candidate. Final representation selection remains with the owner. [Contract](f1_game_aware_contract.md) · [Experimental manifest](../data/processed/session_common/f1-game-aware-v1/.current/provenance.json)

## Original definitions and candidate additions

The preimplementation inventory classifies 135 state fields and 186 transition fields as unaffected by the proposed comparisons. Eighteen state fields depend on window game composition. Three state fields and six direct transition fields compare monetary stakes at endpoints that can belong to different games. Twenty-one transition fields derive from affected intrinsic state fields. All 709,839 original predictor cells were carried forward exactly, including null and zero values. The four accepted tables, including their original coverage fields, remain exact projections of the candidate. [Impact inventory](f1_game_aware_impact_inventory.json) · [Published mapping](../data/processed/session_common/f1-game-aware-v1/.current/original_to_candidate.json)

The added predictors measure same-game adjacent stake adjustment frequency, qualifying cross-game increases and decreases under the primary rule, strict complete same-game loss and significant-win response, and controlled pre/post response over shared games. Each has a separate REAL, BONUS and MIXED field. The direct link predictors measure game-set Jaccard overlap and fixed-origin-weight shared-game relative change. Detailed sensitivity, directions, opportunity, game composition, financial responses and historical context stay in analytical evidence. The accepted loss and significant-win rules, ten-round scope, deposit reset, observed bonus-credit semantics, endpoint selection, exact money arithmetic and common boundaries govern the comparison. The supplementary within-session bonus-credit stake response uses the same-block deposit comparison scope. [Feature and coverage dictionary](../data/processed/session_common/f1-game-aware-v1/.current/feature_dictionary.json)

## Adjacent stakes

The run reconciled 697,402 source events, 693,343 eligible rounds, 3,231 gaming blocks, 2,083 sessions including 19 financial-only sessions, and 1,807 eligible links. It matched 690,112 within-block adjacent pairs and 4,792 switches in 1,009 sessions and 220 accounts. Block starts supplied 3,231 rounds without a predecessor. Both stake axes were available on all compatible pairs in this pilot. [Comparison](../data/processed/session_common/f1-game-aware-v1/.current/comparison.json)

| Funding and observed pair | Pairs | Increases | Decreases | Changes by event | Changes by equal account |
| --- | ---: | ---: | ---: | ---: | ---: |
| REAL same game | 418,793 | 5,753 | 5,529 | 2.69% | 2.63% |
| REAL different game | 3,107 | 1,099 | 1,217 | 74.54% | 74.14% |
| BONUS same game | 266,485 | 2,586 | 2,347 | 1.85% | 2.42% |
| BONUS different game | 1,685 | 482 | 698 | 70.03% | 73.81% |
| MIXED same game | 42 | 1 | 2 | 7.14% | 2.42% |
| MIXED different game | 0 | 0 | 0 | Unavailable | Unavailable |

| Funding and rule | Both axes | Increase | Decrease | EUR only | Relative only | Neither |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| REAL primary | 741 | 381 | 360 | 123 | 873 | 1,370 |
| BONUS primary | 202 | 101 | 101 | 28 | 634 | 821 |
| REAL sensitivity | 1,483 | 731 | 752 | 69 | 553 | 1,002 |
| BONUS sensitivity | 560 | 236 | 324 | 18 | 491 | 616 |

The 943 primary and 2,043 sensitivity passes agree with the accepted analysis. Among all switches, 3,496 changed stake. Of those, 2,553 changed without meeting both primary axes, and 1,453 changed without meeting both sensitivity axes. Each weighted rate above uses its own observed opportunities. The earlier experiment supplies an additional comparison within matched account and prior-stake strata. [Accepted game-aware comparison](game_aware_stake_change_report.md)

## Loss and significant-win responses

Each complete following window contains ten rounds. A partial window in this table has positive follow-up. The paired windows also require ten preceding rounds. Shared-game matching restores some comparison coverage relative to an uninterrupted pre/post window while targeting the games present on both sides. All matched windows in this pilot had a positive weighted baseline. [Response coverage and paired differences](../data/processed/session_common/f1-game-aware-v1/.current/comparison.json)

| Trigger and funding | Original complete / partial / zero | Strict complete / partial / zero | Paired windows original / strict / matched | Matched vs. unrestricted opposite signs |
| --- | ---: | ---: | ---: | ---: |
| Loss REAL | 363,839 / 8,540 / 1,189 | 340,389 / 29,278 / 3,901 | 355,616 / 313,467 / 350,930 | 2,370 |
| Loss BONUS | 223,376 / 10,656 / 1,374 | 210,760 / 21,781 / 2,865 | 213,216 / 191,066 / 210,712 | 928 |
| Loss MIXED | 0 / 38 / 401 | 0 / 38 / 401 | 0 / 0 / 0 | 0 |
| Significant win REAL | 7,053 / 40 / 18 | 6,748 / 231 / 132 | 6,889 / 6,246 / 6,759 | 43 |
| Significant win BONUS | 4,495 / 48 / 29 | 4,316 / 176 / 80 | 4,283 / 3,921 / 4,207 | 15 |
| Significant win MIXED | 0 / 0 / 7 | 0 / 0 / 7 | 0 / 0 / 0 | 0 |

On the same 350,930 REAL loss paired windows, the event-weighted mean relative change was +13.45% unrestricted and +11.07% after matching. The BONUS loss comparison was +7.63% and +6.24%. The significant-win comparison was +14.08% and +11.61% in REAL and +30.69% and +25.09% in BONUS. Comparing each strict following window to the original follow-up for the same trigger yielded 907 opposite signs on loss triggers and six on significant-win triggers. The evidence includes monetary and relative matched-population means, absolute-magnitude differences, counts of windows with no shared games, and separate composition and coverage distributions. The windows overlap, so these are descriptive counts and averages.

## Financial associations

Source-order matching reproduced the original association counts and subsequent gaming opportunities. Separate endpoint coverage shows the cost of requiring a comparable stake pair. Cross-session follow-up can occur in a different funding category, where the original comparison leaves a stake change unavailable. Financial-only destinations remain eligible for the associations. [Financial panels](../data/processed/session_common/f1-game-aware-v1/.current/comparison.json)

| Scope and event | Original and candidate associations | Subsequent compatible gaming | Comparable stake endpoints | Same game | Different game | Primary / sensitivity |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Within deposit | 648 | 647 | 593 | 290 | 303 | 71 / 193 |
| Within bonus credit | 453 | 452 | 396 | 351 | 45 | 7 / 22 |
| Adjacent link deposit | 443 | 430 | 309 | 65 | 244 | 39 / 142 |
| Adjacent link bonus credit | 689 | 689 | 332 | 56 | 276 | 35 / 131 |

The game-specific panels describe partitions of the original endpoints. For example, REAL within-session deposit relative changes had event-weighted means of +20.66 across all 593 pairs, +21.96 within the same game and +19.41 across games, in units of the origin stake. These means are sensitive to small origin stakes and composition. The reports retain underlying counts, both signed scales and thresholds by direction. Endpoint differences across sessions provide no observed switch count in the gap.

## Adjacent-session game composition

Overlap coverage and sign comparisons vary by funding. The sign check uses the exact unrestricted and controlled changes on links with shared games. Identical signs include pairs of exact zeros. Differences where one estimate is zero account for the remainder after sign agreement and opposite signs. Relative and monetary magnitude distributions use paired visible measurements. [Composition panels](../data/processed/session_common/f1-game-aware-v1/.current/comparison.json)

| Funding | Both endpoints with play | With shared games | No shared games | Median Jaccard, both endpoints | Same sign / opposite signs |
| --- | ---: | ---: | ---: | ---: | ---: |
| REAL | 644 | 331 across 88 accounts | 313 | 0.037 | 247 / 53 |
| BONUS | 827 | 265 across 103 accounts | 562 | 0 | 211 / 26 |
| MIXED | 86 | 12 across 11 accounts | 74 | 0 | 12 / 0 |

The median unrestricted-minus-controlled monetary change is EUR 0 in all three observed shared-game strata. The REAL interquartile range is −EUR 0.127 to +EUR 0.084 and the BONUS range is −EUR 0.007 to +EUR 0.023. The report includes endpoint round coverage and distributions weighted by link or account. Absence from the origin session defines a destination-only game. The fixed-origin weighting conditions on shared games and may omit substantial fractions of exposure at either end.

## Historical context and persistence

Of 4,792 adjacent switches, 1,180 had 20 prior stakes in the same account, destination game and funding. There were 3,146 first observed game visits. Among switches with a reference, 753 entered within the historical IQR and 179 exceeded prior P95. Of the 943 primary passes, 151 were within the prior IQR and 81 exceeded prior P95. Complete five- and ten-round destination runs were available for 4,082 and 3,765 switches, including 1,050 and 984 with a frozen reference. The historical ledger contains 5,660 records, including 868 cross-game opportunities attached to the two financial scopes. Same source indices can recur for distinct observed credits. No output contains raw game IDs. [Historical evidence manifest](../data/processed/session_common/f1-game-aware-v1/.current/historical_context.json) · [Aggregate historical and persistence results](../data/processed/session_common/f1-game-aware-v1/.current/comparison.json)

## Feature readiness and interpretation

| Matrix and component | Predictors | Available cells | Null cells | Exact zeros | Constant columns | All-null columns |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| State control | 156 | 201,263 | 123,685 | 148,948 | 20 | 13 |
| State supplement | 21 | 10,831 | 32,912 | 4,918 | 0 | 6 |
| State candidate | 177 | 212,094 | 156,597 | 153,866 | 20 | 19 |
| Transition control | 213 | 164,112 | 220,779 | 115,394 | 29 | 31 |
| Transition supplement | 27 | 8,951 | 39,838 | 3,963 | 1 | 6 |
| Transition candidate | 240 | 173,063 | 260,617 | 119,357 | 30 | 37 |

The 21 state additions are measured in 24.8% of their cells and the 27 transition additions in 18.3%. All six new all-null columns in each matrix are MIXED. The exploratory overlap screen uses jointly finite rows, a minimum of 30 pairs, absolute Pearson at least 0.98 or at least 99% exact equality. It flagged no new-to-new pair, one new-to-original pair and no new-to-F0 pair. The flagged BONUS win pre/post comparison paired 675 state rows and had Pearson 0.992. This screen describes the supplied pilot. [Readiness](../data/processed/session_common/f1-game-aware-v1/.current/readiness.json)

The candidate adds descriptive context where a recorded stake change and its composition-controlled counterpart differ in scale or sign. Strict complete responses favor longer uninterrupted runs. Matched responses favor comparable games, and historical evidence favors repeated visits. MIXED coverage is limited. Recorded game switches, fixed weights and nominal EUR comparisons provide no evidence about game limits, intent, causal effects or clinical harm. Owner review remains open on sparse predictor treatment, the role of the highly correlated BONUS response, reference or weighting alternatives, and final representation selection. The owner authorized the bounded [Behavioral Markers and Thresholds Phase A](behavioral_marker_design.md). Phase B requires separate authorization. AUD-01, AUD-02 and AUD-11 remain open.

## Resources and verification

The deterministic ten-account profile processed 41,881 rounds in 2.47 seconds and peaked at 335 MiB RSS. The corrected full run completed in 29.88 seconds at 598 MiB peak RSS, within the suggested ten minutes and 2 GiB. Source admission and exact response derivation accounted for 25.30 seconds. The family payloads and provenance occupy 12,645,456 bytes. The derivation checkpoint occupies 3,910,696 bytes. The first extraction completed, and a nullable adjacent predictor triggered an aggregation error before publication. The correction used the declared count fields. All five checkpoint Parquet digests matched the first extraction. [Profile](../data/processed/session_common/f1-game-aware-profile-v1/profile.json) · [Run statistics](../data/processed/session_common/f1-game-aware-v1/run_statistics.json)

The runner verified the 904 accepted maintenance paths before source reads and prior to publication. The original F1 and game-aware study manifests still match `0de6e8ec7743be1889b5b318d5b7399b9e4dce04348fcc506fab0bf9d506efaf` and `6b7d0cd4333466ca45c908833332fc0b6cf68d19af7d511ee9cb085670007f26`. The corrected family publisher verified exact common-key alignment, typed schemas, artifact digests and read-back equality. The new manifest is `783912fb54eea10ad01b31e91772de9043fd464a8fc291a6ba532269e6bf83b8`. The historical checkpoint manifest is `6ff8b81ef25507518fcb6b4145a0bd262ae31d5a9210d81099597dc4163cb443`.

The combined runtime passed the 72-check focused integration and an additional focused recovery check. The complete combined common/F4 suite passed 481 tests in 6.42 seconds. It recorded 13 fork deprecation warnings from the existing F3 v2 tests. Tests cover hand-derived exact stake and FX arithmetic, ties, source identity, response boundaries, matching, funding, financial endpoint scope, preserved associations, future-append invariance, frozen references, signed changes, checkpoint corruption, held-out protection and read-back. [Complete suite](../data/processed/session_common/f1-game-aware-v1/integration_tests.txt)

The independent audit passed with no material findings. It verified all 7,780 ordered key rows, 709,839 original predictor cells, 250,689 original coverage cells, 37,947 new signed endpoint cells and all 904 preservation paths. A scalar raw replay of six deterministic locked Training histories from both packages covered 23,092 events, 22,896 eligible rounds, 145 sessions and 136 eligible links. It independently matched 238,380 supplemental state cells, 24,552 transition cells and 29,110 historical-context cells. Seven hand-derived checks covered thresholds, sequence boundaries, shared-game arithmetic and frozen references. Full-cohort checks used the published artifacts and included coverage tallies, readiness distributions and correlation denominators. [Independent evidence](../reports/session_foundation/f1_game_aware_independent_verification.json) · [Replay source](../audit/f1_game_aware_oracle.py)

## Reproduction

Use the documented combined environment and centralized launcher with a new restricted output directory. The independent audit command verifies the published candidate and writes aggregate evidence to a fresh path. [Pilot commands](../README.md#experimental-game-aware-f1)

```bash
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  "$f4_python" -m gambling_research.runtime audit.f1_game_aware_oracle \
  --out /tmp/f1-game-aware-independent-replay.json
```

## Files relative to the starting checkpoint

| Group | Status | Paths |
| --- | --- | --- |
| Source code | Created | `audit/f1_game_aware_analysis.py`, `audit/f1_game_aware_pilot.py`, `src/gambling_research/features/f1_game_history.py`, `src/gambling_research/features/f1_game_links.py`, `src/gambling_research/features/f1_game_pairs.py`, `src/gambling_research/features/f1_game_readiness.py`, `src/gambling_research/features/f1_game_responses.py` |
| Tests | Created | `tests/test_f1_game_aware_pilot.py`, `tests/test_f1_game_history.py`, `tests/test_f1_game_links.py`, `tests/test_f1_game_pairs.py`, `tests/test_f1_game_responses.py` |
| Configuration | None | Existing behavior, admission, fixed FX and dependency configuration were reused. |
| Documentation | Created | `docs/f1_game_aware_contract.md`, `docs/f1_game_aware_impact_inventory.json`, `docs/f1_game_aware_implementation_report.md` |
| Documentation | Modified | `README.md`, `README_AGENTS.md`, `docs/research_status.md`, `docs/research_decisions.md` |
| Independent audit evidence | Created | `audit/f1_game_aware_oracle.py`, `reports/session_foundation/f1_game_aware_independent_verification.json` |
| Generated artifacts | Created | `data/processed/session_common/f1-game-aware-profile-v1/profile.json` |
| Generated artifacts | Created | Under `data/processed/session_common/f1-game-aware-v1/` `run_statistics.json`, `integration_tests.txt`, `.current`, and `.generations/b7a4e2d2f58d4852a4a7bca386f1dc66/` with `comparison.json`, `feature_dictionary.json`, `historical_context.json`, `original_to_candidate.json`, `provenance.json`, `provenance.sha256`, `readiness.json`, `state_coverage.parquet`, `states.parquet`, `transition_coverage.parquet`, `transitions.parquet` |
| Generated artifacts | Created | Under both `data/processed/session_common/f1-game-aware-prepublication-v1/checkpoint/` and `data/processed/session_common/f1-game-aware-v1/checkpoint/` `historical_context.parquet`, `manifest.json`, `state_coverage.parquet`, `states.parquet`, `transition_coverage.parquet`, `transitions.parquet` |
| Deletions | None | |
