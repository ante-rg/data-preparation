# Behavioral markers and thresholds · Phase A evidence

Phase A uses the accepted 240-account Training pilot. Its linked evidence covers 697,402 recorded events, 693,343 eligible rounds, 2,083 activity sessions, 3,231 blocks, 1,807 eligible adjacent links and 19 financial-only sessions. Discovery has 192 accounts, 1,733 sessions and 1,510 links. Application has 48 accounts, 350 sessions and 297 links. Application is previously explored Training data. Transfer here describes the behavior of frozen rules within that panel. [Design](behavioral_marker_design.md)

## Calibration and transfer

Ten deterministic 154-account subsets reuse the accepted discovery sampler, with package and account-size-band quotas. Each population candidate is fit on full discovery, then refit in each subset for stability. F3 vocabularies and F4 models remain frozen. Each replicate reports its calibration support, threshold, refitted-rule prevalence on its subsample and on full discovery, and coverage under the full-discovery rule. All application counts use the persisted full-discovery candidate. The registry includes evaluability, positive and negative prevalence among evaluable rows, equal-account positive prevalence, tie counts and positive, negative and unresolved account support.

Observation-weighted quantiles interpolate adjacent ordered finite values at position `(n−1)p`. Equal-account quantiles use the first ordered value whose cumulative mass reaches `p`, with one unit of weight per contributing account split equally among its observations in that slice. The cumulative comparison is exact. The tables record P1, P5, P10, P25, P50, P75, P90, P95 and P99 for all finite, nonzero, positive and negative slices. Signed candidate rules use their declared tail. The selected slice fits the cutoff and the frozen comparison applies to all eligible rows, including observed zeros. Inclusive upper-tail zero is withheld so the candidate cannot classify observed zero as elevated. Lower-tail zero is meaningful for disjoint game sets.

Fewer than ten contributing discovery accounts, fewer than eight usable replicates, fewer than two distinct calibration values or a full-discovery refit prevalence range above ten percentage points flag a candidate for review. These are exploratory evidence screens. An all-null or small discovery denominator can change the proposed disposition in the owner cards while the dictionary retains the definition-level disposition.

The fixed duration, round-rate and typical-stake grids use round-number values in their recorded units to show how readily interpretable bands affect counts. The EUR 1/5/10 grid measures the level of a typical funded round stake. Response means and game-controlled session comparisons use their own relative bands and valid denominators. Direct cross-game pairs retain their established exact joint rule.

## Selected sensitivity results

| Candidate | Discovery weighting and stability | Frozen transfer |
| --- | --- | --- |
| F0 P90 recorded session duration | Observation 5,537.8 s, subset range 5,195.0–5,588.9 s. Equal account 5,869 s, subset range 5,575–5,823 s. | Strict observation-weighted rule flagged 174/1,733 discovery and 39/350 application sessions. Equal-account weighting flagged 156/1,733 and 35/350. |
| F1 REAL P90 observed loss streak | Equal account 56 rounds, subset range 52–57. Eleven discovery rows and two application rows were exactly at 56. | Strict gave 74 discovery and 24 application positives. Inclusive gave 85 and 26 on the same denominators. |
| F2-A2 REAL normalized stake-change step rate | Observation P90 0.1507 and equal-account P90 0.1139. The equal-account subset range was 0.1079–0.1404. | The strict equal-account threshold gave 87/581 discovery and 48/142 application positives. The application equal-account P90 was 0.2241. The fixed 0.75 candidate gave zero discovery and five application positives. |
| F1 REAL shared-game eligibility | The eligible links contained 256 shared-game, 266 disjoint, 464 one-endpoint and 524 neither-endpoint cases. At the 80% shared-round floor, controlled change coverage fell from 256 to 65. | Application contained 75 shared-game, 47 disjoint, 99 one-endpoint and 76 neither-endpoint cases. Controlled change coverage fell from 75 to 31. |
| F0 personal duration, absolute deviation | Minimums of 5, 10 and 20 earlier sessions yielded 961, 588 and 286 evaluable sessions from 103, 48 and 20 accounts. | Application evaluability fell from 165 sessions and 24 accounts to 71 and 13, then 12 and 2. |
| F4-A2 state 2 occupancy | The 0.75 rule gave 516/1,540 positives at the model minimum. With at least 50 modeled rounds and half the eligible rounds modeled, it gave 389/1,193. | Application fell from 148/316 positives to 109/234 with the stronger support condition. |

