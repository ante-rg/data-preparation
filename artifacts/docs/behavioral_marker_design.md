# Behavioral markers and thresholds · Phase A design

Version `behavioral-markers-phase-a-v1` describes prototype measurements of recorded gambling activity for responsible-gambling research. The owner accepted the game-aware F1 experiment and retained the original F1 control and the game-aware candidate. All five families remain standalone primary comparisons. [Research decisions](research_decisions.md#accepted-game-aware-session-f1-and-authorized-marker-phase-a)

## Observation keys and clocks

| Scope | Identity | Observation time |
| --- | --- | --- |
| Intrinsic state | `(player_id, session_id)` | After the admitted activity envelope and required within-session evidence are measurable. F2 uses the accepted round-index signals, F3 the accepted activity-envelope token clock, and F4 whole-fragment retrospective summaries. |
| Adjacent transition | `(player_id, transition_id)` | After the evidence from the immediately adjacent eligible endpoints or direct financial association is measurable. The original common origin and destination keys define every comparison. |
| Session history | `(player_id, session_id)` in the history namespace | At the current session descriptor's observation time, with a reference built from strictly preceding eligible sessions. |
| Destination-game history | Account, original session or link key, and its source-ordered comparison ordinal | At the qualifying destination event for a direct value or after the declared complete persistence window. The game/funding reference freezes before the destination. |

Provider chronology and source position resolve ties. Observed eligibility, retrospective session boundaries and available follow-up define these measurements. Point-in-time source availability and continuous observation coverage remain unverified. [Common contract](session_common_contract.md) · [Preflight readiness](session_preflight_feature_readiness.md)

## Three-valued evidence

Each marker dictionary entry gives its structural opportunity, required inputs, minimum support, positive rule, negative rule and unresolved conditions. Presence is `1`, evaluated absence is `0`, and unavailable, inapplicable or unresolved evaluation is `NULL`. A confirmed existential match can establish presence with other opportunities still unresolved. A negative requires sufficient evidence to exclude the declared condition over the admitted scope. Measured aggregate negatives refer to the declared statistic and coverage. Event-level responses require trigger-level evidence. Null reasons can overlap and are counted explicitly when the publication identifies them.

A positive stake and gross payout at least ten times that stake define the existing significant-win rule. The absence of a trigger makes a win response inapplicable. Truncated or denominator-free responses remain unresolved when required. Recorded loss prefixes, deposit resets, positive bonus credits and continuity policies follow F1. Directional direct game comparisons reuse the accepted exact arithmetic and inclusive EUR 1/50% and EUR 0.20/25% thresholds. The respective exact counted statuses preserve one-axis passes and unknown denominators. They describe recorded movement. Attribution of intent and game-imposed limits requires additional evidence. [Original F1](f1_session_contract.md) · [Game-aware F1](f1_game_aware_contract.md) · [Cross-game comparison](game_aware_stake_change_report.md)

The five-pair sensitivity counts comparable same-game pairs as `{funding}_game_adjacent_same_game_pairs` minus `{funding}_game_adjacent_same_game_stake_unavailable`. For the primary cross-game rule it counts jointly available pairs as `{funding}_game_adjacent_cross_game_pairs` minus `{funding}_game_adjacent_cross_game_primary_unavailable`. These are fields in the game-aware F1 state coverage publication. Apply the minimum to both positive and negative evaluation. The separate direction-specific unavailable counter determines whether a negative can be resolved under the cross-game rule.

## Family evidence

| Family | Phase A evidence |
| --- | --- |
| F0 | Use observed activity duration, round rate with a positive time denominator and funding-specific typical stake. Separate endpoint exposure and typical-stake changes when interpreting monetary deltas. |
| F1 | Keep the original control and game-aware measurements in separate namespaces. Direct unchanged-game, cross-game and unrestricted stake movement, strict and composition-controlled response summaries, adjacent-session composition and historical destination comparisons retain their own rules. |
| F2 | Select normalized catch22 characteristics and preserve all six segmentation/weighting representations. The pNN40 characteristic describes consecutive normalized relative stake-change differences of magnitude greater than 0.04 within a run. Session aggregation summarizes those run statistics. EUR stake dispersion requires a monetary statistic outside this F2 definition. |
| F3 | Use selected named motifs from each of the twelve frozen vocabularies. Presence uses the published three-valued feature. Appearance and disappearance require both endpoint presences under the same vocabulary. Opportunity counts and unresolved starts explain lower-bound counts and missingness. Four primary/sensitivity pairs have identical vocabulary and numerical payloads on this pilot. |
| F4 | Use posterior occupancy of an exact frozen model state and within-fragment Viterbi switches per modeled edge. Evaluate A1, A2 and B2 independently. B1 remains diagnostic. A change in occupancy is a destination-minus-origin share difference within the same model. Multiply the fraction by 100 for percentage points. Preserve modeled-round, edge and funding coverage. |

## Historical context and sensitivity

For session history, calculate the median of all strictly earlier eligible sessions and examine minimum reference counts of 5, 10 and 20. Compare absolute differences and relative differences with a positive reference denominator. Differences between recent-window and expanding medians describe sensitivity to the age and size of the personal reference. The current session and all later sessions are excluded. The analysis tests append invariance on fixed completed session descriptors. Common topology can still extend a terminal session when additional source activity arrives.

Destination-game evidence reuses the frozen `(player_id, game_id, funding_source)` reference with at least 20 strictly earlier stakes and separate first-visit and insufficient-history indicators. It preserves the median, quartiles, P95, signed deviation and separately complete 1-, 5- and 10-round windows where the published relation supports them. Historical thresholds compare recorded earlier behavior and carry no safety or risk ordering.

## Dictionary and approval

The machine-readable dictionary gives the concrete definition, source fields, observations, operator and units, funding, representation, version and provisional approval status of each candidate. The freeze records population thresholds and evaluability before application scoring. Each decision card links its concrete definition to counts, stability, support and overlap. A reporting reference standardizes pair summaries and the owner report. Final cutoff, support and representation decisions require owner approval. [Threshold analysis](behavioral_marker_threshold_analysis.md) · [Owner decisions](behavioral_marker_owner_decisions.md)
