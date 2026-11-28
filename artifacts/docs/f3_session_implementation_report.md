# Session-based F3 sequential-pattern experiment

26 November 2026

The bounded experiment publishes eight main and four stake-threshold sensitivity representations. Each contains 100 frozen patterns, 2,083 ordered session rows with 300 predictors, and 1,807 ordered eligible-link rows with 400 predictors. The state and transition coverage tables are documented in each generation’s dictionary. The exact locked Training pilot contributes 697,402 source events, 693,343 eligible rounds, 3,231 gaming blocks and 19 financial-only sessions. The 192 discovery accounts contribute 1,733 sessions. The 48 internal application accounts contribute 350 sessions. The owner retains the final representation decision. [Contract](f3_session_contract.md) · [Aggregate comparison](../reports/session_foundation/f3_session_comparison.json)

## Tokens and opportunities

The tokenizer retained 695,325 events. Rounds were 423,185 REAL, 269,655 BONUS and 503 MIXED. The 1,982 financial tokens comprise 1,235 deposits, 44 withdrawals, 547 bonus credits, 68 bonus debits and 88 free-spin payouts. Financial coverage includes 603 pre-round and 21 post-round edge events plus 22 retained events in financial-only sessions. Another 1,537 finance events were eligible by token definition outside the accepted activity envelopes. No in-envelope candidate had a missing, zero or ambiguous amount in this pilot. The tests cover each case.

The activity envelopes intersect 2,516 conservative continuity fragments, of which 2,251 contain retained events. Two gaming inactivity boundaries occurred in a compatible fragment. Contiguous motifs can span those boundaries. The 30-minute hop limit still applies to bounded-gap motifs. Of 19 financial-only sessions, three had evaluable opportunities under contiguous matching and two under bounded-gap matching. The same counts apply to global vocabularies, for which opportunities can determine that a motif is absent even when it requires gameplay. One hundred twenty-five retained session rows had no evaluable pattern count under contiguous matching and 129 under bounded-gap matching.

F3 reproduced 690,112 compatible adjacent round pairs and 4,792 game switches in 1,009 sessions and 220 accounts. Game comparison was unavailable at 3,231 rounds. The combined primary rule retained 943 switches, including 741 REAL and 202 BONUS. Sensitivity retained 2,043, including 1,483 REAL and 560 BONUS. Both directions and every funding total match the earlier game-aware analysis. There were 45,596 unavailable pace-ratio classifications and 2,230 unavailable timestamp-tie classifications. Offset order, continuity, native arithmetic and fixed FX are covered in the source replay. [Game-aware reference](game_aware_stake_change_report.md) · [Per-variant analytics](../data/processed/session_common/f3-session-v1/comparative_analysis.json)

## Vocabulary and matrix results

Each cell count below refers to one pattern on one session or link. Positive presence and null presence are shown separately. Zero is the remaining part of the full state or link denominator for that metric. Category counts are in round-only, mixed gameplay-finance and finance-only order. The stability column is median Jaccard overlap with the main discovery selection across ten fixed 80% discovery subsamples.

