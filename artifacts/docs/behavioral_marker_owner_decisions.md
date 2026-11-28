# Behavioral markers and thresholds · Owner decisions

Phase A gives provisional definitions and bounded Training evidence for review. The original F1 remains the control and game-aware F1 remains a separate candidate. F0–F4 retain independent representations. Every concrete candidate has a decision card with its exact source, thresholds, minimum evidence, counts, account support, stability, overlap and limitations. The tables below use selected reporting references to make the owner choices readable. [Design](behavioral_marker_design.md) · [Threshold analysis](behavioral_marker_threshold_analysis.md) · [Complete decision cards](../data/processed/session_common/behavioral-markers-phase-a-reviewed-v1/aggregate/decision_cards.json)

Counts are **positive / negative / unresolved**, followed by the number of contributing accounts in parentheses. State and transition denominators differ. Game history rows count matched destination opportunities. The complete cards propose 168 definitions ready for approval, 257 with multiple viable candidates, 96 with insufficient support, 50 to defer for larger Training calibration, 36 redundant on this pilot and 14 semantically unsupported.

## F0 · Recorded session aggregates

| Concept and reporting rule | Discovery | Application | Proposed disposition and owner decision |
| --- | ---: | ---: | --- |
| Long session, elapsed activity ≥15 min | 795 / 938 / 0 (192) | 163 / 187 / 0 (48) | **Multiple viable candidates.** Review 15/30/60 min and weighted tails. Choose elapsed activity as the estimand if periods without gaming belong in the measure. |
| High play intensity, REAL rounds per elapsed activity minute ≥6 | 530 / 268 / 935 (140) | 106 / 87 / 157 (42) | **Multiple viable candidates.** Choose the minimum rounds and compare 6/12/30 per minute with discovery tails. Require positive elapsed time. |
| High typical stake, REAL median ≥€1 | 172 / 688 / 873 (143) | 69 / 133 / 148 (42) | **Multiple viable candidates.** Choose mean or median, nominal EUR or a separate personal comparison, and round support. The mean yields 207 and 73 positives at the same cutoff. |
| Duration increase, ≥15 min and ≥25% | 328 / 1,079 / 103 (171) | 57 / 229 / 11 (42) | **Multiple viable candidates.** Select absolute, positive-origin-relative or the conjunctive comparison. Compare the larger 30 min and 50% candidate. |
| Duration decrease, ≤−15 min and ≤−25% | 406 / 1,001 / 103 (171) | 85 / 201 / 11 (42) | **Multiple viable candidates.** Select the downward band independently under the same endpoint rules. |
| Mean stake increase, REAL ≥10% | 198 / 324 / 988 (94) | 53 / 69 / 175 (30) | **Multiple viable candidates.** Compare 10/25/50%, signed EUR changes and the separately controlled F1 links. |
| Mean stake decrease, REAL ≤−10% | 261 / 261 / 988 (94) | 55 / 67 / 175 (30) | **Multiple viable candidates.** Choose the downward band with finite funding-specific endpoints and a positive relative origin. |
| Adjacent pace increase, REAL ≥10% | 215 / 243 / 1,052 (91) | 50 / 59 / 188 (30) | **Multiple viable candidates.** Choose an envelope-based rate threshold. Both endpoints need valid round-rate denominators. |
| Adjacent pace decrease, REAL ≤−10% | 188 / 270 / 1,052 (91) | 48 / 61 / 188 (30) | **Multiple viable candidates.** Choose the downward band. Compare with the trigger-conditioned F1 concept on compatible keys. |

## F1 · Loss, wins, financial relations and game-aware changes

