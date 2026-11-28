# Intermediate Research Review for F3 and F4

25 November 2026

F3 v1 is a verified descriptive baseline. At the 30-minute gap, 93 patterns containing financial events met the discovery support floor. The global top-100 cap retained only round tokens, and those 100 patterns yielded 64 distinct binary columns on the discovery accounts. These results motivate a controlled comparison of tokenization, matching and vocabulary selection. They establish prevalence and redundancy in the panel. Predictive usefulness remains untested.

The proposed F3 v2 experiment separates changes to the vocabulary from changes to scoring. The proposed F4 experiment starts with a round-indexed HMM and compares it with a model that has the same emission family and no temporal dependence. Both are descriptive, label-free designs awaiting owner approval.

## F3 v1 evidence

### Candidate vocabulary and support

The audit reconstructed sequences from the v4 CSVs using the exact panel and split in the stored pilot. All 192 discovery accounts had a structurally eligible segment through length four at every gap. The discovery support floor was therefore 10 accounts. The table counts unique observed, support-eligible and support-eligible excluded token sequences. Each group of three counts is ordered round-only, financial-only and mixed-event. Mixed-event means a pattern contains both round and financial tokens. Provider `MIXED` funding is a separate round attribute. [Pilot status](research_status.md#descriptive-f3-pilot-results) · [Aggregate reconstruction](../data/processed/f3_review/vocabulary_review.json)

| Gap | Observed | At or above support floor | Qualified and outside top 100 |
| --- | ---: | ---: | ---: |
| 15 min | 627 / 19 / 516 | 239 / 1 / 90 | 139 / 1 / 90 |
| 30 min | 628 / 20 / 533 | 239 / 1 / 92 | 139 / 1 / 92 |
| 60 min | 628 / 22 / 549 | 239 / 2 / 95 | 139 / 2 / 95 |

At 30 minutes the 1,181 observed patterns include 332 that met support and 232 that met support but fell outside the cap. The table reports support in discovery accounts, using inclusive quartiles. [Aggregate reconstruction](../data/processed/f3_review/vocabulary_review.json)

| Category | All observed min / Q1 / median / Q3 / max | Qualified min / Q1 / median / Q3 / max |
| --- | ---: | ---: |
| Round-only | 1 / 1 / 4 / 34.25 / 173 | 10 / 21.5 / 63 / 122.5 / 173 |
| Financial-only | 1 / 1 / 1.5 / 3.5 / 18 | 18 / 18 / 18 / 18 / 18 |
| Mixed-event | 1 / 1 / 2 / 6 / 64 | 10 / 13 / 17 / 32 / 64 |

The weakest retained support was 91 accounts at each gap. At 30 minutes, excluded examples include deposit → REAL loss (64 accounts), REAL loss → deposit (61), deposit → REAL loss → REAL loss (60), and bonus debit → bonus credit (18). At least one qualified mixed-event motif occurred in 98 discovery accounts. Of 527 observed patterns containing more than one funding category, 47 qualified. Of 351 containing a `MIXED`-funded round, 27 qualified. All 100 retained patterns were single-funding and round-only. The ranking favors widespread within-funding gameplay even though the tokenization can represent finance and funding transitions. [Aggregate reconstruction](../data/processed/f3_review/vocabulary_review.json)

### Redundancy and account variability

At 30 minutes, 88 of the 4,950 retained pairs had identical vectors and 834 had Jaccard overlap of at least 0.90, measured on the sets of discovery accounts with a positive match. Of 301 literal contiguous substring pairs, 55 had identical vectors. The complete set of 332 support-eligible patterns yielded 269 distinct vectors and 983 of 54,946 pairs at or above the same Jaccard threshold. A short motif and its extension can occur in the same accounts while differing in the number and location of matches. Exact equality applies to this panel's binary scores. [Aggregate reconstruction](../data/processed/f3_review/vocabulary_review.json)

Discovery accounts matched 16 to 100 retained motifs, with quartiles 46, 65.5 and 92. The median was 42 in the smallest package-relative size band (40 accounts) and 97 in the largest (35 accounts). Size and length of the observed record affect the number of opportunities to match. Report account prevalence, Bernoulli variance `p(1-p)`, match opportunities and size-band coverage together. High support alone gives no criterion for prioritizing patterns for a future prediction study. [Aggregate reconstruction](../data/processed/f3_review/vocabulary_review.json)

Category quotas could preserve content discarded by the global rank. A discovery-only diversity filter could choose one representative per exact binary support set, or use Jaccard distance to select less overlapping motifs. Closed sequential mining is another option when the matching constraints support its closure rule. An exact binary support-set filter preserves binary distinctions on discovery and can erase meaningful differences in occurrence frequencies. Treat diversity filtering as a separate comparison, with a deterministic representative rule and subsample stability checks. [Original BIDE paper](https://hanj.cs.illinois.edu/pdf/icde04_bide.pdf)

### Adjacency and finance coverage

V1 takes contiguous slices of two to four retained tokens within a round session and source continuity segment. The shared timeline establishes source order and barriers before filtering. A retained-timeline match could skip omitted original rows. In this discovery panel, zero of the 571,858 adjacent retained pairs at 30 minutes skipped a physical CSV row. The 15- and 60-minute results were also zero. A strict physical-adjacency check therefore reproduced candidate support on this panel. This equality is specific to the observed pilot histories. [Shared topology](../src/gambling_research/features/sequences.py) · [V1 tokenization and mining](../src/gambling_research/features/sequential_patterns.py) · [Aggregate reconstruction](../data/processed/f3_review/vocabulary_review.json)

At 30 minutes, 1,164 of 3,180 token-eligible financial events lay inside round sessions. The other 2,016 events (63.4%) affected 191 discovery accounts. There were 225 leading, 1,678 between sessions, 109 trailing and four in continuity segments without eligible rounds. V1 counts those events as coverage diagnostics outside the mining envelope. Exposure and withdrawal settlement remain unverified under the provider contract. [Aggregate reconstruction](../data/processed/f3_review/vocabulary_review.json) · [Provider questions](provider_questions.md)

### Current scope and software findings

The v1 policy correctly implements its approved account support, full-history observation keys, continuity boundaries, composite round tokens, zero/blank distinction and frozen application scoring. The current review reproduced all exported scores and found no new in-scope software defect. The global rank, round-only retained set, limited token vocabulary, binary scoring and finance envelope are methodological choices. Historical findings on standalone report publication and legacy admission remain tracked separately. [Approved design](research_decisions.md#descriptive-f3-sequential-pattern-pilot) · [Historical findings and corrections](research_status.md#audit-dispositions)

## Proposed F3 v2 experiment

### Tokenization and mining comparisons

Use the same 240 full histories and 192/48 account split. Keep v1 as the exact replay control. At the 30-minute reference, mine four discovery surfaces from original versus extended tokens crossed with contiguous versus bounded-gap matching. Keep lengths two to four and the support floor of 5% and at least 10 distinct discovery accounts with a structural two-position opportunity. A pattern contributes support once per account. Retain v1's 15- and 60-minute results as sensitivity references. Any repeat of v2 at those gaps would follow a separate prespecified run.

For extended tokens, keep the original round outcome-funding composite as the base item. Attach optional features to the same event as items. A candidate element must require the base item, and a motif may specify at most one optional item across its two to four elements. This keeps the augmented representation comparable with v1 and limits combinatorial growth. A full composite would encode every cross-product combination, fragmenting support and making eventual results harder to interpret. Itemsets preserve event simultaneity and permit a motif to ignore a modifier, with explicit limits on which subsets may be mined.

| Proposed modifier | Rule and eligibility |
| --- | --- |
| Relative stake direction | Compare exact same-currency stakes using the immediately preceding eligible round in the same session and funding category. Use decrease below −5%, stable in the inclusive ±5% band, increase above +5%, and unavailable if there is no eligible positive preceding stake. |
| Significant win | Flag gross payout at least 10 times positive stake, reusing the existing exploratory threshold. Record undefined for zero stake. |
| Inter-round pace change | Keep true UTC ties as a separate observation. Compare two consecutive positive gaps inside the same session, classifying `≤0.5×` as faster and `≥2×` as slower. The middle band is steady. Startup and zero prior gaps supply no directional value. |
| Activity intensity | Defer to a separate sensitivity. An observed-event count per recorded elapsed interval can describe within-session pace when the denominator is positive. A trailing rule needs an agreed interval and exposure policy. |

For bounded gaps, allow up to two skipped retained events and up to 30 recorded minutes between successive matches. Preserve the original account, observation, continuity and session boundaries. This allows at most 90 recorded minutes from first to last event in a length-four match and includes all v1 contiguous matches at the 30-minute session setting. Report the actual number of intervening original rows and elapsed time as diagnostics. A physical-row maximum would depend on omitted records, including administrative rows, so keep that as a diagnostic sensitivity. A shorter elapsed cap, such as 10 minutes, would also tighten the time definition and needs a time-matched contiguous comparator.

PrefixSpan grows ordered subsequences by projecting from frequent prefixes. It can represent omitted events and same-event itemsets, with explicit enforcement of the chosen gap policy. A witness to a valid constrained extension still supports its prefix. Removing an interior match can make a gap exceed the cap, which rules out arbitrary subpattern pruning. Compare bounded enumeration with constrained prefix projection on identical synthetic cases. For lengths two through four and `N` retained positions, the contiguous miner examines at most `3N` slices. With up to two skips, enumeration examines at most `(3+9+27)N` position paths before itemset branching and time pruning. Direct enumeration is an interpretable first implementation for this small grid. Unrestricted gapped mining has a much larger search space and admits motifs whose matches span intervening activity. [Original PrefixSpan paper](https://hanj.cs.illinois.edu/pdf/tkde04_spgjn.pdf) · [Gap-constrained sequential pattern mining](https://arxiv.org/abs/1511.08350)

### Vocabulary selection and scoring

Apply two selection rules to each support surface using the same 100-slot budget. The first is global rank by support with a lexicographic tie-break. The second initially assigns 60 round-only, 30 mixed-event and 10 financial-only slots. Refill unused slots from unselected patterns in global order with the support floor intact. Record demand, used slots and refill by category. At the v1 30-minute support surface only one financial-only motif qualifies, so that category cannot fill a ten-slot quota under this floor. Evaluate redundancy, within-category support, account breadth, estimability, rank stability and resource use on discovery. A proposed stability check repeats selection over ten fixed 80% discovery subsamples stratified by package and size band, reporting vocabulary Jaccard overlap and inclusion rates. Use the subset's eligibility denominator and keep the ten-account minimum.

Define one occurrence as a distinct matching start position. Different starts may overlap. For example, `AA` in `AAA` has two starts. Multiple valid endings of a gapped pattern from the same start count once. For a contiguous pattern of length `k`, structural opportunities are the sum of `max(n_session − k + 1, 0)`. For bounded gaps, a start is structurally eligible when any `k`-position path obeys the boundary, event and time rules. A start with no confirmed match and an otherwise compatible path requiring a missing modifier is unresolved. Record both structural and evaluable opportunity counts.

| Representation | Denominator and interpretation |
| --- | --- |
| Binary presence | One if a match is observed. Zero if at least one structural start exists and all starts resolve without a match. Blank if there is no structural opportunity or absence is unresolved. This records breadth, with limited distinction between frequent and rare patterns. |
| Occurrence count | Count observed matching starts. Blank if no start is evaluable. If some starts are unresolved, the observed count is a lower bound. Raw counts depend on record length. |
| Normalized frequency | Observed matches divided by evaluable starts for that pattern length and matching rule. Blank with a zero denominator. Report unresolved shares because this rate is conditional on observability. |
| Session support | Sessions with confirmed presence divided by sessions with a confirmed hit or enough evaluable information to establish absence. Blank if no session qualifies for the denominator. Weight sessions equally and report their sizes, since long sessions offer more opportunities. |

For finance outside round sessions, propose a separate record joining consecutive session endpoints only within the same observation and continuity segment, with at most 24 recorded hours from the previous final round to the next first round. Keep actual intervening finance in source order and summarize types, counts, and recorded delays from each anchor. The two round sessions remain separate sequences. Leading and trailing finance use a one-sided, at-most-24-hour anchor and retain censoring. Finance in segments without a round gets separate coverage. Count failed bridges by barrier, time limit and missing anchor. An optional later mining experiment could represent a legal bridge with an explicit boundary item. Its results would have a different interpretation from ordinary within-session motifs.

### Outputs and acceptance

- Preserve the exact v1 artifact and replay its hashed outputs. Export complete discovery candidate/support tables by length and category, frozen vocabularies for each selection rule, and aligned presence, count, normalized-frequency and session-support tables. Put coverage, cohort keys and split assignments in separate files. Record hashes, definitions, run limits and any cap failures.
- Require exact agreement with independent synthetic examples for ties, funding switches, omitted rows, gaps, barriers, repeated starts and unresolved data. Check that keys match the existing observation index, application accounts cannot change fitted vocabularies, and identical inputs reproduce the same hashed outputs.
- Report candidates tested, peak memory and runtime, pruning and eligibility counts, match opportunities, unresolved modifiers and omitted finance. Profile a fixed small discovery subset first. Proposed limits are ten minutes and 2 GiB peak RSS per mining job. Cap failures are reported explicitly and leave the configuration frozen.
- Freeze every variant before scoring the 48 application accounts. Report those outcomes as descriptive transfer. The application accounts were already used for v1 reporting, so preserve a separate future evaluation set for any confirmatory study. Any choice of v2 method must use discovery evidence and the owner's approved criteria.

## Proposed F4 HMM experiment

### Observation clock and emissions

Use the existing 240 full histories and the 30-minute observation keys. Fit models with the 192 discovery accounts and apply the frozen choice to the 48 application accounts. Start with the round index. The shared source positions recover intervening financial context, and each same-funding round block supplies an independent sequence. Reset at observation, account, continuity, session and funding boundaries. Keep `MIXED` as a separate funding label and report its scoreability. Test preservation of within-session funding transitions only as a separate sensitivity because resets alter the estimand. [Shared topology](../src/gambling_research/features/sequences.py) · [Provider timing and interpretation](provider_questions.md)

| Proposed signal | Definition |
| --- | --- |
| Stake | `log1p(stake / s_currency)`. Observed zero stays zero before centering. |
| Net result | `asinh((gross payout − stake) / s_currency)`, preserving the sign. |
| Inter-round time | `log1p(elapsed UTC seconds)` since the previous round in the same block. True ties give zero before centering. |
| Prespecified sensitivity | Adjacent differences of the log-transformed stake. Financial context can be reviewed separately before approval of a mixed emission family. |

Estimate `s_currency` as the median of the positive-stake medians from at least five fit accounts in that currency. Estimate medians and interquartile ranges on the fit accounts alone. Flag any component with zero range and use unit scale for that component under the proposed transform. Unsupported or unknown currencies remain unscored with explicit coverage. The first round of a block is a warm-up because its previous gap is undefined. Require at least five consecutive modeled rounds after warm-up. Split at any unscorable interior observation, and restart with warm-up. Keep the count of excluded rounds by cause and the separate length of each modeled fragment.

Assign financial annotations only from source positions strictly between the preceding and current round in the same modeled block. This respects same-time source order. Keep deposits, signed withdrawal records, bonus credits/debits and free-spin payouts separate, with observed counts and missingness. Initially use these for state interpretation and coverage. Heavy tails, payout spikes, exact-zero gaps and sparse cash movements can violate Gaussian assumptions. A diagonal Gaussian family on transformed continuous variables is a simple starting point. Compare residual behavior and state separation before considering a hurdle or mixed discrete-continuous emission family. Identifiers, status, balances and future events supply no emissions.

Regular five-minute UTC observations would describe transitions per fixed elapsed interval and simplify time-based dwell comparisons. They would require an explicit exposure policy distinguishing no recorded event, observed zero and unknown coverage. A grid must respect continuity and avoid filling unrecorded intervals as inactivity. A continuous-time HMM is a further option if irregular elapsed-time transitions become the research question. Round-index transition probabilities and durations are measured in steps. [Continuous-time HMM methods](https://arxiv.org/abs/2110.13998)

### Fitting, selection and stability

Fit diagonal Gaussian HMMs with candidate `K=1,2,3,4` and compare `K>1` against a matched-`K` independent Gaussian mixture on the same eligible rounds and transformations. Use three fixed account-grouped validation folds inside discovery, balanced by package and size band where possible. Refit currency scales, transformations and estimators on each fitting fold. Pass the individual sequence lengths to fitting, scoring and decoding. [Gaussian HMM API](https://hmmlearn.readthedocs.io/en/stable/api.html#hmmlearn.hmm.GaussianHMM)

Propose five recorded initializations for each multistate fit and a 150-iteration maximum. Inspect actual likelihood traces, finite parameters, normalized probabilities, the covariance floor and sustained convergence. Distinguish the iteration cap and material likelihood decreases from credible convergence. The monitor in hmmlearn 0.3.3 can mark those runs as converged by its stopping rule. Align state labels across starts before evaluating occupancy, transition and emission stability. A proposed minimum is three usable starts per fold and candidate, at least 1% posterior mass and contribution from ten validation accounts per state, and median aligned decoded-state agreement of at least 0.80 across usable starts. These feasibility thresholds require approval. [Baum–Welch and initialization](https://www.ee.columbia.edu/~dpwe/e6820/papers/Rabiner89-hmm.pdf) · [Convergence monitor source](https://github.com/hmmlearn/hmmlearn/blob/0.3.3/src/hmmlearn/base.py#L109-L116)

Use account-mean validation log-likelihood per modeled round as the discovery selection metric. Also report pooled likelihood, BIC, coverage and seed variability. Prefer the smallest stable `K` within one account-level standard error of the best stable candidate. Require a prespecified positive paired gain over the static mixture for a candidate to support a temporal interpretation. A proposed gate is mean account-level gain minus one standard error above zero. Report an inconclusive result if the gate fails. Refit the chosen configuration on all discovery accounts using the same start and convergence rules. Freeze the transformations, model, state order and features before scoring application. [HMM state-count selection study](https://arxiv.org/abs/1701.08673)

Profile on a small locked discovery subset. Proposed limits are 200,000 modeled emissions per fit, 2 GiB peak RSS and two CPU hours for the pilot. If the cap is needed, an account-stratified hash sample of whole blocks requires approval and must preserve within-block order. Report the retained fractions by account, funding, currency and sequence length. Record failed fits and leave failed configurations out of application scoring.

### Observation features and verification

| Feature | Aggregation and denominator |
| --- | --- |
| Posterior state occupancy | Sum each state's marginal posterior mass and divide by modeled rounds. Report coverage and entropy separately. |
| Within-block transitions and switches | Use Viterbi edges within modeled fragments. Estimate each state's outgoing transition proportions from its observed outgoing edges and switch rate from all within-fragment edges. Blank where the relevant edge count is zero. Marginal posteriors alone cannot supply expected pair counts. |
| Dwell summaries | Summarize observed runs of decoded states in modeled rounds, with boundary-censor flags. If reported, obtain first-to-last elapsed span directly from UTC timestamps and keep its units separate. |
| Final and fit summaries | Posterior at the last scored round with its offset from the final recorded round, mean posterior entropy and log-likelihood per modeled round. Blank when the observation has no eligible modeled rounds. |

Verify likelihood and posterior probabilities against independent enumeration of tiny synthetic sequences. Check that lengths prevent cross-boundary edges, scoring leaves fitted artifacts byte-identical, grouped splits are disjoint and outputs align with the common 30-minute keys. Record eligibility, warm-up, drop reasons, modeled rounds, transitions and funding/currency coverage separately. Full-history smoothing describes the recorded sequence. Any future online score would require prefix-only filtering and resolution of AUD-01, AUD-02 and AUD-11. The latent states summarize statistical regimes in recorded play. This study supplies no clinical validation of gambling-risk states. [Prospective readiness gates](../root/research_roadmap.md#8-audit-priorities-and-research-readiness-gate)

## Orchestration and evidence

The working tree is based on Git commit `8d98b2fbcd0a5f50ed1c94b51d1a0dbbb8eea2e7` and includes uncommitted research work. The preserved F3 bundle uses schema version 1 and Python 3.12.16, pandas 3.1.1 and NumPy 2.5.4. Its frozen vocabulary SHA-256 is `1d7635b2666064f39f4bcdbdd968a9964ad9f046f7d3978b8b4b2a488976b7aa`. The audit verified source, selected inputs and artifacts against its manifest. The source hashes for the shared sequence view, F3 core and F3 runner begin `04bc707da4fb`, `ed3c9fa404c5` and `1cda07c266887`. The same manifest captures the corrected F2 snapshot, including `io.py` (`5be5bb701633`), `extraction.py` (`44b5070a476b`) and `time_series.py` (`c917e3204993`). The original F2 report identifies its pre-correction scope and pycatch22 1.0.2 backend. [F3 provenance](../data/processed/f3_pilot/provenance.json) · [F2 audit](../AUDIT_TIME_SERIES.md)

| Stage and role | Scope and evidence |
| --- | --- |
| External F2 audit, Agent 2 | Audited shared sequences and F2 before corrections. The owner confirmed completion. The report documents synthetic evidence, independent v4 reconstruction and sensitivity checks. [F2 audit](../AUDIT_TIME_SERIES.md) |
| F2 corrections, developers `developer_publication`, `developer_chronology` and `developer_catch22` | Fixed feature-reader migration, temporal admission and precision, and F2 numeric/dictionary behavior, respectively. Their regression suites and bounded smoke tests were implementer checks. [Correction dispositions and tests](research_status.md#audit-dispositions) |
| F2 correction re-verification, `auditor_reverification` | Independently forced the first-publication race, checked exact cutoff/tie and append behavior, and verified numeric cases and backend semantics. The master separately ran the integrated 130-test suite and bounded v4 oracles. [Verification after corrections](research_status.md#verification-after-corrections) |
| F3 v1 implementation, `developer_f3_core` and `developer_f3_pilot` | Implemented the method and runner separately, with implementer regressions. The master integrated the release and ran the bounded replay and 138-test suite. [F3 core](../src/gambling_research/features/sequential_patterns.py) · [Runner](../src/gambling_research/features/sequence_pilot.py) · [Pilot results](research_status.md#descriptive-f3-pilot-results) |
| F3 v1 numerical acceptance, `auditor_f3` | A separate agent reconstructed the bounded panel and frozen results from raw CSV. Evidence covered all 720 observation rows, 8,640 diagnostics, 300 vocabulary entries and 72,000 scores, including 14,400 application cells. [Independent oracle](../audit/f3_pilot_oracle.py) |
| Methodology review and numerical extension | During the prior handoff, `developer_publication` separately reviewed proposed F3 methodology. The F2 race acceptance belonged to `auditor_reverification`. For this review, `research_reviewer_f3` led F3 methodology, `research_reviewer_f4` designed F4, and `numerical_auditor` reproduced the frozen results and extended the discovery-only audit to the complete vocabulary, redundancy, support and original adjacency. These were independent of F3 v1 implementation. [Reconstruction](../audit/f3_vocabulary_review.py) · [Aggregate evidence](../data/processed/f3_review/vocabulary_review.json) |

Reproduce the aggregate numerical review from the repository root. The command reads the preserved local bundle and v4 data and prints aggregate results and token sequences with discovery support counts.

```bash
.venv312/bin/python audit/f3_vocabulary_review.py \
  --pilot data/processed/f3_pilot \
  --raw data/raw \
  --reference data/processed/features/observation_index.csv
```

## Owner decisions and implementation order

1. Approve or revise the F3 v2 token bands, itemset limits, financial bridge policy, event/time caps, category budgets and refill, overlap and unresolved-score rules, and discovery stability and compute limits. Preserve exact v1 as the comparison anchor.
2. After that approval, implement F3 v2 as a separate experiment. Verify synthetic matches and denominators, run discovery, freeze all variants and report the application results. Use that review to decide whether to keep an extended descriptive F3 family.
3. Approve or revise F4 separately. Decide the clock and funding resets, emission and currency-support rules, fragment length and warm-up, comparators, stability thresholds, state selection and resource limits. Then build the observation and synthetic likelihood checks, run discovery fits, freeze the artifacts and commission independent application verification.
4. Resolve prospective observation and outcome design, source availability, account linkage and follow-up coverage before comparative prediction. Keep prospective labels and evaluation outside both descriptive experiments.