| Variant | Qualified | Categories | Distinct discovery support vectors | Stability | Positive / null presence | Application positive / null presence | Appearances / disappearances |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| F3-A1 | 346 | 97 / 3 / 0 | 69 | 0.961 | 57,386 / 16,725 | 9,406 / 2,185 | 20,582 / 21,997 |
| F3-A2 | 346 | 67 / 30 / 3 | 70 | 0.951 | 53,242 / 16,253 | 8,956 / 2,097 | 18,046 / 19,560 |
| F3-A3 | 625 | 100 / 0 / 0 | 35 | 0.961 | 70,414 / 17,021 | 11,577 / 2,230 | 24,169 / 25,337 |
| F3-A4 | 625 | 66 / 30 / 4 | 44 | 0.932 | 56,292 / 16,636 | 9,108 / 2,153 | 20,345 / 20,634 |
| F3-B1 | 3,675 | 100 / 0 / 0 | 19 | 0.852 | 99,196 / 18,579 | 14,802 / 2,441 | 26,519 / 24,218 |
| F3-B1-S | 3,679 | 100 / 0 / 0 | 19 | 0.852 | 99,196 / 18,579 | 14,802 / 2,441 | 26,519 / 24,218 |
| F3-B2 | 3,675 | 67 / 30 / 3 | 32 | 0.942 | 80,363 / 18,867 | 12,349 / 2,502 | 20,233 / 18,858 |
| F3-B2-S | 3,679 | 67 / 30 / 3 | 32 | 0.942 | 80,363 / 18,867 | 12,349 / 2,502 | 20,233 / 18,858 |
| F3-B3 | 7,285 | 100 / 0 / 0 | 10 | 0.923 | 106,805 / 19,100 | 16,187 / 2,543 | 25,968 / 23,112 |
| F3-B3-S | 7,316 | 100 / 0 / 0 | 10 | 0.923 | 106,805 / 19,100 | 16,187 / 2,543 | 25,968 / 23,112 |
| F3-B4 | 7,285 | 66 / 30 / 4 | 22 | 0.923 | 85,255 / 19,388 | 13,327 / 2,614 | 21,265 / 20,333 |
| F3-B4-S | 7,316 | 66 / 30 / 4 | 22 | 0.923 | 85,255 / 19,388 | 13,327 / 2,614 | 21,265 / 20,333 |

- **Base and extended.** Adding modifiers increased primary qualified candidates from 346 to 3,675 for contiguous mining and from 625 to 7,285 for bounded gaps. Matched base/extended selections share 12 to 26 motifs. F3-B3 has 10 distinct discovery support vectors and 2,679 presence-feature pairs with absolute correlation at least 0.90. F3-A3 has 35 distinct support vectors and 308 such pairs. Extended motifs had more confirmed presence cells and more unresolved absence than the corresponding base selections. No frozen pattern used GAME_SWITCH, despite its 4,792 observed events.
- **Contiguous and bounded gaps.** The two matching rules share 75 to 90 motifs within a fixed primary tokenization and selection. Bounded gaps generated more qualified candidates and confirmed more positive presence cells in all matched comparisons. The bounded-gap rule can skip retained events with short elapsed hops and can make some structurally contiguous starts unavailable when the elapsed hop exceeds 30 minutes.
- **Global and category.** Category portfolios retain 30 mixed motifs and three contiguous or four bounded-gap finance-only motifs. The global vocabularies retain three mixed motifs in F3-A1, and none in the other main variants. For extended bounded gaps the portfolio increased distinct support vectors from 10 to 22 and decreased the number of presence-feature pairs with absolute correlation at least 0.90 from 2,679 to 1,389. Each global/category pair shares 66 to 70 motifs.
- **Primary and sensitivity.** The alternative cutoff yielded four more qualified contiguous candidates and 31 more qualified bounded-gap candidates. In every comparison, the paired frozen vocabulary files and all four corresponding Parquet files are byte-identical. Candidate evidence, threshold configuration and publication manifests remain distinct.

Each variant's `analysis.json` contains discovery support, motif lengths, funding positions, finance coverage, modifiers, category assignments, subsample inclusion and support-vector redundancy. It also includes state and transition availability, zeros, constant and all-null columns, distributions, pairwise-complete correlations, account/session prevalence, confirmed appearance/disappearance and transition endpoint coverage. The aggregate includes all 66 pairwise vocabulary overlaps and separate discovery and application summaries. State columns had no all-null or constant columns on the whole ordered panel. The comparison describes observed motifs. A causal, clinical or prospective interpretation requires separate evidence.

## Resources and recovery

The 10-account discovery profile resolved 29,724 events and 29,556 rounds in 122 sessions. The slowest profile mining job took 0.513 seconds, with 140.1 MiB maximum peak RSS across jobs. Profile tokens occupied 235,219 bytes. The full discovery and application checkpoints occupy 5,273,464 compressed bytes. Each mining job stayed inside the 600-second wall clock and 2 GiB RSS limits.

