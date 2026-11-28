# Population execution and release record

The owner accepted the complete Training candidate and authorized frozen application to 1,500 Validation and 1,500 Internal Test accounts. The final verified release covers all 10,000 locked accounts under the same Training freeze. [Approved portfolio](population_representation_plan.json) · [Final publication](#final-frozen-publication)

## Execution order

1. Authenticate the split, provider-v4 lock, FX, topology, runtime and source inventory. Freeze the ordered Training roster and exact plan before any history opens.
2. Prepare common and account-local numerical evidence, verifying admission, ordered keys, all shard memberships and cross-shard uniqueness.
3. Publish F0, both logical F1 representations with source control proof, and six F2 variants from the scope's shared cache. Publish history separately.
4. Discover F3 motifs globally over Training using account support and the approved stability subsamples. Freeze named motif identities and both sensitivity pairs independently unless exact scope-specific equivalence is verified and approved.
5. Execute F4's full three grouped-fold selection at K=1–4 with the approved whole-sequence fitting cap, same-K GMM comparison and stability gates. Freeze actual K, state order, monetary references and transform only for supported variants.
6. Apply the frozen F3/F4 artifacts to the complete Training grid. Calibrate applicable marker descriptor slices, apply the support and stability screens, and review sparse and unresolved learned bindings before finalizing the registry.
7. Verify a candidate Training publication with independent sample reconstruction and scoped role segregation. Obtain explicit freeze approval before any locked holdout application.
8. Authenticate and apply the approved freeze to each locked holdout. Verify the resulting partition releases and publish the final index after all 10,000 accounts reconcile.

The `full-training` scope uses the exact locked Training membership. Its order starts with P960 and then appends the rest of Training in research-key order. The holdout scopes use research-key order within each partition. Their reader grants bind the original approved freeze bytes. Historical P480 and P960 measurements are documented in the [profiling report](../artifacts/docs/population_profiling_report.md).

## Terminal execution and recovery

**Historical replay and continuation for the data owner.** The commands below record the original Training preparation, continuation and frozen publication. They require the matching source snapshot, authenticated runtime and original path bindings. The ML Engineer delivery intentionally excludes raw histories, private identity and split-lock material, historical extraction checkpoints, and owner-only audit logs and row-level verification evidence. Links into `data/archive/` throughout this record require owner access. For checkpoint-based replay, restore the retained inputs in the private workspace. For reading and verifying the published datasets, follow the [ML Engineer handoff](ml_engineer_handoff.md). [Historical replay workflow](population_workflows.md#historical-replay-and-continuation)

```bash
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
population_python="${population_python:-.venv-population/bin/python}"
population_logs=data/processed/population/training-logs
mkdir -p "$population_logs"
population() {
  "$population_python" -m gambling_research.runtime gambling_research.population "$@"
}
population plan --scope full-training --config config/population_training.toml \
  > "$population_logs/training-plan.json"
population_plan=$("$population_python" -c \
  'import json,sys; print(json.load(open(sys.argv[1]))["sha256"])' "$population_logs/training-plan.json")
population_state=data/processed/population/full-training/$population_plan
population run --scope full-training --stage training --config config/population_training.toml \
  --plan-sha256 "$population_plan" >> "$population_logs/training.log" 2>&1
```

The first invocation completed common preparation, exact F4 sampling coverage, F3 discovery and sensitivity checks, and base numerical shards. It wrote `training-preliminary.json` with status `f4_coverage_review_required`. The initial 200,000-emission result remains at `f4-coverage/coverage.json`. The owner subsequently accepted the completed base checkpoints and the 3M review. Resume the accepted generation with the following command.

```bash
population_plan=cfaafea0d38b3258984974455b4bd0a76cad5a8c97179fbb0f532ba80735b77d
population_review=c000b6476c11acb293556ab76d722929d077299cc906714ca960e181f1386a05
population_state=data/processed/population/full-training/$population_plan
population finalize-training --plan-sha256 "$population_plan" --review-sha256 "$population_review" \
  >> "$population_logs/f4-training-final.log" 2>&1
```

For progress, inspect `tail -n 12 "$population_logs/f4-training-final.log"` and the `resource-*.json` journals in `data/processed/population/full-training`. Exit status 75 indicates a resource stop. The corresponding journal names the limit. Reissue the same `finalize-training` command after interruption. It authenticates and reuses the accepted Common and F0–F3 checkpoints, pins the approved F4 review and fitting code, and resumes compatible fit, scoring and calibration checkpoints.

On successful Training candidate generation, `training-summary.json` records results and the `release-receipt.json` records the manifest SHA-256. `restricted-release` contains the reader-ready matrices, dictionaries, marker and coverage layers, historical context, and frozen dependencies. Recorded outcomes remain in the separate restricted common shards. Verify against the returned manifest digest and run the bounded independent audit before requesting the freeze approval.

```bash
population_manifest=$("$population_python" -c \
  'import json,sys; print(json.load(open(sys.argv[1]))["release_sha256"])' "$population_state/release-receipt.json")
population verify --scope full-training --plan-sha256 "$population_plan" \
  --manifest-sha256 "$population_manifest"
"$population_python" audit/full_training_verification.py --candidate --plan-sha256 "$population_plan"
```

Use these commands to resume frozen application or recheck the final index. The application command reuses compatible completed partition checkpoints. The verification command activates the index after validation of both published partitions and the Training reference.

```bash
population_freeze=fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a
population apply-freeze --freeze-sha256 "$population_freeze" \
  >> "$population_logs/frozen-application.log" 2>&1
"$population_python" -m gambling_research.runtime audit.frozen_dataset_verification \
  >> "$population_logs/final-frozen-verification.log" 2>&1
```

## Training checkpoint and F4 sampling review

Common preparation and base numerical extraction completed on the 7,000 locked Training accounts across 438 shards. Common contains 19,765,999 source events, 19,633,750 eligible rounds, 64,432 session states and 56,498 eligible links. The run reused 1,568 authenticated account checkpoints and completed the remaining 5,432. F0, game-aware F1, six F2 variants and all seven F3 variants have scored base checkpoints. The separately calculated original F1 control is retained as account evidence for exact projection at publication.

All seven F3 vocabularies contain 100 motifs each. B2 and B4 each match their corresponding sensitivity's ordered vocabulary, scores and coverage on all Training shards. The token comparison found 39,078 changed tokens among 19,697,842 retained tokens. The selected motifs use none of the affected directional stake modifiers. The candidate writer uses exact projections for these two sensitivity pairs after checking the control tables.

| F4 variant | Fold account retention | Final contributing accounts retained | Final emissions retained |
| --- | ---: | ---: | ---: |
| A1 | 10.8–12.3% | 544 / 6,996 (7.8%) | 200,000 / 19,501,942 (1.03%) |
| A2 | 11.0–12.3% | 544 / 7,000 (7.8%) | 200,000 / 19,507,204 (1.03%) |
| B2 | 25.8–26.8% | 1,193 / 7,000 (17.0%) | 200,000 / 19,303,856 (1.04%) |

The cap retained exactly one fragment per retained account in every fit partition. The final A1 sample lost available IDR and TRY coverage. Under A2, IDR, KZT, TRY and UAH had available emissions and zero retained accounts. B2 lost available KZT coverage. The policy therefore produces substantially different contributing account coverage between F4 variants. A1 already lacks sufficient native reference support for KZT and UAH before sampling.

At this initial checkpoint, the owner requested review before fitting. The subsequent shared cap review compared 1M–4M emissions under the same whole-fragment sampler. [Shared F4 cap review](#shared-f4-cap-review)

| Evidence | Location |
| --- | --- |
| Pinned Training plan | [training-plan.json](../data/archive/processed/population/training-logs/training-plan.json) |
| Training checkpoint and F3 results | [training-preliminary.json](../data/archive/processed/population/full-training/cfaafea0d38b3258984974455b4bd0a76cad5a8c97179fbb0f532ba80735b77d/training-preliminary.json) |
| Exact F4 coverage | [coverage.json](../data/archive/processed/population/full-training/cfaafea0d38b3258984974455b4bd0a76cad5a8c97179fbb0f532ba80735b77d/f4-coverage/coverage.json) |
| Independent artifact checks | [independent-verification.json](../data/archive/processed/population/training-logs/independent-verification.json) |
| Pinned runtime regression | [regression-pinned.log](../data/archive/processed/population/training-logs/regression-pinned.log) |

The regression passed 566 tests with 13 existing fork warnings. Independent checks reconciled all split memberships and all 12 fitting coverage summaries, counted source events from three Training CSV histories, checked 90 sampled matrix key tables and 24 F3 sensitivity tables, and verified 700 selected motif entries against the Training support masks. Generated Training evidence remains in owner-only storage.

## Shared F4 cap review

The owner accepted the Common and F0–F3 checkpoints, including both exact F3 sensitivity projections. The structural review authenticated the existing prepared Training emissions through the accepted Common shard manifests and reproduced the 200,000-emission sample identities and counts in every fit partition. All 48 cap-by-fit summaries reconciled. The review took 8.2 minutes on one CPU and peaked at 0.78 GiB RSS. [Exact selection and coverage evidence](../data/archive/processed/population/training-logs/f4-cap-review.json)

| Shared cap | Lowest pooled account coverage by variant | Lowest fold | Lowest final fit | Fits covering every available currency | Fits covering every available funding category |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1M | 55.73% | 62.03% | 40.90% | 8 of 12 | 0 of 12 |
| 2M | 94.20% | 100% | 82.61% | 12 of 12 | 0 of 12 |
| 3M | 100% | 100% | 100% | 12 of 12 | 0 of 12 |
| 4M | 100% | 100% | 100% | 12 of 12 | 2 of 12 |

Pooled coverage sums retained and available contributing account counts across three folds and the final fit within each variant. At 3M, every contributing account and available currency is represented in each fit. A1 contributes 6,996 accounts in the final fit because four accounts lack supported native references. REAL and BONUS are represented in all fits at every cap. At 3M, MIXED contributes zero fitting emissions. The final fit had 78 available MIXED emissions across 11 fragments for A1 and A2, and 60 across eight fragments for B2. At 4M, only two B2 folds retain any MIXED emissions, five each. Every final fit still omits MIXED. Currency presence is evaluated across funding categories. In fold 3, the available TRY × REAL cell has zero retained fragments at both 3M and 4M for all variants.

The owner approved the 3M shared cap with zero MIXED fitting support, the native currency limitations and the missing TRY × REAL fold 3 cell. Inference on unsupported funding scopes remains unvalidated. The F4 worker has an approved 4 GiB RSS ceiling subject to the host reservation and an 8-hour cumulative CPU ceiling.

At 3M, the `float64` emission matrix is about 69 MiB. At K=4, a temporary `N × K × 3` density array is about 275 MiB. The production run used the approved 4 GiB worker ceiling and reused accepted Common and F0–F3 checkpoints under their original plan identity. [Measured resources](#measured-production-resources)

To reproduce the coverage review with the shell variables from [terminal execution](#terminal-execution-and-recovery), run the following command against the accepted plan digest.

```bash
"$population_python" -m gambling_research.runtime audit.f4_training_cap_review \
  --plan-sha256 "$population_plan" >> "$population_logs/f4-cap-review.log" 2>&1
```

## Training candidate freeze review

The candidate publishes all 19 approved numerical representations across 38 state and transition feature views. The run reused the accepted Common and F0–F3 shards. The candidate exposes the exact original F1 projection and both exact F3 sensitivity projections. The publication has 167 logical views on 15 grids. Coverage, markers and historical context have separate views, and recorded outcomes remain in restricted Common storage. All seven F3 vocabularies contain 100 motifs and retain their original Training discovery evidence.

| F4 representation | Selected HMM states | Paired held-fold gain over matched GMM, nats per modeled round | Final contributing accounts | Final retained emissions |
| --- | ---: | ---: | ---: | ---: |
| A1 | 2 | 0.333 | 6,996 | 2,999,996 |
| A2 | 2 | 0.359 | 7,000 | 2,999,997 |
| B2 | 2 | 0.380 | 7,000 | 2,999,999 |

All three selections passed the approved scientific gates and final refit checks. Fit samples matched the approved structural identities in each of the nine grouped folds and all three final fits. Zero MIXED fitting support, F4-A1's unsupported native currency references and the absent TRY × REAL cell in fold 3 are carried in the published F4 coverage dependency. Unsupported funding scopes remain unvalidated. These are retrospective model comparisons within locked Training.

Training-only equal-account calibration produced 56 usable thresholds with no screen failures or zero thresholds. The candidate publishes 234 marker columns. The Training summary records 18 unresolved pilot model-state marker bindings and 48 entries that lack a numerical source within the approved portfolio. These entries remain unscored.

Candidate publication verified all physical views and projections on read-back. The bounded independent artifact check authenticated the 17 published dependencies, the nine fit folds, the approved final samples, the exact Training roster, the feature inventory and the marker registry binding. The final pinned regression passed 566 tests with 13 existing warnings. A temporary-file race interrupted the resource watcher. The watcher was corrected, completed fit checkpoints were reused and the interrupted attempt was charged conservatively using host process telemetry. The cumulative F4 CPU charge was 6,785 seconds and the highest recorded RSS was 2,215 MiB.

| Pinned artifact | SHA-256 |
| --- | --- |
| Candidate Training release | `9599ff6cc903817192ba27bd4b07c9b182b1f5d1d8cf20b247edf394136549cd` |
| Training freeze candidate | `fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a` |
| Approved F4 fitting coverage | `711d8fa55cab726604763d381735765a24e77e2e52ef761912ab63435e7b646f` |
| Training marker registry | `ea329687450d91cee6162a0f5b117101ee34f0781c0c30d1d2a0be835316e625` |

The owner accepted the candidate and approved the exact freeze, including its recorded coverage limitations and exclusions. AUD-01, AUD-02 and AUD-11 remain open for prospective predictive work. [Training summary](../data/archive/processed/population/full-training/cfaafea0d38b3258984974455b4bd0a76cad5a8c97179fbb0f532ba80735b77d/training-summary.json) · [Approved original freeze bytes](../data/archive/processed/population/full-training/cfaafea0d38b3258984974455b4bd0a76cad5a8c97179fbb0f532ba80735b77d/training-freeze-candidate.json) · [Candidate verification](../data/archive/processed/population/training-logs/training-candidate-verification.json)

## Final frozen publication

| Partition | Accounts | Source events | Eligible rounds | State observations | Transition observations |
| --- | ---: | ---: | ---: | ---: | ---: |
| Training | 7,000 | 19,765,999 | 19,633,750 | 64,432 | 56,498 |
| Validation | 1,500 | 4,308,792 | 4,279,851 | 13,869 | 12,155 |
| Internal Test | 1,500 | 4,444,150 | 4,414,870 | 14,260 | 12,544 |
| Total | 10,000 | 28,518,941 | 28,328,471 | 92,561 | 81,197 |

Each partition exposes 19 numerical representations and 167 logical views on 15 grids. The numerical inventory is F0 baseline, both F1 versions, six F2 variants, seven F3 variants and three F4 variants. The original F1 and both F3 sensitivity representations are exact logical projections with separate control evidence. Each partition has the same 234 published marker columns and uses the same 56 Training-calibrated thresholds. Coverage, history and recorded outcomes remain in their separate roles and locations.

Frozen application reused the original Training freeze bytes, F3 vocabularies, F4 transforms and models, and marker rules. An external approval dependency binds the original freeze to the locked holdouts. Both holdouts passed full staged and published read-back. The bounded independent verification reconciled every account and ordered state and transition key, matched schemas and dictionaries, authenticated 15 identical Training dependencies, and independently checked 72 sampled projection controls. The final runtime regression passed 567 tests with 13 existing warnings.

The 18 unresolved pilot model-state identities remain deferred. The 48 definitions without numerical sources are recorded separately as excluded research definitions. Neither set appears in scored values. The published F4 coverage dependency retains zero MIXED fitting support, native-currency reference limits and missing TRY × REAL in fold 3. Unsupported funding scopes remain unvalidated.

The final index pins all three partition manifest digests and the independent verification receipt. Its SHA-256 is `e0bfc003f7ffd98d8cbfc01b185106ceb2ff0fc3b3dee6bb0f1bb356b09f4827`. [Final dataset index](../data/processed/population/final-release/fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a/manifest.json) · [Independent verification](../data/processed/population/final-release/fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a/verification.json) · [Deferred and excluded definitions](../data/processed/population/final-release/fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a/excluded-marker-definitions.json) · [Regression](../data/archive/processed/population/training-logs/regression-frozen-dataset.log)

## Measured production resources

Training F4 used the approved 3,000,000-emission cap, 4 GiB worker ceiling and eight-hour cumulative CPU ceiling. The recorded charge was 6,785 CPU seconds including the conservative interruption charge, with 2,215 MiB recorded peak RSS. Scoring the frozen F4 models on Training took 351 wall seconds. Training marker calibration and scoring took 1,692 wall seconds. Training publication and read-back took 870 wall seconds. The historical 200,000-emission results above describe structural review and bounded profiling.

| Frozen application stage | Validation wall seconds | Internal Test wall seconds |
| --- | ---: | ---: |
| Common admission and reusable account evidence | 844 | 865 |
| Numerical derivation and frozen scoring | 666 | 694 |
| Frozen marker scoring | 196 | 198 |
| Publication and verified read-back | 184 | 181 |
| Total measured stages | 1,890 | 1,938 |

Both held partitions ran serially with one account worker and one native thread, under a 2 GiB worker ceiling, 8 GiB host reservation and 20 GiB staging free-space floor. Their highest recorded worker RSS was 827 MiB. Final release payloads occupy 5.52 GB for Training, 1.26 GB for Validation and 1.27 GB for Internal Test, totaling 8.05 GB. Account and stage checkpoints are retained separately for recovery.