| Concept and reporting rule | Discovery | Application | Proposed disposition and owner decision |
| --- | ---: | ---: | --- |
| Observed REAL loss streak ≥3 | 736 / 124 / 873 (143) | 179 / 23 / 148 (42) | **Multiple viable candidates.** Compare 3/5/10 rounds and discovery tails. The maximum summarizes admitted runs, with right-censored positives retained. |
| Significant REAL win at 10× gross payout | 544 / 316 / 873 (143) | 127 / 75 / 148 (42) | **Ready for owner approval.** Retain or defer the established positive-stake 10× rule. Keep any qualifying F3 motif as a separate ordered concept. |
| REAL deposit after observed loss | 178 / 676 / 879 (143) | 38 / 159 / 153 (42) | **Multiple viable candidates.** Choose one versus a two- or five-round observed prefix. The bound for five gives 147 discovery positives and seven additional unresolved rows. |
| BONUS credit after observed loss | 29 / 1,049 / 655 (175) | 6 / 186 / 158 (40) | **Multiple viable candidates.** Choose minimum observed prefix and retain bonus-credit ambiguity and deposit resets. |
| Adjacent REAL deposit after origin loss | 265 / 426 / 819 (115) | 50 / 110 / 137 (35) | **Multiple viable candidates.** Choose prefix length within the exact common link and accepted stop rules. |
| Adjacent BONUS credit after origin loss | 285 / 455 / 770 (146) | 43 / 76 / 178 (33) | **Multiple viable candidates.** Choose minimum observed terminal prefix and keep unresolved relevant bonus evidence. The relation measures chronology. |
| Post-loss stake response, REAL unrestricted mean >0 | 453 / 233 / 1,047 (132) | 128 / 37 / 185 (41) | **Multiple viable candidates.** Choose a mean band and one or three complete windows, or a separate existential signed response. Strict same-game existential yields 440 and 118 positives with zero confirmed negatives. Defer such an absence rule if exhaustive trigger coverage is too sparse. |
| Post-win stake response, REAL unrestricted mean >0 | 226 / 309 / 1,198 (130) | 63 / 60 / 227 (40) | **Multiple viable candidates.** Compare unrestricted, strict and composition-controlled means and exact individual sign. Strict same-game existential gives 200 / 253 / 1,280 and 57 / 46 / 247. Individual positive-magnitude thresholds are **semantically unsupported** without per-trigger magnitudes. |
| Observed REAL monetary stake movement | 623 / 138 / 972 (138) | 159 / 30 / 161 (42) | **Ready for owner approval.** Decide whether observed native sign change is useful alongside game-conditioned movements. |
| SAME_GAME REAL stake increase | 468 / 293 / 972 (138) | 129 / 60 / 161 (42) | **Ready for owner approval.** Review exact increase with at least one comparable pair or the five-pair sensitivity. Event-level relative bands need per-pair magnitudes. |
| SAME_GAME REAL stake decrease | 513 / 248 / 972 (138) | 134 / 55 / 161 (42) | **Ready for owner approval.** Preserve the downward concept independently. Both directions can coexist across different pairs. |
| CROSS_GAME REAL increase, inclusive €1 and 50% | 106 / 370 / 1,257 (118) | 30 / 84 / 236 (40) | **Multiple viable candidates.** Compare both axes with €0.20 and 25%, which gives 206 and 59 positives. Choose comparable-pair support. |
| CROSS_GAME REAL decrease, inclusive €1 and 50% | 117 / 359 / 1,257 (118) | 39 / 75 / 236 (40) | **Multiple viable candidates.** The €0.20 and 25% band gives 244 and 66 positives. Retain direction and single-axis statuses. |
| Observed REAL game switch within a block | 476 / 285 / 972 (138) | 114 / 75 / 161 (42) | **Ready for owner approval.** Decide whether to retain the exact observed game identity change. |
| REAL loss-triggered pace increase / decrease | 620 / 33 / 1,080 (132) and 33 / 620 / 1,080 (132) | 146 / 11 / 193 (41) and 11 / 146 / 193 (41) | **Multiple viable candidates.** Choose trigger, signed band and paired before/after clock. The comparable response uses the established ten-round windows. |
| Adjacent change in REAL loss-triggered pace, increase / decrease | 158 / 177 / 1,175 (77) and 177 / 158 / 1,175 (77) | 40 / 34 / 223 (27) and 34 / 40 / 223 (27) | **Multiple viable candidates.** Choose whether paired response intensity differences add information to the F0 link comparison. |
| REAL composition shift, disjoint played game sets | 266 / 256 / 988 (94) | 47 / 75 / 175 (30) | **Multiple viable candidates.** Choose zero overlap or a partial-overlap band. Require observed funding-specific play at both endpoints. |
| REAL game-controlled adjacent increase / decrease | 115 / 141 / 1,254 (65) and 113 / 143 / 1,254 (65) | 30 / 45 / 222 (23) and 39 / 36 / 222 (23) | **Multiple viable candidates.** Choose a positive weighted origin, a magnitude band and the structural, 50% or 80% shared-round coverage floor. Preserve origin weights within the intersection. |