| Full discovery job | Observed candidates | Qualified candidates | Wall seconds | Peak RSS MiB | Compressed evidence bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| base-bounded-gap | 3,174 | 625 | 4.961 | 271.9 | 31,531 |
| base-contiguous | 1,281 | 346 | 0.677 | 272.2 | 19,773 |
| primary-bounded-gap | 32,612 | 7,285 | 9.772 | 272.0 | 249,217 |
| primary-contiguous | 12,031 | 3,675 | 1.169 | 272.1 | 117,986 |
| sensitivity-bounded-gap | 32,814 | 7,316 | 9.761 | 272.2 | 250,769 |
| sensitivity-contiguous | 12,108 | 3,679 | 1.139 | 272.4 | 118,654 |

Original token preparation took about 12.1 seconds across discovery and application. The original mining workers took 27.5 seconds in total. After vocabulary freeze, reference reconciliation stopped because the pinned threshold table serializes thresholds as strings. Decimal decoding fixed the reference read. The compatibility receipt authenticates the original runner and all unchanged checkpoint sources. Publication resumed from the completed checkpoints without reading Training histories or rerunning mining. Continuation through score, publication and verified read-back took 49.1 seconds at 861.7 MiB peak RSS. The twelve generation payloads occupy 75.5 MB. [Profile](../data/processed/session_common/f3-session-v1/resource_profile.json) · [Compatibility receipt](../data/processed/session_common/f3-session-v1/checkpoint_compatibility.json) · [Continuation telemetry](../data/processed/session_common/f3-session-v1/run_resources.json)

The internal partition SHA-256 is `ad4476dd00129c6025da9f794d23fdc63157ae62e5401f37bbc80ece862c8bec`. The frozen vocabulary checkpoint SHA-256 is `2653a04021c9f48666026a8e6a118827d9afcbd6910e4ba24af5d1b086696eb7`. The comparison SHA-256 is `0a70b2df81a71aa5dec6d27e740c7a9552b2551a7b205cd59394d604856c6fef`. Every variant manifest links its exact common generation, locked split, Training roster, internal partition, frozen FX, source code, token checkpoints, candidate evidence and vocabulary. F0, F1, F2, the game-aware experiment and both legacy F3 references retain their pinned fingerprints.

## Verification

The focused regressions passed 70 tests. The combined test run passed 416 cases with four optional native F4 cases skipped. All 14 F4 model tests passed separately with the preserved optional dependencies. [Integration log](../data/processed/session_common/f3-session-v1/integration_tests.txt) · [Optional model regressions](../data/processed/session_common/f3-session-v1/optional_f4_regressions.txt)


The independent auditor passed the bounded scope. The direct replay used four locked Training accounts, one per package and internal partition. It reconstructed 13,695 source events, 13,593 eligible rounds and 39 sessions. The audit checked 94,020 persisted candidate masks, 22,830 sampled raw support memberships, both selection policies, all twelve vocabularies, ten stability replicates per variant and 66 vocabulary overlaps. It checked 93,360 ordered keys and 16,172,400 predictor cells across the published tables, including signed changes and null/endpoint invariants. The audit also reconciled 280,800 sampled frozen score and coverage cells, 25,200 analytical distributions, 252 correlation summaries, 144 aggregate token fields and 84 published F3 payload fingerprints. Direct raw verification is bounded to the four sampled histories. [Independent evidence](../reports/session_foundation/f3_session_independent_verification.json) · [Oracle](../audit/f3_session_oracle.py)

