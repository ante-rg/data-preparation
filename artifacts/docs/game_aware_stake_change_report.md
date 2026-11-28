# Game-aware stake-change analysis

On the locked 240-account Training pilot, stake changes were much more frequent across game switches than within games. The difference remained after comparing the same accounts within funding and prior-stake bands. Personal destination-game history was available for only 1,180 of 4,792 switches at the 20-observation minimum. Those histories show that some large changes landed inside the player's usual interquartile range for the destination game. These are descriptions of recorded behavior. [Approved design](research_decisions.md#approved-game-aware-stake-change-experiment)

## Cohort and F2 reconciliation

The scan resolved 697,402 events and 693,343 eligible rounds. It independently reconstructed 690,112 compatible adjacent pairs and 4,792 switches across 1,009 sessions and 220 accounts, matching the accepted F2 reference. Exact native Decimal comparisons distinguish increases, decreases and unchanged stakes. Bands and thresholds use the frozen unrounded EUR scale. Relative change requires a strictly positive previous stake. There were no zero current or previous stakes and no unavailable monetary or relative inputs among the compatible pairs. The synthetic checks cover zero stake and missing denominators. [F2 reconciliation](../data/processed/session_common/game-stake-v1/reconciliation.json)

| Funding and pair type | Pairs | Increases | Decreases | Any change |
|---|---:|---:|---:|---:|
| REAL within game | 418,793 | 5,753 | 5,529 | 2.69% |
| REAL switch | 3,107 | 1,099 | 1,217 | 74.54% |
| BONUS within game | 266,485 | 2,586 | 2,347 | 1.85% |
| BONUS switch | 1,685 | 482 | 698 | 70.03% |
| MIXED within game | 42 | 1 | 2 | 7.14% |
| MIXED switch | 0 | 0 | 0 | Unavailable |

Compatible pairs stay within authenticated gaming blocks. All 36 verified payloads in the six F2 families were authenticated at entry. This experiment uses the shared source resolver and the frozen FX snapshot.

## Change magnitudes and prior stake bands

| Funding and pair type | Median absolute EUR change among changed pairs | P90 absolute EUR change | Median relative magnitude | P90 relative magnitude |
|---|---:|---:|---:|---:|
| REAL within game | €0.50 | €15.20 | 62.0% | 400.0% |
| REAL switch | €0.40 | €46.37 | 66.7% | 733.3% |
| BONUS within game | €0.20 | €1.85 | 50.0% | 150.0% |
| BONUS switch | €0.19 | €10.00 | 60.0% | 200.0% |

These quantiles weight each pair equally and condition on nonzero change. Including unchanged stakes yields a median absolute change of zero within games for both REAL and BONUS. Among changed REAL switches, the median EUR magnitude falls from €0.40 by event to €0.20 by equal-account weighting. The aggregate tables include signed and magnitude distributions, all-pair and changed-pair results, joint absolute/relative bins, and P25, P50, P75, P90, P95 and P99. Each contributing account has unit mass within an equal-account distribution. Event quantiles use linear interpolation and account-weighted quantiles use the empirical inverse CDF. [Full distributions and thresholds](../data/processed/session_common/game-stake-v1/comparison.json)

In the €0.20 to below €0.50 band, the same 117 REAL accounts and 126 BONUS accounts contributed both pair types. Equal-account change rates went from 3.08% within game to 78.80% at switches for REAL, and from 2.63% to 77.33% for BONUS. This controls those composition dimensions within the pilot. Differences in game mix, timing and other context remain possible.

The tables retain all eight declared bands. The descriptive support flag requires 30 pairs and five accounts, an exploratory reporting convention. The zero band was empty. The BONUS switch band from €5 to below €10 contained 23 pairs. MIXED contributed 42 within-game pairs in total and no switches.

## Combined threshold sensitivity

Each rule uses inclusive boundaries on the absolute EUR and relative magnitudes. Directions are reported separately. Single-criterion counts require an observed failure of the other criterion. The tables separate unavailable counterparts and give pair, session and account counts, plus event and equal-account rates, by funding, band and switch status.

| EUR and relative minima | REAL within | REAL switch | BONUS within | BONUS switch |
|---|---:|---:|---:|---:|
| €0.20 and 25% | 8,463 (2.02%) | 1,483 (47.73%) | 2,655 (1.00%) | 560 (33.23%) |
| €0.50 and 50% | 4,954 (1.18%) | 929 (29.90%) | 1,108 (0.42%) | 294 (17.45%) |
| €1 and 50% | 4,237 (1.01%) | 741 (23.85%) | 714 (0.27%) | 202 (11.99%) |
| €2 and 100% | 1,643 (0.39%) | 297 (9.56%) | 208 (0.08%) | 72 (4.27%) |

At €1 and 50%, the 741 qualifying REAL switches comprised 381 increases and 360 decreases. The 202 BONUS switches split evenly. Another 123 REAL and 28 BONUS switches met only the EUR criterion, and 873 REAL and 634 BONUS switches met only the relative criterion. At a nonnegative stake, a decrease cannot exceed 100% in magnitude. Interpret the high relative cutoffs with that directional limit. The full output contains all 48 combinations per stratum. [Threshold tables](../data/processed/session_common/game-stake-v1/comparison.json)

## Destination-game history and persistence