## F2 · Selected normalized characteristics

| Concept and reporting rule | Discovery | Application | Proposed disposition and owner decision |
| --- | ---: | ---: | --- |
| F2-A2 REAL normalized stake-change step fraction, one run, ≥0.75 | 0 / 581 / 1,152 (124) | 5 / 137 / 208 (41) | **Multiple viable candidates.** Compare weighting and support with the discovery-calibrated alternatives. Defer a fixed 0.75 tail if its sparse support is inadequate. The statistic is defined on consecutive normalized values. |
| F2-A2 REAL normalized stake forecast-error dispersion ≥0.75 | 160 / 422 / 1,151 (124) | 46 / 97 / 207 (41) | **Multiple viable candidates.** Choose the narrower normalized forecast-error interpretation, coverage and variant, or defer the broader EUR variability concept as **semantically unsupported**. |
| Adjacent REAL forecast-error dispersion increase / decrease of at least 0.25 | 65 / 214 / 1,231 (71) and 41 / 238 / 1,231 (71) | 11 / 54 / 232 (22) and 15 / 50 / 232 (22) | **Multiple viable candidates.** Choose paired coverage, signed band and segmentation. Retain the six representation comparisons. MIXED calibration has **insufficient support**. |

## F3 · Frozen motif signals

| Named example | Discovery | Application | Proposed disposition and owner decision |
| --- | ---: | ---: | --- |
| F3-B1 BONUS loss then 10× win, present | 616 / 1,006 / 111 (192) | 99 / 237 / 14 (48) | **Ready for owner approval.** Choose whether to retain the ordered motif and structural-start minimum. Presence is the published numerical feature. |
| Same motif appears | 253 / 1,084 / 173 (169) | 44 / 230 / 23 (42) | **Ready for owner approval.** Choose whether absent-to-present adds a meaningful endpoint comparison. |
| Same motif disappears | 255 / 1,082 / 173 (169) | 47 / 227 / 23 (42) | **Ready for owner approval.** Choose whether present-to-absent adds complementary endpoint evidence. |
| F3-A2 deposit then bonus credit, present | 36 / 1,586 / 111 (192) | 11 / 325 / 14 (48) | **Ready for owner approval.** Decide whether the finance-event motif supplies adequate rare-event support. Its appearance and disappearance have separate cards. |

The dictionary also records the repeated-loss and faster/slower paced motifs where frozen. General unary 10× win, stake change, game switch and generic pace markers are **semantically unsupported** by these frozen motifs. The four sensitivity pairs are **redundant on this pilot**. Decide whether to retain their provenance aliases in comparison reports. The frozen vocabulary and opportunity policy supply the concrete definition.

## F4 · Model-specific regimes

