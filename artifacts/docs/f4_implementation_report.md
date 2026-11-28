# F4 implementation and descriptive research results

25 November 2026

The approved selection procedure chose a two-state diagonal Gaussian HMM. On discovery validation, its account-mean log-likelihood exceeded that of the matched i.i.d. GMM by **0.322 nats per modeled round**. The frozen pair showed a **0.241-nat** advantage on the bounded application panel. These results describe regularities in recorded full-history play. They do not establish prediction quality, clinical risk or causal effects. [Approved design](research_decisions.md#approved-descriptive-f4-experimental-design)

## Implementation and fitting partitions

[Data preparation](../src/gambling_research/features/f4_data.py) reuses the frozen 30-minute observation panel and same-funding round blocks. The three primary emissions are log-scaled stake, the inverse hyperbolic sine of scaled signed net result, and log-transformed elapsed seconds. Currency scales are fit-account medians of positive-stake medians, with a five-account minimum. The robust center and scale are estimated on retained fitting rows. Each fragment uses one warm-up round and must have at least five modeled rounds. Intervening financial events are annotations.

[Whole-sequence sampling](../src/gambling_research/features/f4_sampling.py) uses the owner-approved per-account hash rank and repeated one-sequence passes. Models, state-count candidates and starts share the same fitting rows within each partition. Validation and application retain all eligible rows. The [verified no-fit preflight](../data/processed/f4_preflight/summary.json) established that all four fitting partitions needed sampling.

| Fit partition | Available emissions | Retained emissions | Whole sequences retained |
| --- | ---: | ---: | ---: |
| Discovery fold 1 | 362,605 | 199,996 | 657 |
| Discovery fold 2 | 340,396 | 200,000 | 733 |
| Discovery fold 3 | 334,224 | 199,998 | 682 |
| Final discovery | 547,904 | 199,996 | 676 |

The [model engine](../src/gambling_research/features/f4_models.py) uses constrained EM, diagonal Gaussian emissions and independent fragment initialization. It uses pinned compiled HMM kernels with project-controlled likelihood and convergence checks. HMM and GMM share fit data, covariance floor and initialization seeds. The preset numerical rules are a scaled variance floor of `1e-6`, three successive likelihood gains of at most `1e-5` per emission, and rejection of a decrease below `−1e-9` per emission. The 150-iteration limit is a separate stopping disposition. The [runner](../src/gambling_research/features/f4_pilot.py) freezes the final transforms and both models before application and records complete start traces, split and sampling fingerprints, and artifact hashes.

## HMM versus GMM

Discovery validation included 171 scoreable accounts and 510,511 modeled emissions across the three disjoint folds. Values in the table are **account-mean log-likelihoods per modeled round** in the transformed feature space. Higher values are better. Stability applies across all three discovery folds.

| States or components | HMM | Matched GMM | Paired HMM gain | Gain minus one standard error | Stability gate |
| --- | ---: | ---: | ---: | ---: | --- |
| 1 | −4.508 | Equivalent one-component reference | — | — | One-state reference passed |
| 2 | −3.432 | −3.755 | +0.322 | +0.291 | Both passed |
| 3 | −2.887 | −3.403 | +0.516 | +0.497 | HMM failed fold 1 |
| 4 | −2.347 | −2.182 | −0.165 | −0.279 | HMM failed folds 1 and 3 and GMM failed all three |

The two-state HMM was the best stable HMM and the smallest within one standard error of that result. Its one-SE cutoff was −3.542, and the paired gain over the stable two-component GMM was positive under the approved gate. The three-state HMM had higher validation likelihood and a larger matched gain, while its fold 1 median aligned decoded-state agreement was 0.292 against the required 0.80. The four-state candidates also yielded higher absolute likelihoods with unstable decoded assignments. The gates therefore excluded both higher-state HMM candidates.

On 47 scoreable application accounts, the frozen HMM and GMM reached −3.523 and −3.763 account-mean nats per round. The paired gain was +0.241 with standard error 0.123, and gain minus one standard error was +0.118. Pooled scores were −3.767 and −4.089 per modeled round. These are descriptive transfer results from the already used 48-account panel. Application scores were not used to choose the model.

## State interpretation and stability

All five two-state HMM starts were usable in every discovery fold and in the final refit. Median pairwise decoded agreement after alignment exceeded 0.99996 in every fold. The two-component GMM also had five usable starts in every fold and final refit, with median discovery agreement exceeding 0.99997. The final per-emission fitting objectives varied by less than `5e-7` nats across usable starts within each model family. These values describe stability across starts within the fitted partitions. The HMM validation winners assigned at least one decoded round from 51 or more validation accounts to each state in every fold, and their state posterior masses stayed between 43.9% and 56.1%.

| Frozen HMM parameter or application summary | State 1 | State 2 |
| --- | ---: | ---: |
| Back-transformed stake center, multiples of fitting currency scale | 0.704 | 3.776 |
| Back-transformed signed net center, multiples of fitting currency scale | −0.575 | −1.548 |
| Back-transformed inter-round center, seconds | 2.136 | 3.181 |
| Probability of staying in state for the next modeled round | 0.957 | 0.943 |
| Application posterior occupancy, pooled modeled rounds | 46.6% | 53.4% |
| Application accounts with a decoded round in the state | 45 | 47 |

Back-transformed centers describe the fitted emission centers rather than arithmetic averages on the original scale. State 2 has a higher stake center, a more negative signed net center and a longer inter-round gap center. The fitted diagonal variances are also larger in state 2 on all three scaled emissions. The self-transition probabilities apply inside a modeled same-funding fragment, in round steps. Of 144 observed deposit annotations on scored application rounds, 143 preceded rounds decoded as state 2. The annotation counts are conditional on recorded within-block events and the decoded path. They are not emissions or evidence of a causal relationship.

## Coverage and performance

Application modeled 197,784 of 199,899 eligible rounds (98.9%) in 738 sequences. It modeled 129,656 REAL and 68,128 BONUS rounds. The 71 observed MIXED rounds occupied 69 blocks and yielded only two rounds after warm-up across all blocks, both in fragments below the length minimum. One application account had an unsupported MXN scale and its 1,115 rounds remained unscored. The other omissions were 894 warm-up rounds and 106 rounds in short fragments. Discovery validation currency coverage varied by fold, and the final refit retained 36.5% of available discovery emissions under the owner-approved cap.

The [feature writer](../src/gambling_research/features/f4_features.py) produced 21 columns across 48 aligned application rows, with 971 of 1,008 cells defined. It records posterior occupancy and final state probabilities, entropy, per-round likelihood, within-fragment transitions and switches, and observed Viterbi dwell summaries with censor flags. The denominator and final scored-round offset are separate diagnostics. All features are blank for the unscoreable observation. Missing per-state denominators within otherwise scoreable observations also remain blank.

The single worker completed in 99.19 seconds elapsed and 98.87 CPU seconds, with 411.3 MiB peak RSS. The locked ten-account discovery profile used 22,701 modeled rounds and two deliberately short 10-iteration checks. All actual fits stayed at or below 200,000 emissions, and the run stayed below the 2 GiB and two CPU-hour caps. The recorded experiment uses the approved primary emissions. The adjacent stake-difference option was outside this run.

## Verification and handoff

The full integrated suite ran once, with **186 tests passed**. The independent preflight reproduced every aggregate count and fold membership from the 192 discovery histories. Independent synthetic checks covered 31 enumerated likelihood and posterior cases, one-step EM, ten sampler caps, fragment-level feature summaries and selection gates. [Integration checkpoint](research_status.md#f4-implementation-assignments) · [Synthetic audit evidence](../data/processed/f4_execution/independent_audit/synthetic_audit.json)

The independent artifact verdict is **pass for the bounded descriptive scope**. The auditor matched all 18 output hashes, 45 source hashes, all 240 selected history hashes, exact fold assignments and selection digests, and the fit-only transforms. Independent replay checked 21 validation-winner and two final-winner fitting objectives, 93 validation starts, 180 pairwise stability comparisons and 1,197 discovery account scores. It reproduced the K=2 decision and both paired comparisons. [Bundle audit](../data/processed/f4_execution/independent_audit/bundle_audit.json)

The auditor replayed the frozen HMM and GMM to reproduce all 94 application account scores and all 1,008 observation feature cells, including 37 expected blanks. It matched the fragment coverage, state posterior mass, decoded state support and financial annotations. The frozen model SHA-256 remained `4cfb2fa192f825290551a066b768c82a14a63352b8fdc526808b6856d62ecb65`. The audit scored fixed parameters and checked objectives and convergence traces. Exact optimizer seed refits were outside the audit. [Frozen models](../data/processed/f4/frozen_models.json) · [Provenance](../data/processed/f4/provenance.json)

The verified bundle is in `data/processed/f4/`. The preserved [audit scripts](../audit/f4/) can verify the existing result independently without performing model fits.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  .venv-f4/bin/python audit/f4/bundle_oracle.py data/processed/f4 --all-starts
```

The frozen F3 bundles and configurations are preserved. This is the bounded F4 research stage. AUD-01, AUD-02 and AUD-11 remain open for prospective evaluation.
