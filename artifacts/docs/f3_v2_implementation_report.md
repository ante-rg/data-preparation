# F3 v2 implementation and research results

25 November 2026

The bounded F3 v2 experiment and independent audit passed. The run used the preserved 240-account panel, exact 192/48 discovery and application split, and common 30-minute observation IDs. The original-contiguous control matched all 1,181 candidate supports, 100 ranked patterns and 24,000 presence cells in the verified F3 v1 evidence. F3 v2 is a descriptive result for this full-history panel. [Approved experiment](research_decisions.md#approved-descriptive-f3-v2-experiment) · [Run summary](../data/processed/f3_v2/summary.json)

## Implementation

- [Token preparation](../src/gambling_research/features/f3_v2_tokens.py) reuses the shared round-session envelopes and preserves source order and UTC nanoseconds. It attaches stake, significant-win and pace items to the original round token and records unavailable modifiers separately. Financial bridges and one-sided censored context are separate from within-session motifs.
- [Mining and scoring](../src/gambling_research/features/f3_v2_mining.py) enumerate contiguous and bounded-gap patterns on the discovery accounts, rank distinct-account support and select global and category-based vocabularies. Scoring counts matching starts once, preserves overlaps between starts and separates structural, evaluable and unresolved opportunities.
- [Experiment runner](../src/gambling_research/features/f3_v2_pilot.py) verifies the frozen panel and v1 evidence, uses one fixed discovery-only profile, and freezes all eight vocabularies before application. It calculates stability on ten 154-account discovery subsets by restricting the fitted support sets. Within each job it scores the union of the two vocabularies once per observation.
- The new bundle contains candidate support tables, frozen vocabularies, a feature dictionary, four metric matrices per policy, and separate split, coverage and financial-bridge artifacts. Observation keys align to the v1 index with the provider account ID omitted from the v2 export. Inputs, versioned source and output hashes are recorded in [provenance](../data/processed/f3_v2/provenance.json).

## Bounded results

Every job used the same discovery support floor of ten accounts. Each global vocabulary was entirely round-only. The portfolios retained 30 mixed-event patterns per job and all one or two financial-only patterns that passed the floor. The unfilled financial slots returned to the global rank. Mixed-event means a motif combines gameplay and financial events. Provider MIXED funding is an independent round attribute. [Run summary](../data/processed/f3_v2/summary.json) · [Frozen vocabularies](../data/processed/f3_v2/vocabulary.json)

| Tokens and matching | Observed candidates | Qualified candidates | Qualified with finance | Portfolio round-only / mixed-event / finance-only | Distinct discovery support vectors, global / portfolio |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original contiguous | 1,181 | 332 | 93 | 69 / 30 / 1 | 64 / 61 |
| Original bounded gap | 3,085 | 600 | 218 | 68 / 30 / 2 | 44 / 43 |
| Extended contiguous | 13,594 | 4,243 | 545 | 69 / 30 / 1 | 11 / 23 |
| Extended bounded gap | 37,471 | 8,451 | 1,963 | 68 / 30 / 2 | 5 / 15 |

Category quotas improved financial representation in all four arms. Their effect on binary redundancy depended on the arm. In the extended bounded-gap job the portfolio reduced the number of pattern pairs with discovery Jaccard similarity of at least 0.90 from 4,950 to 2,513. It still had only 15 distinct positive support vectors across 100 columns. In the original-contiguous control the portfolio had 61 distinct vectors versus 64 under global ranking. These results separate category diversity from diversity of account-level presence. Frequency and session support can distinguish occurrences that binary presence groups together. [Run summary](../data/processed/f3_v2/summary.json)

Across the ten discovery subsamples, median vocabulary Jaccard overlap with the full discovery selection was 0.980 for original-contiguous global, 0.961 for original bounded-gap global, 0.970 for extended-contiguous global and 0.905 for extended bounded-gap global. The corresponding portfolio medians were 0.923, 0.980, 0.827 and 0.923. Base-pattern support matched exactly between original and extended representations under each matching rule. Every contiguous candidate's confirmed support was preserved or increased under bounded gaps. The experiment reports all prespecified results. [Run summary](../data/processed/f3_v2/summary.json)

| Tokens and matching | Application presence, global / portfolio | Application binary blanks, global / portfolio |
| --- | ---: | ---: |
| Original contiguous | 3,466 / 2,875 | 0 / 0 |
| Original bounded gap | 3,771 / 3,042 | 0 / 0 |
| Extended contiguous | 4,391 / 3,449 | 1 / 1 |
| Extended bounded gap | 4,399 / 3,433 | 0 / 3 |

Each application column in the table summarizes 4,800 account-pattern cells per selection policy. All four metric tables retain their own denominator rules. Confirmed absence, unresolved presence and conditional frequencies have distinct meanings. Application scores describe transfer within the frozen panel. Selection and stability calculations used discovery data. [Metric dictionary](../data/processed/f3_v2/feature_dictionary.json) · [Run summary](../data/processed/f3_v2/summary.json)

Within discovery, 383 eligible financial events appeared in 319 paired short-gap bridges with finance. The separate bridge diagnostics recorded 1,295 financial events in longer same-continuity gaps, 357 session boundaries across continuity breaks, and four financial events without a round anchor. The bridge diagnostics describe recorded events and delays, with unverified exposure and withdrawal settlement. [Bridge summary](../data/processed/f3_v2/financial_bridge_summary.csv)

## Interruption recovery and audit

The usage limit interrupted the three developer turns. The verified F3 v1 baseline and review were the last research checkpoint. The master checked 23 prior source and artifact hashes, confirmed the surviving F3 v2 files parsed, and ran the seven existing mining tests. The developers resumed only unfinished checks and integration work. The tokenization and F3 v1 sequence test command passed ten tests, and the runner test command passed four tests. Checkpoints and the single discovery profile were preserved. [Task checkpoints](research_status.md#f3-v2-implementation-assignments)

The independent auditor identified one significant reproducibility defect before the experiment. Variable timing and peak RSS appeared in the hashed scientific summary. The runner developer moved them into provenance, which holds run-specific telemetry outside deterministic artifact hashes. A targeted synthetic test produced identical output hashes under differing measurements. The independent auditor checked the corrected source and both published manifests. The bounded experiment ran once on the corrected implementation.

| Independent check | Result |
| --- | --- |
| Bounded-combination synthetic oracle | Matched 43,131 support masks, 26,808 ten-field scores and 420 rankings against independent combination and selection rules. |
| Candidate and result audit | Verified both manifests, 240 observation keys and split assignments, 55,331 candidate support rows, eight frozen portfolios and 192,000 score and denominator rows. Reproduced the exact v1 control presence comparison. |
| Raw-history checks | Independently reconstructed four histories, one per package and split combination. Matched token coverage, 3,200 scores across all ten fields and 11 financial bridge records. |
| Discovery stability | Independently reconstructed the ten-account profile and all ten 154-account subsample assignments. Checked the consistency of the 80 portfolio-replicate result records. |

The audit verdict is **pass for the bounded descriptive scope**. The novel raw calculations were spot-checked, and the auditor checked all artifact rows, recorded scores and denominator invariants. Full independent mining of every discovery replicate was outside the targeted audit. The original audited F3 v1 data, evidence and existing F0/F1 artifacts retained their hashes. [Independent audit scripts](../audit/f3_v2/) · [F3 v2 provenance](../data/processed/f3_v2/provenance.json)

Reproduce the independent checks against the existing bundles from the repository root.

```bash
PYTHONPATH=src .venv312/bin/python audit/f3_v2/oracle.py
PYTHONPATH=src .venv312/bin/python audit/f3_v2/panel_audit.py data/processed/f3_v2_profile data/processed/f3_v2
PYTHONPATH=src .venv312/bin/python audit/f3_v2/strata_audit.py data/processed/f3_v2_profile data/processed/f3_v2
```

## Computational performance and provenance

The ten-account discovery-only profile took 2.13 seconds end to end. Its longest mining job took 0.532 seconds with 78.9 MiB peak RSS. The bounded experiment took 49.52 seconds end to end and peaked at 297.3 MiB. All mining jobs stayed below the ten-minute and 2 GiB limits. The runner also enforced a conservative 2 GiB worker address-space limit. [Profile provenance](../data/processed/f3_v2_profile/provenance.json) · [Run provenance](../data/processed/f3_v2/provenance.json)

| Mining job | Wall seconds | Peak RSS |
| --- | ---: | ---: |
| Original contiguous | 0.69 | 217.0 MiB |
| Original bounded gap | 5.05 | 217.0 MiB |
| Extended contiguous | 1.20 | 216.9 MiB |
| Extended bounded gap | 10.00 | 217.6 MiB |

The working tree is based on Git `8d98b2f`. The published manifest records 46 hashed artifacts, source hashes, versions and the preserved input identities. The vocabulary SHA-256 is `1b7f27360f750a273be540d437ae6332a30f90d8593bc6733b18edcc17864eaf`. The experiment was not repeated after verification. [Operational commands](../README.md#descriptive-sequential-pattern-extension-f3-v2) · [Artifact manifest](../data/processed/f3_v2/provenance.json)

## Limits and F4 handoff

The approved v2 comparison covers one full-history panel and one 30-minute gap. Size and session length affect match opportunities. Financial-only motifs remain sparse at the approved support floor, and augmented global portfolios can be highly redundant. The application accounts had prior descriptive use in F3 v1. This evidence supports a bounded comparison of representations and scoring rules.

The verified shared sequence topology, preserved account split and aligned observation index are ready as inputs for a separately authorized F4 implementation. F4 fitting feasibility, state stability and coverage require the approved F4 checks when execution is authorized. AUD-01, AUD-02 and AUD-11 remain open for prospective work. [Approved F4 design](research_decisions.md#approved-descriptive-f4-experimental-design)