| Funding | Switches | First observed game visit across all funding | No prior stake in same funding and game | At least 10 prior | At least 20 prior | At least 50 prior |
|---|---:|---:|---:|---:|---:|---:|
| REAL | 3,107 | 1,918 | 2,002 | 989 | 921 | 773 |
| BONUS | 1,685 | 1,228 | 1,333 | 298 | 259 | 198 |

Another 184 REAL and 93 BONUS switches had 1–19 prior same-funding stakes in the destination game. The personal reference uses eligible prior stakes strictly before the round in source order, including previous sessions. Its P25, median, P75, P90 and P95 use linear interpolation. The position statistic is the share of prior stakes at or below the current stake, so ties can produce a high percentile without exceeding the historical P95. The reference-median ratio and relative deviation require a positive median.

| Descriptive case at the switch | REAL | BONUS |
|---|---:|---:|
| Below €0.20 and at least 50% | 332 | 357 |
| At least €1 and at least 50% | 741 | 202 |
| At least €1 and 50%, inside prior destination P25–P75 | 127 | 24 |
| At least €1 and 50%, above prior destination P95 | 67 | 14 |
| First observed game visit | 1,918 | 1,228 |

The destination comparisons use at least 20 prior observations. Absolute and relative change from the previous round, deviation from the historical median, and position within the historical distribution are separate measurements. The joint tables distinguish direction and destination-history position. [Reference distributions and joint cases](../data/processed/session_common/game-stake-v1/reference_and_persistence.json)

| Funding | Complete 1-round windows (with reference) | Complete 5-round windows (with reference) | Complete 10-round windows (with reference) |
|---|---:|---:|---:|
| REAL | 3,107 (921) | 2,648 (810) | 2,442 (759) |
| BONUS | 1,685 (259) | 1,434 (240) | 1,323 (225) |

The 5- and 10-round windows were incomplete for 459 and 665 REAL switches and 251 and 362 BONUS switches, respectively. On the matched complete 10-round cohort, REAL P90 signed change from the pre-switch stake decreased from €0.50 on the first round to €0.39 using the window median. P90 signed deviation from the frozen destination median decreased from €1.00 to €0.77. Both BONUS P90 comparisons were nearly identical at the two window lengths within that cohort. Complete windows stop at game, funding or common block boundaries and keep the reference fixed immediately before the switch. Window coverage selects uninterrupted runs and the response descriptors are retrospective.

## Candidate rules for owner review

| Candidate | Coverage and limitation |
|---|---|
| **€0.20 and 25% for broad sensitivity** | Retains 47.73% of REAL switches and 33.23% of BONUS switches. Useful for measuring how much coverage comes from smaller EUR changes. |
| **€1 and 50% for larger changes** | Retains 23.85% of REAL switches and 11.99% of BONUS switches, covering 77 and 50 accounts. Keep increases and decreases separate. Retain the single-criterion counts to show how much each axis omits. |
| **€1 and 50% with destination-history context reported separately** | Among the larger switch changes, 127 REAL and 24 BONUS landed inside the prior IQR. Another 67 REAL and 14 BONUS exceeded the prior P95. Keep insufficient history as its own category. |

The candidates reflect descriptive coverage and would require separate outcome validation. The frozen EUR rate provides a nominal scale. Training coverage, limited switch history, sparse strata, record coverage and complete-window selection limit generalization. Recorded stakes alone do not establish game limits, intent or gambling-related harm.

## Possible methodological implications

- **F1** could report response changes separately within games and at switches, with optional frozen destination-game context and explicit missingness.
- **F2** game-aware monetary segmentation can serve as a sensitivity representation. The much higher switch change rate supports assessing game context, and the verified F2 coverage loss remains relevant when reviewing the primary representation.
- **F3** could compare separate switch and stake-change tokens against a combined token. Training-only support by funding and prior-stake band would determine which candidates can be studied in a separately authorized adaptation.
- **F4** could compare switch-aware sequence boundaries or context for monetary emissions, with explicit coverage and an approved design for fitting and evaluation.
- **Behavioral markers** could compare the listed rules by direction, reference coverage and retrospective persistence before proposing any prospective validation. AUD-01, AUD-02 and AUD-11 remain open.

## Reproduction and verification

Run with the pinned common environment and a fresh ignored output directory.

```bash
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  data/processed/session_common/.venv/bin/python -m gambling_research.runtime audit.game_stake_pilot \
  --out data/processed/session_common/game-stake-replay
```

The single Training pass and aggregation took 12.95 seconds with 496 MiB peak RSS. The output contains only aggregates and fingerprints. Four targeted tests passed in the common environment. The tests cover exact FX threshold boundaries, zero denominators, block and funding isolation, source-order references, future-append invariance, incomplete windows and account weighting. [Provenance and resource measurements](../data/processed/session_common/game-stake-v1/provenance.json)


The independent auditor replayed four deterministic locked Training histories from both packages, covering 22,683 events, 22,435 compatible pairs, 22,582 past-only references, 284 switches and 583 complete response windows. The oracle matched 1,296 sampled threshold, distribution and joint-bin checks and 1,296 full published threshold checks. An independent synthetic fixture verified the prepublication correction that uses the exact interpolated P25 for below-IQR classification. The audit authenticated all 36 F2 payloads and reported no material findings. Direct source verification covered the four sampled histories. [Independent verification](../reports/session_foundation/game_stake_independent_verification.json) · [Audit replay source](../audit/game_stake_oracle.py)

```bash
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 \
  data/processed/session_common/.venv/bin/python -m gambling_research.runtime audit.game_stake_oracle \
  --out /tmp/game-stake-verification.json
```
