# Session-based F4 implementation and research results

26 November 2026

The experiment compares four independently fitted session representations on the accepted 240-account Training pilot. The owner accepted all twelve F3 representations. The four F3 stake-threshold sensitivities have identical frozen vocabularies and numerical payloads to their primary partners on this panel. The older full-history F4 fit remains a historical comparator. [Session F4 contract](f4_session_contract.md) · [Session F3 results](f3_session_implementation_report.md)

## Inputs and design

The accepted common generation supplies 697,402 admitted source events, 693,343 eligible rounds, 2,083 activity sessions, 3,231 gaming blocks, 19 financial-only sessions and 1,807 structurally eligible adjacent links. The fixed FX and F0–F3 fingerprints match their accepted manifests. F4 uses the exact F3 internal partition, with 192 discovery accounts and 48 application accounts, SHA-256 `ad4476dd00129c6025da9f794d23fdc63157ae62e5401f37bbc80ece862c8bec`. The 64/64/64 discovery fold assignment SHA-256 is `300007c11c25fb28435fc9b17b0d3c6049e0208df7bd3adc0818fad3472bf6c1`. [Common contract](session_common_contract.md) · [Approved decisions](research_decisions.md#approved-session-based-f4-experiment)

The emission adapter resolves accepted source references through the shared round resolver, uses the verified three-variable nonlinear transform and keeps any unscorable emission as a fragment break. Its exact native subtraction and positive-stake median safeguard rejects operands requiring more than 2,048 Decimal digits. The admitted v4 amounts fit this bound. The pooled EUR reference uses the same five-fitting-account minimum as the native reference. EUR amounts use the unrounded fixed snapshot. The conditional comparisons use full authentic model histories and intersect the evaluated rounds by their original source identities. The matched monetary refits independently estimate both monetary transformations and reuse the exact same whole-sequence fitting and validation observations within each policy.

## Discovery selection

Values below are the paired account-mean HMM gain over the matched GMM in nats per modeled round. The natural validation population is complete under each variant's fold-specific eligibility. The three successful discovery choices use two states. F4-B1's one-standard-error rule chose four states and its matched four-component GMM failed the third fold with 0.786 aligned decoded agreement against the 0.80 minimum. That candidate's paired gain minus one standard error was +0.652. The stability failure determines the inconclusive disposition under the approved rule.

| Variant | Scored accounts | Modeled rounds | K=1 | K=2 | K=3 | K=4 | Discovery disposition |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| F4-A1 | 170 | 485,132 | 0.000 | +0.319 | +0.472 | +0.524 | K=2, gain − SE +0.297 |
| F4-A2 | 192 | 553,167 | 0.000 | +0.364 | +0.524 | +0.460 | K=2, gain − SE +0.337 |
| F4-B1 | 170 | 481,220 | 0.000 | +0.321 | +0.702 | +0.673 | Inconclusive, matched K=4 GMM unstable |
| F4-B2 | 192 | 548,421 | 0.000 | +0.376 | +0.541 | +0.450 | K=2, gain − SE +0.352 |

The A1 and A2 HMM candidates with K=3 or K=4 failed the aligned decoded agreement gate in at least one fold. Both higher-state B2 HMMs also failed. The B1 three-state HMM failed that gate in fold 3. The gains include the available winners from these unstable candidates for diagnostics. The discovery bundle contains log-likelihood traces and rejection reasons for every start, held-out account and round-weighted likelihoods, BIC diagnostics, model parameters, fold support and decoded agreement. [Discovery comparison](../data/processed/session_common/f4-session-v1/discovery_comparison.json)

## Matched discovery comparisons

The table reports the difference between within-variant HMM gains on matched validation rounds, at the same K. Account weights are equal within each panel. Currency comparisons refit both models on identical sampled whole sequences. Segmentation comparisons retain the fitted policies and their genuine conditional histories. Thus the latter also reflect independently fitted parameters and fitting samples.

| Comparison | Accounts | Common rounds | K=1 | K=2 | K=3 | K=4 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| EUR minus native, game-independent | 170 | 485,132 | 0.000 | −0.001 | −0.024 | +0.304 |
| EUR minus native, game-aware | 170 | 481,220 | 0.000 | +0.040 | −0.256 | −0.235 |
| Game-aware minus game-independent, native | 170 | 481,220 | 0.000 | −0.010 | +0.222 | +0.137 |
| Game-aware minus game-independent, EUR | 192 | 548,421 | 0.000 | −0.009 | +0.011 | −0.016 |

At K=2 the shared-sequence currency refit reduces the game-independent EUR gain from +0.364 on its natural population to +0.319, close to the native gain. Under game-aware segmentation the matched gain is +0.362 for EUR and +0.321 for native, with paired difference +0.040 and standard error 0.017. On matched conditional rounds, the K=2 game-aware gain is lower by about 0.01 under both monetary policies, with standard errors of 0.018 (native) and 0.007 (EUR). Higher-state differences vary more and include unstable candidates. Raw likelihoods stay within their transformed measurement spaces. [Fold and matched evidence](../data/processed/session_common/f4-session-v1/discovery_comparison.json)

## Frozen results and coverage

F4-A1, F4-A2 and F4-B2 passed the final convergence and state-support checks. Each immutable generation has **22 predictors** across all **2,083 session rows** and 22 signed-change predictors across all **1,807 eligible links**. F4-B1 retains the diagnostic comparison and structural coverage under discovery references. Its numerical feature generation is unavailable. [Freeze summary](../data/processed/session_common/f4-session-v1/freeze_summary.json) · [Publication manifest index](../data/processed/session_common/f4-session-v1/publication_summary.json)

| Variant | Eligible modeled rounds¹ | Modeled fragments | Warm-up rounds | Short fragments / discarded rounds after warm-up | Accounts with sequences | Sessions with sequences | Links with both endpoints |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| F4-A1 | 647,246 | 2,158 | 3,023 | 865 / 431 | 223 | 1,711 | 1,331 |
| F4-A2 | 689,659 | 2,326 | 3,231 | 905 / 453 | 240 | 1,856 | 1,448 |
| F4-B1¹ | 642,029 | 5,549 | 7,214 | 1,665 / 1,457 | 223 | 1,706 | 1,324 |
| F4-B2 | 683,646 | 6,186 | 8,023 | 1,837 / 1,674 | 240 | 1,851 | 1,441 |

¹ For F4-B1, the counts show structural eligibility under discovery references. The other three rows give realized model coverage.

All four variants reconcile to 690,112 compatible round pairs and 4,792 observed game switches across 3,231 common blocks. Policy B resets at all 4,792 switches. Under EUR, these resets remove 6,013 otherwise modeled rounds, including 4,792 additional warm-ups and 1,221 additional rounds below the length minimum. Five sessions and seven adjacent links lose scoreability. The 19 financial-only sessions remain on the common index with null descriptors. All required emissions and fixed FX conversions were usable on the admitted panel wherever a reference was available. Each realized representation modeled seven MIXED rounds. The respective REAL/BONUS counts were 394,057/253,182 for A1, 421,712/267,940 for A2, and 417,871/265,768 for B2. [Structural and frozen comparison](../data/processed/session_common/f4-session-v1/application_comparison.json)

The native final fit supported BRL, CAD, EUR, PLN and USD. AUD, CHF, DKK, IDR, NOK, RUB and TRY contributed too few positive-stake account medians, excluding 42,643 rounds before warm-up. Under the EUR reference these currencies contributed 42,413 modeled rounds in A2, including 10,397 internal application rounds. The app panel has 44 scoreable native accounts and 48 scoreable EUR accounts. Fold-specific support differs from final support. In the A2 application model, the higher-stake state accounted for 57.8% of pooled EUR-currency posterior mass across 31 accounts and 94.2% of CAD mass across three. CHF and AUD each have one application account. Such composition is conditional on group size, observed play and the frozen model.

| Variant | Frozen discovery gain | Internal application gain | Application gain SE | Application modeled rounds | Application scoreable sessions / links |
| --- | ---: | ---: | ---: | ---: | ---: |
| F4-A1 | +0.302 | +0.269 | 0.049 | 126,095 | 290 / 222 |
| F4-A2 | +0.367 | +0.276 | 0.069 | 136,492 | 316 / 242 |
| F4-B2 | +0.379 | +0.320 | 0.060 | 135,225 | 314 / 241 |

Discovery descriptions use the final pair fitted within discovery. Application uses the fixed parameters and the previously used F3 application panel. The 350 application sessions and 297 eligible links are inside locked Training. On the 126,095 shared A1/A2 application rounds, A2's account-mean gain exceeded A1's by +0.026 with paired standard error 0.055. On the 135,225 shared A2/B2 application rounds, B2 exceeded A2 by +0.011 with paired standard error 0.019 when each kept its own sequence history. These comparisons use the selected two-state frozen pairs and differ from same-population discovery refits. B1's inconclusive result leaves its selected-model comparisons unavailable.

### Regimes and feature readiness

The three frozen HMMs have lower- and higher-stake regimes under their own parameter ordering. The higher-stake regime has a more negative and wider signed-result emission. The median stake and signed result for A1 are 0.77/−0.65 and 3.82/−1.41 in multiples of the relevant native currency reference. For A2 the medians are EUR 0.155/−0.132 and EUR 0.810/−0.350. For B2 they are EUR 0.149/−0.125 and EUR 0.927/−0.394. These are inverse-transformed model centers. The corresponding median gaps are approximately 2.21/2.99, 2.19/2.83 and 2.20/2.87 seconds. The published reports give emission means and diagonal variances in robust-scaled units and inverse-transformed quantiles. Feature suffixes use one-based state numbers and model arrays use zero-based indices. Correspondence between models would require explicit alignment.

In application the pooled switch rates are 5.79%, 4.79% and 4.29% for A1, A2 and B2. Within A2 and B2, the median available session mean complete dwell in the lower-stake state is 16.0 and 15.0 modeled rounds, and in the higher-stake state 2.0 and 1.67. Game resets mechanically remove cross-game edges, introduce censoring and change the available sessions, in addition to changes in the fitted paths. A2 modeled the final eligible round in 288 application sessions, compared with 268 for B2. Terminal posteriors summarize the last modeled round even when a later eligible round was excluded.

| Variant | State cells available / null / zero | Change cells available / null / zero | Pairs with absolute Pearson ≥ 0.90, states / changes |
| --- | ---: | ---: | ---: |
| F4-A1 | 35,334 / 10,492 / 5,047 | 26,354 / 13,400 / 4,480 | 7 / 7 |
| F4-A2 | 37,650 / 8,176 / 5,973 | 27,997 / 11,757 / 5,244 | 7 / 7 |
| F4-B2 | 37,328 / 8,498 / 5,436 | 27,602 / 12,152 / 4,035 | 9 / 9 |

There were no constant or all-null columns on the complete matrices. Each generation's `analysis.json` gives distributions, pairwise-complete correlations, endpoint availability, currency/funding composition and separate discovery/application results. State-specific dwell and transition summaries retain nulls when their denominators are unavailable. Adjacent changes compare session descriptors within one frozen model. [Publication manifest index](../data/processed/session_common/f4-session-v1/publication_summary.json)

## Resource profile and verification

The no-model structural preflight established that every fitting population exceeded 200,000 emissions. The natural final fitting populations ranged from 516,936 to 553,167 available emissions. The verified hash sampler retained 199,996 to 200,000 whole-sequence emissions per planned fit across the natural and matched comparisons. Discovery validation and frozen application use all eligible sequences. [Structural evidence](../data/processed/session_common/f4-session-v1/structural_preflight.json)

The ten-account discovery-only profile included 17,217 to 26,980 emissions per profile batch. It projected 6,872.4 CPU seconds for the full experiment at the maximum iteration setting, including matched refits and a scoring allowance. The isolated environment used Python 3.12.16, PyArrow 26.0.1 and hmmlearn 0.3.3 compiled kernels. The recorded runtime binds all pinned distributions and the compiled kernel fingerprint. [Profile](../data/processed/session_common/f4-session-v1/resource_profile.json) · [Dependency check](../data/processed/session_common/f4-session-v1/dependency_verification.json)

The focused run passed 66 tests. The native F4 model suite passed all 14 tests separately. The first integration command used the default Arrow-backed pandas string storage and failed six existing admission/cutoff tests. The documented Python-backed string configuration passed 435 tests before the publication fix and **436 tests** after its regression was added. The legacy environments and prior numerical experiments were preserved. [Focused run](../data/processed/session_common/f4-session-v1/focused_tests.txt) · [Native tests](../data/processed/session_common/f4-session-v1/optional_f4_tests.txt) · [Final integration run](../data/processed/session_common/f4-session-v1/integration_final_tests.txt)

The first application attempt reached all four structural reports and stopped when the aggregate serializer received a NumPy integer. The scoped fix normalizes batch offsets to Python integers. The continuation authenticated the original fit sources and discovery/freeze checksums and reused all candidate and frozen checkpoints. It completed in 16.3 CPU seconds. Across both attempts the worker used **801.5 CPU seconds** and **641.0 MiB peak RSS**, within the approved limits. [Compatibility receipt](../data/processed/session_common/f4-session-v1/checkpoint_compatibility.json) · [Fit worker resources](../data/processed/session_common/f4-session-v1/resources-attempt-001.json) · [Publication worker resources](../data/processed/session_common/f4-session-v1/resources-attempt-002.json)

The independent audit passed with no material findings. Four deterministic raw Training histories from both provider packages and internal partitions yielded 10,249 independently reconstructed rounds and 122,322 transformed emission cells. The auditor reproduced 51,297 available and 25,148 retained fit sequence identities across the discovery comparisons, checked 192 candidates, 768 discovery start traces and 30 final-refit starts, and replayed 128 held-fold fixed-winner likelihoods. Publication verification covered all 23,340 ordered common-key rows, 119,262 signed-change cells, 513,480 readiness cells, 1,254 independently computed intrinsic feature cells and 27 family payload hashes. The audit checked frozen fit evidence without re-estimating the exact full-population robust quantiles or rerunning the optimizer. [Independent evidence](../reports/session_foundation/f4_session_independent_verification.json) · [Oracle](../audit/f4_session_oracle.py)

## Reproduction and recovery

Run the isolated command in the [README](../README.md#session-based-f4-hidden-markov-models) against a dedicated owner-only output directory. The runner verifies earlier accepted artifacts, writes preflight and profile evidence, records each candidate atomically, and authenticates frozen model bytes before opening application histories. Reuse the same output to recover completed candidates under the same bound sources and inputs. The resource supervisor accounts for subprocess CPU and peak resident memory on each recorded attempt.

See the experiment directory for the ordered fold identities, per-candidate fitting and held-out evidence, fit starts and posterior support, frozen parameters, coverage and common-bound family generations. These files contain restricted account-level research data. [Experiment bundle](../data/processed/session_common/f4-session-v1)

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  data/processed/session_common/.f4-session-venv/bin/python -m gambling_research.runtime audit.f4_session_oracle
```

## Scope and handoff

This pilot describes recorded play within the locked Training sample. Eligibility varies by fit currency support, model sequence topology and fragment length. The matched segmentation results condition on each model's real earlier sequence and use separately fitted pairs. The internal application accounts have prior descriptive exposure through F3. Prospective predictive validity remains unestablished. AUD-01, AUD-02 and AUD-11 remain open for prospective evaluation. The owner accepted the bounded experiment and retained A1, A2 and B2. Final F4 representation selection and authorization for subsequent game-aware revision remain with the owner.

## Files relative to the starting checkpoint

| Group | Status | Paths |
| --- | --- | --- |
| Source code | Created | `audit/f4_session_pilot.py` and `src/gambling_research/features/f4_session_{analysis,data,fit,matrices}.py` |
| Tests | Created | `tests/test_f4_session_{analysis,data,fit,matrices}.py` |
| Configuration | None | Existing dependency pins and FX configuration were reused. |
| Documentation | Created | `docs/f4_session_contract.md` and this report |
| Documentation | Modified | `README.md`, `README_AGENTS.md`, `docs/research_decisions.md`, `docs/research_status.md` |
| Independent audit evidence | Created | `audit/f4_session_oracle.py` and `reports/session_foundation/f4_session_independent_verification.json` |
| Generated artifacts | Created | `data/processed/session_common/f4-session-v1/` and the isolated `data/processed/session_common/.f4-session-venv/` |
| Deletions | None | |

The machine-readable inventory lists every generated run file and activation link, source and documentation paths, and files in the isolated environment. [Complete file inventory](../data/processed/session_common/f4-session-v1/file_inventory.json)