Other evaluated support grids cover minimum eligible rounds, adjacent comparable stake pairs, complete response windows, F2 contributing runs, F3 structural starts and F4 modeled edges. The five-pair REAL cross-game primary increase remained evaluable in 145 discovery and 46 application sessions, versus 476 and 114 at the structural minimum. The higher F3 structural-start requirement deliberately restricts both positive and negative evaluations and is separate from the published base presence rule. Sparse MIXED scopes keep funding-specific denominators and nulls. The selected F2 MIXED descriptors are all-null. F4 funding-pure sensitivity uses only sessions whose eligible rounds all share the specified funding. The broader F4 results use the accepted publication aggregate and retain its funding diagnostics.

## Co-occurrence and redundancy

The pair file compares one reporting rule per executable definition on matching observation keys and context. For fixed-band definitions it uses the first declared rule, and for other calibrated definitions it uses strict equal-account P90 for the upper tail or P10 for the lower tail. Discovery and application use the same reference rule. Every pair reports jointly evaluable rows, co-occurrence counts, positive-set Jaccard, agreement and phi when the marginals allow it. Matching coverage and equal values on this panel are reported separately from known numerical equivalence of the four F3 sensitivity pairs. Signed endpoint differences and same-motif appearance/disappearance are checked for mathematical exclusivity. A within-session existential increase and decrease can coexist.

For example, F1 BONUS significant-win presence and F3-B1's BONUS loss-then-tenfold-win motif have 616 joint discovery positives across 1,053 jointly evaluable sessions, with Jaccard 0.973. Application has 99 joint positives across 191 jointly evaluable sessions, with Jaccard 0.961. The motif adds a preceding token and different opportunity requirements. The overlap screen records support counts for owner review and leaves marker selection open.

## Run and verification