The analysis uses the supplied retrospective activity clock and one exact Training pilot. Session and account prevalence depend on observations and opportunities. Application provides an internal descriptive transfer check. AUD-01, AUD-02 and AUD-11 remain open. [Reproduction commands](../README.md#session-based-f3-sequential-pattern-experiment)


## Files relative to the starting checkpoint

### Source code

- Created `audit/f3_session_pilot.py`.
- Created `src/gambling_research/features/f3_session_tokens.py`.
- Created `src/gambling_research/features/f3_session_mining.py`.
- Created `src/gambling_research/features/f3_session_matrices.py`.
- Created `src/gambling_research/features/f3_session_analysis.py`.

### Tests

- Created `tests/test_f3_session_tokens.py`.
- Created `tests/test_f3_session_mining.py`.
- Created `tests/test_f3_session_matrices.py`.

### Configuration

None.

### Documentation

- Modified `README.md`.
- Modified `README_AGENTS.md`.
- Modified `docs/research_decisions.md`.
- Modified `docs/research_status.md`.
- Created `docs/f3_session_contract.md`.
- Created `docs/f3_session_implementation_report.md`.

### Independent audit evidence

- Created `audit/f3_session_oracle.py`.
- Created `reports/session_foundation/f3_session_independent_verification.json`.

### Generated artifacts

- Created `reports/session_foundation/f3_session_comparison.json`.

The following created paths are relative to `data/processed/session_common/f3-session-v1/`. The inventory includes generation pointers and publication locks.

```text
.publication.lock
F3-A1/.current
F3-A1/.generations/8523ee11ed334c58a45a3d935b63549c/analysis.json
F3-A1/.generations/8523ee11ed334c58a45a3d935b63549c/feature_dictionary.json
F3-A1/.generations/8523ee11ed334c58a45a3d935b63549c/provenance.json
F3-A1/.generations/8523ee11ed334c58a45a3d935b63549c/provenance.sha256
F3-A1/.generations/8523ee11ed334c58a45a3d935b63549c/state_coverage.parquet
F3-A1/.generations/8523ee11ed334c58a45a3d935b63549c/states.parquet
F3-A1/.generations/8523ee11ed334c58a45a3d935b63549c/transition_coverage.parquet
F3-A1/.generations/8523ee11ed334c58a45a3d935b63549c/transitions.parquet
F3-A1/.generations/8523ee11ed334c58a45a3d935b63549c/vocabulary.json
F3-A1/.publication.lock
F3-A2/.current
F3-A2/.generations/6d20838c38854b1892ccd799ff74dfdb/analysis.json
F3-A2/.generations/6d20838c38854b1892ccd799ff74dfdb/feature_dictionary.json
F3-A2/.generations/6d20838c38854b1892ccd799ff74dfdb/provenance.json
F3-A2/.generations/6d20838c38854b1892ccd799ff74dfdb/provenance.sha256
F3-A2/.generations/6d20838c38854b1892ccd799ff74dfdb/state_coverage.parquet
F3-A2/.generations/6d20838c38854b1892ccd799ff74dfdb/states.parquet
F3-A2/.generations/6d20838c38854b1892ccd799ff74dfdb/transition_coverage.parquet
F3-A2/.generations/6d20838c38854b1892ccd799ff74dfdb/transitions.parquet
F3-A2/.generations/6d20838c38854b1892ccd799ff74dfdb/vocabulary.json
F3-A2/.publication.lock
F3-A3/.current
F3-A3/.generations/1a76c070bf9346e9b8888d7259fd9a75/analysis.json
F3-A3/.generations/1a76c070bf9346e9b8888d7259fd9a75/feature_dictionary.json
F3-A3/.generations/1a76c070bf9346e9b8888d7259fd9a75/provenance.json
F3-A3/.generations/1a76c070bf9346e9b8888d7259fd9a75/provenance.sha256
F3-A3/.generations/1a76c070bf9346e9b8888d7259fd9a75/state_coverage.parquet
F3-A3/.generations/1a76c070bf9346e9b8888d7259fd9a75/states.parquet
F3-A3/.generations/1a76c070bf9346e9b8888d7259fd9a75/transition_coverage.parquet
F3-A3/.generations/1a76c070bf9346e9b8888d7259fd9a75/transitions.parquet
F3-A3/.generations/1a76c070bf9346e9b8888d7259fd9a75/vocabulary.json
F3-A3/.publication.lock
F3-A4/.current
F3-A4/.generations/1aa64aab26304bea88b6529c22ca0139/analysis.json
F3-A4/.generations/1aa64aab26304bea88b6529c22ca0139/feature_dictionary.json
F3-A4/.generations/1aa64aab26304bea88b6529c22ca0139/provenance.json
F3-A4/.generations/1aa64aab26304bea88b6529c22ca0139/provenance.sha256
F3-A4/.generations/1aa64aab26304bea88b6529c22ca0139/state_coverage.parquet
F3-A4/.generations/1aa64aab26304bea88b6529c22ca0139/states.parquet
F3-A4/.generations/1aa64aab26304bea88b6529c22ca0139/transition_coverage.parquet
F3-A4/.generations/1aa64aab26304bea88b6529c22ca0139/transitions.parquet
F3-A4/.generations/1aa64aab26304bea88b6529c22ca0139/vocabulary.json
F3-A4/.publication.lock
F3-B1/.current
F3-B1/.generations/a4661bbf0b984e9ea564fff7dfc217c7/analysis.json
F3-B1/.generations/a4661bbf0b984e9ea564fff7dfc217c7/feature_dictionary.json
F3-B1/.generations/a4661bbf0b984e9ea564fff7dfc217c7/provenance.json
F3-B1/.generations/a4661bbf0b984e9ea564fff7dfc217c7/provenance.sha256
F3-B1/.generations/a4661bbf0b984e9ea564fff7dfc217c7/state_coverage.parquet
F3-B1/.generations/a4661bbf0b984e9ea564fff7dfc217c7/states.parquet
F3-B1/.generations/a4661bbf0b984e9ea564fff7dfc217c7/transition_coverage.parquet
F3-B1/.generations/a4661bbf0b984e9ea564fff7dfc217c7/transitions.parquet
F3-B1/.generations/a4661bbf0b984e9ea564fff7dfc217c7/vocabulary.json
F3-B1/.publication.lock
F3-B1-S/.current
F3-B1-S/.generations/c2021872b1de42f68f1cd9bae2c1efa6/analysis.json
F3-B1-S/.generations/c2021872b1de42f68f1cd9bae2c1efa6/feature_dictionary.json
F3-B1-S/.generations/c2021872b1de42f68f1cd9bae2c1efa6/provenance.json
F3-B1-S/.generations/c2021872b1de42f68f1cd9bae2c1efa6/provenance.sha256
F3-B1-S/.generations/c2021872b1de42f68f1cd9bae2c1efa6/state_coverage.parquet
F3-B1-S/.generations/c2021872b1de42f68f1cd9bae2c1efa6/states.parquet
F3-B1-S/.generations/c2021872b1de42f68f1cd9bae2c1efa6/transition_coverage.parquet
F3-B1-S/.generations/c2021872b1de42f68f1cd9bae2c1efa6/transitions.parquet
F3-B1-S/.generations/c2021872b1de42f68f1cd9bae2c1efa6/vocabulary.json
F3-B1-S/.publication.lock
F3-B2/.current
F3-B2/.generations/ddd00efee58d4c139e21c01d828a0a61/analysis.json
F3-B2/.generations/ddd00efee58d4c139e21c01d828a0a61/feature_dictionary.json
F3-B2/.generations/ddd00efee58d4c139e21c01d828a0a61/provenance.json
F3-B2/.generations/ddd00efee58d4c139e21c01d828a0a61/provenance.sha256
F3-B2/.generations/ddd00efee58d4c139e21c01d828a0a61/state_coverage.parquet
F3-B2/.generations/ddd00efee58d4c139e21c01d828a0a61/states.parquet
F3-B2/.generations/ddd00efee58d4c139e21c01d828a0a61/transition_coverage.parquet
F3-B2/.generations/ddd00efee58d4c139e21c01d828a0a61/transitions.parquet
F3-B2/.generations/ddd00efee58d4c139e21c01d828a0a61/vocabulary.json
F3-B2/.publication.lock
F3-B2-S/.current
F3-B2-S/.generations/87aab0ceb7d441c8b0e0bf5351bc0437/analysis.json
F3-B2-S/.generations/87aab0ceb7d441c8b0e0bf5351bc0437/feature_dictionary.json
F3-B2-S/.generations/87aab0ceb7d441c8b0e0bf5351bc0437/provenance.json
F3-B2-S/.generations/87aab0ceb7d441c8b0e0bf5351bc0437/provenance.sha256
F3-B2-S/.generations/87aab0ceb7d441c8b0e0bf5351bc0437/state_coverage.parquet
F3-B2-S/.generations/87aab0ceb7d441c8b0e0bf5351bc0437/states.parquet
F3-B2-S/.generations/87aab0ceb7d441c8b0e0bf5351bc0437/transition_coverage.parquet
F3-B2-S/.generations/87aab0ceb7d441c8b0e0bf5351bc0437/transitions.parquet
F3-B2-S/.generations/87aab0ceb7d441c8b0e0bf5351bc0437/vocabulary.json
F3-B2-S/.publication.lock
F3-B3/.current
F3-B3/.generations/dc3bc7ea08874b35abf0a369b082f225/analysis.json
F3-B3/.generations/dc3bc7ea08874b35abf0a369b082f225/feature_dictionary.json
F3-B3/.generations/dc3bc7ea08874b35abf0a369b082f225/provenance.json
F3-B3/.generations/dc3bc7ea08874b35abf0a369b082f225/provenance.sha256
F3-B3/.generations/dc3bc7ea08874b35abf0a369b082f225/state_coverage.parquet
F3-B3/.generations/dc3bc7ea08874b35abf0a369b082f225/states.parquet
F3-B3/.generations/dc3bc7ea08874b35abf0a369b082f225/transition_coverage.parquet
F3-B3/.generations/dc3bc7ea08874b35abf0a369b082f225/transitions.parquet
F3-B3/.generations/dc3bc7ea08874b35abf0a369b082f225/vocabulary.json
F3-B3/.publication.lock
F3-B3-S/.current
F3-B3-S/.generations/7404b3c0a49d4667ae3f77d6be933df0/analysis.json
F3-B3-S/.generations/7404b3c0a49d4667ae3f77d6be933df0/feature_dictionary.json
F3-B3-S/.generations/7404b3c0a49d4667ae3f77d6be933df0/provenance.json
F3-B3-S/.generations/7404b3c0a49d4667ae3f77d6be933df0/provenance.sha256
F3-B3-S/.generations/7404b3c0a49d4667ae3f77d6be933df0/state_coverage.parquet
F3-B3-S/.generations/7404b3c0a49d4667ae3f77d6be933df0/states.parquet
F3-B3-S/.generations/7404b3c0a49d4667ae3f77d6be933df0/transition_coverage.parquet
F3-B3-S/.generations/7404b3c0a49d4667ae3f77d6be933df0/transitions.parquet
F3-B3-S/.generations/7404b3c0a49d4667ae3f77d6be933df0/vocabulary.json
F3-B3-S/.publication.lock
F3-B4/.current
F3-B4/.generations/e05d8d0dc4d545f4a96a969255329f4d/analysis.json
F3-B4/.generations/e05d8d0dc4d545f4a96a969255329f4d/feature_dictionary.json
F3-B4/.generations/e05d8d0dc4d545f4a96a969255329f4d/provenance.json
F3-B4/.generations/e05d8d0dc4d545f4a96a969255329f4d/provenance.sha256
F3-B4/.generations/e05d8d0dc4d545f4a96a969255329f4d/state_coverage.parquet
F3-B4/.generations/e05d8d0dc4d545f4a96a969255329f4d/states.parquet
F3-B4/.generations/e05d8d0dc4d545f4a96a969255329f4d/transition_coverage.parquet
F3-B4/.generations/e05d8d0dc4d545f4a96a969255329f4d/transitions.parquet
F3-B4/.generations/e05d8d0dc4d545f4a96a969255329f4d/vocabulary.json
F3-B4/.publication.lock
F3-B4-S/.current
F3-B4-S/.generations/610aeb757ecb4f8783789d63a55c2e23/analysis.json
F3-B4-S/.generations/610aeb757ecb4f8783789d63a55c2e23/feature_dictionary.json
F3-B4-S/.generations/610aeb757ecb4f8783789d63a55c2e23/provenance.json
F3-B4-S/.generations/610aeb757ecb4f8783789d63a55c2e23/provenance.sha256
F3-B4-S/.generations/610aeb757ecb4f8783789d63a55c2e23/state_coverage.parquet
F3-B4-S/.generations/610aeb757ecb4f8783789d63a55c2e23/states.parquet
F3-B4-S/.generations/610aeb757ecb4f8783789d63a55c2e23/transition_coverage.parquet
F3-B4-S/.generations/610aeb757ecb4f8783789d63a55c2e23/transitions.parquet
F3-B4-S/.generations/610aeb757ecb4f8783789d63a55c2e23/vocabulary.json
F3-B4-S/.publication.lock
candidates-discovery-base-bounded-gap/evidence.jsonl.gz
candidates-discovery-base-bounded-gap/manifest.json
candidates-discovery-base-contiguous/evidence.jsonl.gz
candidates-discovery-base-contiguous/manifest.json
candidates-discovery-primary-bounded-gap/evidence.jsonl.gz
candidates-discovery-primary-bounded-gap/manifest.json
candidates-discovery-primary-contiguous/evidence.jsonl.gz
candidates-discovery-primary-contiguous/manifest.json
candidates-discovery-sensitivity-bounded-gap/evidence.jsonl.gz
candidates-discovery-sensitivity-bounded-gap/manifest.json
candidates-discovery-sensitivity-contiguous/evidence.jsonl.gz
candidates-discovery-sensitivity-contiguous/manifest.json
candidates-profile-base-bounded-gap/evidence.jsonl.gz
candidates-profile-base-bounded-gap/manifest.json
candidates-profile-base-contiguous/evidence.jsonl.gz
candidates-profile-base-contiguous/manifest.json
candidates-profile-primary-bounded-gap/evidence.jsonl.gz
candidates-profile-primary-bounded-gap/manifest.json
candidates-profile-primary-contiguous/evidence.jsonl.gz
candidates-profile-primary-contiguous/manifest.json
candidates-profile-sensitivity-bounded-gap/evidence.jsonl.gz
candidates-profile-sensitivity-bounded-gap/manifest.json
candidates-profile-sensitivity-contiguous/evidence.jsonl.gz
candidates-profile-sensitivity-contiguous/manifest.json
checkpoint_compatibility.json
comparative_analysis.json
frozen_vocabularies.json
integration_tests.txt
internal_split.json
optional_f4_regressions.txt
prepublication_runner.py
publication-F3-A1.json
publication-F3-A2.json
publication-F3-A3.json
publication-F3-A4.json
publication-F3-B1-S.json
publication-F3-B1.json
publication-F3-B2-S.json
publication-F3-B2.json
publication-F3-B3-S.json
publication-F3-B3.json
publication-F3-B4-S.json
publication-F3-B4.json
resource_profile.json
resources-F3-A1.json
resources-F3-A2.json
resources-F3-A3.json
resources-F3-A4.json
resources-F3-B1-S.json
resources-F3-B1.json
resources-F3-B2-S.json
resources-F3-B2.json
resources-F3-B3-S.json
resources-F3-B3.json
resources-F3-B4-S.json
resources-F3-B4.json
run_resources.json
tokens-application/evidence.jsonl.gz
tokens-application/manifest.json
tokens-discovery/evidence.jsonl.gz
tokens-discovery/manifest.json
tokens-profile/evidence.jsonl.gz
tokens-profile/manifest.json
```

### Deletions

None.