| Concept in F4-A2 and reporting rule | Discovery | Application | Proposed disposition and owner decision |
| --- | ---: | ---: | --- |
| State 2 occupancy ≥0.75, at least five modeled rounds | 516 / 1,024 / 193 (192) | 148 / 168 / 34 (48) | **Multiple viable candidates.** Choose the frozen model and state identity, 0.75 or 0.90, modeled coverage and any funding-pure scope. State 1 has a separate card. |
| Within-fragment switch rate ≥0.05 | 685 / 855 / 193 (192) | 120 / 196 / 34 (48) | **Multiple viable candidates.** Choose 5/10/20% of modeled within-fragment edges and relevant support. |
| State 2 occupancy change ±5 percentage points, increase / decrease | 373 / 833 / 304 (167) and 388 / 818 / 304 (167) | 69 / 173 / 55 (41) and 78 / 164 / 55 (41) | **Multiple viable candidates.** Choose direction, band and minimum model support at both endpoints. |
| Switch rate change ±5 percentage points, increase / decrease | 181 / 1,025 / 304 (167) and 215 / 991 / 304 (167) | 40 / 202 / 55 (41) and 43 / 199 / 55 (41) | **Multiple viable candidates.** Choose compatible edge coverage and whether ±10 points better matches the intended measurement. |

Each state and transition comparison uses one exact frozen model and scale. The existing aggregate and the funding-pure sensitivities have different coverage. A1, A2 and B2 remain alternatives. The inconclusive B1 fit has **insufficient support** for marker scoring.

## Historical context

| Concept and reporting rule | Discovery | Application | Proposed disposition and owner decision |
| --- | ---: | ---: | --- |
| Elapsed duration above the account median, at least five earlier sessions | 383 / 578 / 772 (103) | 60 / 105 / 185 (24) | **Multiple viable candidates.** Choose 5/10/20 earlier eligible sessions and absolute or relative difference. Twenty prior sessions leaves only two application accounts. |
| REAL median stake above the earlier-session median | 131 / 265 / 1,337 (52) | 24 / 46 / 280 (13) | **Multiple viable candidates.** Choose mean or median stake and support, retaining a same-funding nominal EUR reference. |
| REAL play intensity above the earlier-session median | 172 / 168 / 1,393 (48) | 32 / 30 / 288 (11) | **Multiple viable candidates.** Choose the history minimum and preserve the same positive elapsed denominator. |
| F2-A2 REAL normalized change step fraction above the earlier-session median | 93 / 111 / 1,529 (30) | 16 / 15 / 319 (8) | **Multiple viable candidates.** Compare the past-only absolute and relative rules. Application coverage favors deferral if wider support is required. |
| F4-A2 REAL-only state 2 occupancy above the earlier-session median | 81 / 125 / 1,527 (27) | 20 / 14 / 316 (7) | **Multiple viable candidates.** Review coverage and choose whether to retain model-specific absolute or relative differences. |
| F4-A2 REAL-only switching above the earlier-session median | 92 / 114 / 1,527 (27) | 9 / 25 / 316 (7) | **Multiple viable candidates.** Select model-specific support or defer for broader history coverage. |
| REAL destination-game one-round stake above frozen prior median | 247 / 513 / 2,995 (75) | 33 / 128 / 876 (26) | **Multiple viable candidates.** Choose an absolute or positive-denominator relative deviation using the same game/funding and minimum of 20 prior stakes. |
| REAL destination-game stake above frozen prior P95, one-round / ten-round | 123 / 637 / 2,995 (75) and 70 / 555 / 3,130 (72) | 11 / 150 / 876 (26) and 9 / 125 / 903 (25) | **Multiple viable candidates.** Choose direct or complete five-/ten-round persistence evidence and applicable destination relationship. Keep first visits, insufficient reference and truncated windows visible. |

The cards give all 5/10/20 variants, including mean stake and relative deviations. Review minimum support and recent-versus-expanding median drift before carrying each forward. A past-only baseline is an account comparison. AUD-01, AUD-02 and AUD-11 remain open for prospective work.

The owner decision is whether to approve any specific definition, band and support rule for Phase B. Representation selection remains a separate decision. [Research decisions](research_decisions.md#accepted-game-aware-session-f1-and-authorized-marker-phase-a)