Use the combined runtime and the [README reproduction commands](../README.md#behavioral-marker-phase-a). The read-only profile took 3.30 seconds and peaked at 987,620 KiB. Authentication checked every published family, feature dictionary, common key alignment, FX, the locked roster and split, frozen vocabularies, successful models and the accepted game-aware F1 history. Calibration and scoring use published measurements and keep row evaluations in memory. The discovery freeze and aggregate bundle record input and source fingerprints. A run interrupted after the freeze can resume against that same directory and matching source and input bytes.

The corrected run contains 621 definitions, 606 executable definitions, 6,056 rule variants and 54,616 pair comparisons. It took 37.86 seconds at 1,602,044 KiB peak RSS. Its aggregate payloads total about 177 MB. The read-back and preservation checks covered 922 paths. [Aggregate manifest](../data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/aggregate/manifest.json) · [Research checkpoint](research_status.md#behavioral-markers-and-thresholds-phase-a)

| Evidence | Location in the reviewed run |
| --- | --- |
| Persisted discovery rules and evaluability hashes | [Freeze](../data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/frozen_candidates.json) |
| Versioned definitions and source mappings | [Marker dictionary](../data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/aggregate/marker_dictionary.json) |
| Candidate rules, 192/48 evidence and subset stability | [Threshold registry](../data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/aggregate/threshold_registry.json) |
| Descriptor slices, null conditions and support | [Coverage and distributions](../data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/aggregate/coverage_distributions.json) |
| Joint support, overlap and redundancy | [Co-occurrence](../data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/aggregate/cooccurrence.jsonl) · [Overlap screen](../data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/aggregate/redundancy_screen.json) |
| Proposed dispositions and concrete decisions | [Decision cards](../data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/aggregate/decision_cards.json) · [Owner report](behavioral_marker_owner_decisions.md) |

The combined-runtime regression passed **508 tests**, including 27 focused Phase A cases. The test log records 13 existing F3 v2 fork deprecation warnings. [Regression log](../reports/session_foundation/behavioral_marker_phase_a_regression.txt)

The independent oracle reconstructed all 606 executable definitions from accepted evidence. It checked the two partition structures for each descriptor, all 6,056 frozen rules and their transfer counts, 36,144 quantiles, and 50,200 stability replicates. It checked all 54,616 pair rows for arithmetic consistency and independently recomputed 300 partition-level pair results from reconstructed markers. It also verified 214 exclusivity partition cases and two append-invariance cases. The source check covered all 24 publications, 170 family payload hashes and 186,720 ordered observation keys. The audit checked all 621 decision cards and 333 local links at review. It ran in 43.72 seconds at 425,520 KiB peak RSS. [Independent verification](../reports/session_foundation/behavioral_marker_phase_a_independent_verification.json)

The audit identified one minor traceability omission. The cross-game five-pair sensitivity uses the total unavailable counter in its support check. The dictionary source list names the direction-specific counter used to evaluate negatives. The design supplies the additional total counter and exact formula. [Five-pair support definition](behavioral_marker_design.md#three-valued-evidence)

To reproduce the independent checks, use the combined runtime and a fresh report path.

```bash
reviewed_marker_run=data/processed/session_common/behavioral-markers-phase-a-reviewed-v1
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  "$f4_python" -m gambling_research.runtime audit.behavioral_marker_phase_a_oracle \
  --aggregate "$reviewed_marker_run/aggregate" --out /tmp/ante-phase-a-independent-replay.json
```

## Documentation synchronization

| Review item | Result |
| --- | --- |
| Entry points, environment and commands | Added the Phase A profile and analysis command in the existing combined runtime. Reviewed common and family readers and historical commands against their existing scopes. |
| Component responsibilities and shared data flow | Added the published-evidence readers, separate marker families, historical scope, freeze and aggregate evidence to the agent guide. |
| Representation tables, predictor counts and keys | Updated game-aware F1 acceptance. Reconciled the existing counts and exact ordered keys against the 24 authenticated publications. The Phase A dictionary and candidates have their own version. |
| Dependency and artifact readers | Existing common, FX, split, F2 cache, F3 frozen vocabularies, F4 transform/model and F1 history bindings remain consistent. Added Phase A aggregate artifact paths and the frozen rule checkpoint. |
| Implementation, verification, acceptance and research constraints | Recorded game-aware F1 acceptance and Phase A authorization in decisions and status. Reviewed the separate unresolved prospective audit gates. |
| Roadmap and Comparative Evaluation | Recorded the separate Phase B authorization and future release cleanup. Preserved all five standalone primary comparisons, with combined sets supplementary. |
| Historical component report | Updated game-aware F1 acceptance and the newer Phase A authorization in its implementation report. Its accepted publication remains byte-identical. |

## Complete assignment file inventory

| Group | Status | Paths |
| --- | --- | --- |
| Source code | Created | `audit/behavioral_marker_phase_a.py`, `audit/marker_phase_a_inputs.py`, `audit/marker_phase_a_stats.py`, `audit/marker_candidates_f01.py`, `audit/marker_candidates_f234.py` |
| Tests | Created | `tests/test_behavioral_marker_phase_a.py`, `tests/test_marker_candidates_f01.py`, `tests/test_marker_candidates_f234.py` |
| Configuration | None | Existing combined environment, FX and dependency pins reused. |
| Documentation | Created | `docs/behavioral_marker_design.md`, `docs/behavioral_marker_threshold_analysis.md`, `docs/behavioral_marker_owner_decisions.md` |
| Documentation | Modified | `README.md`, `README_AGENTS.md`, `docs/research_status.md`, `docs/research_decisions.md`, `docs/f1_game_aware_implementation_report.md` |
| Independent audit | Created | `audit/behavioral_marker_phase_a_oracle.py`, `reports/session_foundation/behavioral_marker_phase_a_independent_verification.json` |
| Regression evidence | Created | `reports/session_foundation/behavioral_marker_phase_a_regression.txt` |
| Generated artifacts | Created | Both ignored run directories `data/processed/session_common/behavioral-markers-phase-a-v1/` and `data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/` contain `.publication.lock`, `frozen_candidates.json` and `aggregate/` with `manifest.json`, `marker_dictionary.json`, `threshold_registry.json`, `coverage_distributions.json`, `cooccurrence.jsonl`, `redundancy_screen.json` and `decision_cards.json`. The first is the preserved initial review snapshot. |
| Ignored scratch | Created | `audit/__pycache__/marker_candidates_f01.cpython-312.pyc`, `audit/__pycache__/marker_candidates_f234.cpython-314.pyc`, `audit/__pycache__/marker_phase_a_inputs.cpython-312.pyc` and the temporary starting status capture `/tmp/ante-marker-phase-a-start-status`. |
| Deletions | None | |
