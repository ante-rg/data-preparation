# Session-based architecture preflight

25 November 2026

**Finding.** The unified v4 extract supports a shared session index and independent descriptive F0–F4 representations. The census found **108,917 activity sessions** and **81,197 structurally eligible recorded links** across **10,000 account histories**. The activity clock adds financial-only sessions and occasionally joins round sessions. Preserving the separate gaming gap, funding splits and continuity barriers leaves all **148,920** gaming blocks unchanged. There is enough observed sequence structure to justify a bounded engineering pilot. Full-session coverage, point-in-time availability and an independent evaluation population still require evidence.

The deliverables describe Data Engineering for responsible-gambling research. This preflight ran an aggregate census and structural eligibility calculation. It produced no full feature matrices, final split, marker assignments, prospective labels, vocabulary discovery, HMM fit, clustering or prediction. [Machine-readable statistics](../reports/session_preflight/statistics.json) · [Feature readiness and marker catalog](session_preflight_feature_readiness.md) · [Proposed schemas and split](session_preflight_data_contract.md)

## Census method and event classification

The scanner visited each p1/p2 history once and verified its byte digest against the prior admitted full-population F0/F1 generation and package validation report. It separately checked the provider contracts and currency metadata hashes, exact account roster, event type counts, eligibility and chronology. Provider IDs were unique across the two packages in this snapshot. Distinct accounts could still belong to one person. The prior independent cross-package event-ID check applies to these same admitted bytes. The census uses provider event records and scores neither filename suffixes nor wallet balances. [Historical independent reconciliation](../AUDIT_REPORT.md#independent-verification-results) · [Scanner](../audit/session_architecture_preflight.py)

The activity clock uses **complete `ROUND` records and nonzero signed `DepositWithdraw` records**. Positive and negative financial records are counted separately. A negative amount represents a recorded withdrawal, often located at request time, with final status determined later. Its role here is descriptive. Do not apply that rule prospectively without availability evidence. A qualifying activity exactly 60 minutes after its predecessor stays in the same session. A longer gap starts another. Source order breaks UTC ties. No bridge is permitted across a known break. The existing round-only comparator applies the same strict inequality at 60 minutes. The independent gaming gap, funding switches and barriers continue to split gaming blocks inside an activity session.

Raw rows outside the first-to-last qualifying source-position span remain retained separately. Non-extending context inside that span is counted but does not change start, last activity or activity duration. Outcomes stay separate even when their timestamps intersect a session. `Context` below denotes retention for descriptive accounting or coverage. It gives no automatic predictor eligibility. [p1 provider contract](../data/raw/p1/README.md) · [p2 provider contract](../data/raw/p2/README.md) · [Shared continuity definitions](../src/gambling_research/eda/coverage.py) · [Topology kernel](../audit/session_preflight_topology.py)

| Event type | Source rows | Preflight role | Extends | Retained as context | Barrier | Semantic and timing limitation |
| --- | ---: | --- | --- | --- | --- | --- |
| `ROUND` | 28,328,471 | Complete game activity | Yes, if eligible | Yes | Ineligible only | Provider can merge records at the last source row and derive funding retrospectively. Gross payout includes returned stake. |
| `DepositWithdraw` | 62,348 | Signed observed financial activity | Yes, if valid and nonzero | Yes | No | 58,288 deposits and 4,060 withdrawals. Withdrawals can depend on later status. Do not infer settlement or missing reserves. |
| `FreeRound` | 21,905 | Observed free-spin payout context | No | Yes | No | Often grouped, delayed or detached from actual spins. The spins and initiation time are unavailable. |
| `UpdateBonusBalance` | 71,226 | Bonus award/expiry context | No | Yes | No | A bonus movement does not establish participant activity. |
| `FreeRoundChanged` | 500 | Status context | No | Yes | No | Status update does not establish a particular free-spin action. |
| `selfexclusevOn` | 3,210 | Separate recorded activation | No | Outcome only | No | Administrative timestamp. Return to play and repeated activation are present. Availability, duration and expiry are unresolved. |
| `GameAction:bet` | 480 | Residual bet context | No | Yes | Yes | May represent player initiation, but the unmatched record can be incomplete. No inferred pairing or independent activity clock here. |
| `GameAction:win` | 24,467 | Residual payout context | No | Yes | Yes | No attributable earlier bet in the same source round. Payout time is insufficient initiation evidence. |
| `GameAction:fbbet` | 49 | Residual free-bet context | No | Yes | Yes | Initiation and correspondence to recorded rounds require clarification. |
| `GameAction:fbwin` | 4 | Residual free-win context | No | Yes | Yes | No inferred relation to adjacent rows. |
| `WithdrawalReserved` | 1,151 | Reservation/adjustment context | No | Yes | Yes | Request-like evidence, but exceptional/partial lifecycles and linkage remain ambiguous. |
| `WithdrawalCancelled` | 1,151 | Later status/release context | No | Yes | Yes | May resolve a prior request after intervening events. No inferred new player activity. |
| `BalanceCorrection` | 294 | Source balance correction | No | Yes | Yes | Adjustment is not signed cash-flow evidence. |
| `balance_reconciliation` | 2,579 | Provider-computed correction | No | Yes | Yes | Cause of the gap and retrospective computation time are unverified. |
| `BetRefund` | 780 | Refund context | No | Yes | Yes | Passed-through timing and attribution are not established. |
| `WithdrawalCorrection` | 52 | Withdrawal correction context | No | Yes | Yes | Could amend a transaction recorded earlier. |
| `TournamentFee` | 7 | Tournament ledger context | No | Yes | Yes | Player initiation timing is unverified. |
| `TournamentPrize` | 11 | Tournament payout context | No | Yes | Yes | Settlement does not indicate when the player acted. |
| `FreeBetAwarded` | 154 | Award ledger context | No | Yes | Yes | No inferred wager or funding. |
| `UpdateFreebetsAwarded` | 49 | Unresolved status/ledger context | No | Yes | Yes | Outside the recognized v4 taxonomy. Provider meaning and availability unverified. |
| `BonusAwarded` | 6 | Unresolved bonus context | No | Yes | Yes | Outside the recognized taxonomy. Keep independent of `UpdateBonusBalance`. |
| `BonusExpired` | 10 | Unresolved bonus context | No | Yes | Yes | Outside the recognized taxonomy. Keep independent of `UpdateBonusBalance`. |
| `LockedWithdrawals` | 7 | Unresolved wallet context | No | Yes | Yes | No inferred request, payment or release. |
| `UnattributedWithdrawalCorrection` | 30 | Unresolved correction context | No | Yes | Yes | No inferred attribution to a specific withdrawal. |
| Unknown type or missing source-order span | 0 additional | Unverified continuity | A gap itself cannot extend | Yes, diagnostics | Yes | Keep the break before its source row. A complete qualifying row following a gap may open a new session. Consecutive source orders alone cannot establish a complete interval. |

The 31,281 barrier rows include 25,000 residual game actions, 6,179 configured event types and 102 unknown-type rows from the named categories above. No source-order gaps or ineligible rounds were observed in the admitted snapshot. A retained barrier attribution is a boundary diagnostic. It cannot establish uninterrupted history on either side. There were 3,236 sessions with interval-internal ambiguous context, principally free-spin payouts, and 18,539 sessions adjacent to an ambiguous barrier. No barrier row fell inside an activity span in this snapshot. In total, 22,244 sessions (20.42%) touched a barrier at either segment boundary.

### Session completion and censoring

Use a strict inactivity witness for **observed** closure: the earliest later non-outcome source record in the same continuous segment strictly beyond 60 minutes from the last qualifying activity. Use earlier compatible evidence or the preceding session to indicate a witnessed onset. A source timestamp alone does not establish watermark arrival, and a barrier leaves continuity unknown. Administrative activations are excluded from witness selection. A later system event can serve as a time witness without extending activity. These are retrospective endpoint diagnostics. Real-time completion requires a trusted watermark past the threshold or a validated termination signal.

| Side | Inactivity witness | Unresolved at continuity boundary | Unresolved at extract edge |
| --- | ---: | ---: | ---: |
| Onset | 81,906 | 17,731 | 9,280 |
| End | 82,907 | 17,440 | 8,570 |

Both endpoint witnesses were present in 70,985 sessions (65.17%). At least one side was possibly censored in 37,932 (34.83%). Even sessions with both witnesses have unknown observation completeness. An observed session may start after prior unavailable activity or end before recording resumes.

## Session population and round comparator

| Census finding | p1 | p2 | Combined |
| --- | ---: | ---: | ---: |
| Unique recorded accounts | 4,532 | 5,468 | 10,000 |
| Source events | 17,321,240 | 11,197,701 | 28,518,941 |
| Complete eligible rounds | 17,215,494 | 11,112,977 | 28,328,471 |
| Activity sessions | 59,211 | 49,706 | 108,917 |
| Existing round-only sessions, 60 min | 58,615 | 49,080 | 107,695 |
| Financial-only activity sessions | 682 | 707 | 1,389 |
| Activity sessions joining two round sessions through finance | 86 | 81 | 167 |
| Continuous same-funding blocks under either activity index | 81,930 | 66,990 | 148,920 |

Activity session counts increased by **1,222 (1.13%)**, reconciling to 1,389 financial-only additions minus 167 merges. The financial-only share was **1.28%**. There were **7,774 single-qualifying-event sessions (7.14%)**, **21,303 multiple-funding sessions (19.56%)** and **32,209 sessions containing both rounds and qualifying finance (29.57%)**. The activity- and round-based indices both contain all 10,000 accounts.

The table uses linear interpolation at rank `(n−1)p` on exact histogram values. Session duration is first-to-last qualifying activity. Source rows are counted within that position span, with rows tied at an endpoint included only if their source position is in the span. The JSON also reports the span count with activation rows excluded, per-package distributions and totals. [Aggregate statistics](../reports/session_preflight/statistics.json)

| Distribution | Min | Max | Mean | Median | P25 | P75 | P90 | P95 | P99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Activity sessions per account | 1 | 3,054 | 10.89 | 6 | 3 | 12 | 22 | 33 | 69.01 |
| Round-only sessions per account | 1 | 3,054 | 10.77 | 6 | 3 | 12 | 22 | 32 | 68.01 |
| Activity duration, seconds | 0 | 1,195,274 | 1,994.57 | 589 | 96 | 2,058 | 4,903 | 7,551.2 | 15,615.2 |
| Round-only duration, seconds | 0 | 1,195,274 | 1,946.54 | 558 | 98 | 1,977 | 4,783 | 7,394 | 15,324.06 |
| Activity qualifying events per session | 1 | 16,045 | 260.66 | 97 | 18 | 289 | 679 | 1,070 | 2,296.84 |
| All source rows in activity span | 1 | 16,056 | 260.94 | 97 | 18 | 289 | 680 | 1,071 | 2,302 |
| Rounds per activity session | 0 | 16,042 | 260.09 | 96 | 18 | 288 | 678 | 1,068 | 2,292.84 |
| Rounds per round-only session | 1 | 16,042 | 263.04 | 99 | 20 | 292 | 683 | 1,074 | 2,296.3 |
| Gaming blocks per activity session | 0 | 99 | 1.37 | 1 | 1 | 1 | 2 | 3 | 6 |
| Bridged adjacent-round gaps, seconds | 3,603 | 6,890 | 4,129.47 | 3,815 | 3,653 | 4,346.5 | 5,082.4 | 5,694.4 | 6,384.68 |

Compared with the existing round-only definition, median observed duration rose from 558 to 589 seconds, while median rounds per session moved from 99 to 96. Among activity sessions containing rounds, median elapsed duration was 607 seconds. These sessions included an average of 64.08 seconds of qualifying activity outside their first-to-last gaming span. The 167 bridged gaming gaps had median 3,815 seconds and reached 6,890 seconds. Those intervals still split gaming sequences. The 13.83-day maximum is an observed uninterrupted chain under the qualifying-event gap rule. Observed elapsed duration can include inactivity between observations and should stay distinct from continuous time played.

### Funding and fragmentation

All 107,695 old comparator sessions and 148,920 gaming blocks are nested within the candidate activity sessions. Finance can extend a session at either end or bridge observed gaps, but does not reconnect adjacent round sessions. Funding switches split blocks even within one activity session. For example, REAL → BONUS → REAL yields three blocks, not two.

| Funding | Eligible rounds | Share | Blocks | Median block rounds | P90 | P95 | P99 | Max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| REAL | 16,927,195 | 59.75% | 68,658 | 71 | 671 | 1,076.15 | 2,348.43 | 15,655 |
| BONUS | 11,380,727 | 40.17% | 61,080 | 78 | 481 | 742.05 | 1,472 | 9,129 |
| MIXED | 20,549 | 0.07% | 19,182 | 1 | 1 | 2 | 3 | 18 |

Within comparator sessions the adjacent block funding boundaries were: REAL→BONUS 5,678, REAL→MIXED 4,061, BONUS→REAL 7,979, BONUS→MIXED 8,785, MIXED→REAL 2,807 and MIXED→BONUS 11,915. A further 35 funding changes occurred across the bridged gaming gaps. Those are endpoint comparisons between separate gaming sessions. MIXED is a provider-derived category and its wallet allocation remains unknown. Source barriers fragment the topology before signal runs are considered.

A secondary calculation from the existing EDA session tables identified **16,135** adjacent comparator-session splits where the gaming gap was at most 60 minutes, so a continuity break was necessary. Their median gap was 17 seconds. Between **14,632 and 15,958** of those splits also interrupted potential same-funding adjacency. The lower bound counts both sessions reporting the same single funding. The upper bound counts intersecting funding sets because the old table omits first and last round funding. The table totals match the audited 107,695 comparator sessions. [Secondary fragmentation statistics and source hashes](../reports/session_preflight/continuity_fragmentation.json)

## Feature-family feasibility

The [definition-level assessment](session_preflight_feature_readiness.md) covers all 63 F0 and 120 F1 features, the five readiness categories and 14 preliminary multi-label marker candidates. The [proposed data contract](session_preflight_data_contract.md) specifies separate intrinsic and transition tables and the requirements for comparability. Counts describe measured structure. Exact adapted feature yield still needs bounded execution.

| Family | Readiness | Important constraint |
| --- | --- | --- |
| F0 | Basic within-session money, game, count and stake aggregates are directly reusable. | UTC-day rates and historical session summaries change meaning. Define nested round summaries separately. Keep observed currency and funding distinctions. |
| F1 | Intra-block triggers, ordered changes and sufficiently observed response summaries are reusable. | Paired responses need a trigger plus ten qualifying rounds on either side in one gaming block. The existing next-deposit rule can span sessions. Session-scope truncation, censoring and any separate intersession link require explicit definitions. |
| F2 | Reuse the five signals inside the same blocks. Aggregate by session from individual valid runs. | Short, constant and potentially nonfinite results create sparse coverage. Three weighting variants are feasible with full run estimates retained. No final weighting or minimum change selected. |
| F3 | Reuse original/extended token and contiguous/bounded-gap scoring logic with a frozen vocabulary after adapting its envelope. | Leading, trailing and financial-only context are outside the legacy round envelope. Decide what a session motif may span and how to handle unresolved opportunities. Presence and session support largely coincide at one session. |
| F4 | Reuse the verified batch/inference and feature-summary interfaces after defining the new training scope. | Keep a gaming gap and block boundaries independent of the activity clock. Session-level currency support, actual yield, state identity and stability need new verification. |

The marker catalog proposes independent 1/0/NULL indicators. For example, a confirmed loss sequence, large payout or observed loss–deposit motif can support an intrinsic marker. A known appearance of a motif or a relative stake change can support a transition marker. A zero needs sufficient opportunity to rule out the named event under its definition. Unresolved observations stay null. The catalog specifies candidate thresholds and dependencies without adopting thresholds or labeling any behavior as diagnostic. [Marker catalog](session_preflight_feature_readiness.md#preliminary-behavioral-marker-catalog)

### F2 valid runs and coverage

A block is a topology unit. A valid run is a maximal contiguous part of a signal in that block with defined samples. Run length supplies only structural eligibility. The figures below count sessions with at least one qualifying **length-only / nonconstant** run. They use the full 108,917-session index. Funding-specific rows can overlap. At the current 24-sample floor, 78,491 sessions (72.06%) have at least one nonconstant candidate across all fundings and signals. No native catch22 estimate was evaluated during the population scan.

| Funding | Signal | ≥8 | ≥24 | ≥40 | ≥48 | ≥79 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| REAL | stake | 47,507 / 39,321 | 41,885 / 36,634 | 38,659 / 34,420 | 37,262 / 33,404 | 32,439 / 29,642 |
| REAL | net result | 47,507 / 46,306 | 41,885 / 41,832 | 38,659 / 38,640 | 37,262 / 37,248 | 32,439 / 32,438 |
| REAL | stake change | 46,831 / 39,117 | 41,652 / 36,484 | 38,472 / 34,299 | 37,104 / 33,280 | 32,297 / 29,524 |
| REAL | inter round seconds | 46,831 / 46,822 | 41,652 / 41,652 | 38,472 / 38,472 | 37,104 / 37,104 | 32,297 / 32,297 |
| REAL | payout ratio | 47,507 / 45,865 | 41,885 / 41,772 | 38,659 / 38,623 | 37,262 / 37,238 | 32,439 / 32,436 |
| BONUS | stake | 49,349 / 36,752 | 43,194 / 34,190 | 38,395 / 31,498 | 36,399 / 30,185 | 29,830 / 25,704 |
| BONUS | net result | 49,349 / 48,580 | 43,194 / 43,057 | 38,395 / 38,360 | 36,399 / 36,375 | 29,830 / 29,823 |
| BONUS | stake change | 48,833 / 36,613 | 42,858 / 34,015 | 38,132 / 31,323 | 36,151 / 30,012 | 29,662 / 25,577 |
| BONUS | inter round seconds | 48,833 / 48,816 | 42,858 / 42,857 | 38,132 / 38,132 | 36,151 / 36,151 | 29,662 / 29,662 |
| BONUS | payout ratio | 49,349 / 48,181 | 43,194 / 42,933 | 38,395 / 38,298 | 36,399 / 36,336 | 29,830 / 29,817 |
| MIXED | stake | 5 / 3 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| MIXED | net result | 5 / 5 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| MIXED | stake change | 3 / 3 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| MIXED | inter round seconds | 3 / 3 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| MIXED | payout ratio | 5 / 5 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| all | Any | 88,765 / 88,371 | 78,513 / 78,491 | 71,550 / 71,548 | 68,561 / 68,561 | 58,479 / 58,479 |

There were no missing eligible stake, net or payout-ratio samples and no interior missingness splits in the v4 census. Stake change and elapsed gap each lost their first signal sample in every block: 68,658 REAL, 61,080 BONUS and 19,182 MIXED. Other source data can have undefined previous-stake or current-stake denominators and must keep the tested run-splitting rule. The JSON contains complete run and block counts, run-length distributions, constant counts and threshold intersections by funding and signal.

Accounting for nonconstant runs and the known 40- and 79-sample backend floors, the 24-sample policy gives at most **8,567,505 available session-level cells** out of 35,942,610 (23.84%) in a 330-column grid. It yields **407,950** candidate native run calls. Structural ceilings at lengths 8, 40, 48 and 79 are 9,386,825, 7,900,285, 7,590,913 and 6,532,240 cells, respectively. Other backend nonfinite values can lower actual yield. MIXED has five qualifying sessions at floor 8 and zero at floor 24. In the previous bounded F2 sensitivity the weighted median differed from equal weighting for 59 of 69 selected long-versus-short REAL gap comparisons. That is prior evidence of sensitivity rather than a new session yield estimate. [F2 aggregation and cache design](session_preflight_feature_readiness.md#f2-catch22)

Exact equal, count-weighted and square-root-count-weighted medians can all use a cache of each block and signal run's finite characteristic values, sample counts and eligibility flags. Store source ranges, signal and funding, backend/configuration fingerprint, block/run boundaries, missing reasons and constant/nonfinite disposition. Block medians and counts lose information required for exact across-block medians. Reuse fully included blocks only with matching input ranges, derived predecessors and settings. Recompute runs sliced or changed by an approved policy. Leave the present minimum and aggregator unchanged.

### F3 opportunity and scoring

The existing matched sequences describe occurrences of a frozen motif over repeated comparable opportunities. Presence is usable as a categorical descriptor with explicit unresolved cases. A known zero count still requires an evaluable start. If evaluable and unresolved positions coexist, occurrence counts are lower bounds. Normalize by evaluable starts rather than all possible starts. For an intrinsic session only, session support collapses to a presence-like result. Account support remains suitable for a training discovery gate and to prevent prolific accounts from dominating. Finance-only and financial edge events can add opportunity only under an approved versioned token policy. No new vocabulary or session variant was run. [F3 interpretation and scoring contract](session_preflight_feature_readiness.md#f3-sequential-motifs)

### F4 sequence and summary coverage

The structural count assumes finite primary emissions and a training-supported currency. Each valid block spends one warm-up round and must have at least five rounds remaining. The primary structural scenario uses the 60-minute gaming comparator. A separate census using the previously verified 30-minute gaming gap within the same activity index provides a compatibility check.

| Gaming gap and funding | Blocks | Rounds after warm-up | Eligible sequences | Potential modeled rounds | Activity sessions with a sequence |
| --- | ---: | ---: | ---: | ---: | ---: |
| 60 min, REAL | 68,658 | 16,858,537 | 51,409 | 16,839,403 | 49,232 |
| 60 min, BONUS | 61,080 | 11,319,647 | 53,029 | 11,308,579 | 50,484 |
| 60 min, MIXED | 19,182 | 1,367 | 16 | 117 | 15 |
| **60 min, combined** | **148,920** | **28,179,551** | **104,454** | **28,148,099** | **91,291** |
| **30 min, combined** | **170,470** | **28,158,001** | **109,426** | **28,114,234** | **90,854** |

The 60-minute scenario has 100,635 sessions with at least one emission after warm-up and 91,291 (83.82%) meeting the length requirement. The median is one sequence per activity session, P95 is two and P99 is three. There are 17,626 sessions without modeled sequences, including 1,389 financial-only sessions. A further 44,466 short fragments account for 31,452 missed rows after warm-up. The 30-minute scenario leaves 18,063 sessions without modeled sequences. The JSON contains all four funding scopes at both gaps and the sequence count, length and modeled-round distributions. With the previous five-fit-account minimum, the entire extract has too few positive-stake KZT (4) and UAH (1) accounts to support separate scales. For the 60-minute scenario that removes at least 15 otherwise modelable sessions and 6,689 modeled rounds. Actual training assignments can limit more currencies.

One scored fragment can support occupancy, terminal probabilities at the last scored round, entropy and normalized likelihood. The eligible fragments offer 28,043,645 within-fragment candidate edges. This supports a conditional finite switch rate, while a particular state's outgoing fractions still require its own decoded denominator. Dwell summaries need a decoded run in that state. Uncensored dwell needs a run touching neither fragment edge. Terminal features can precede the last recorded qualifying activity and are only computable after required fragment evidence. Frozen model fitting, scoring, actual state-conditioned availability, and stability are outside this preflight. The verified bounded F4 audit supports the earlier algorithm and independent replay, with the selected states and empirical fit performance specific to that panel. [F4 implementation and bounded findings](f4_implementation_report.md#verification-and-handoff)

## Transition feasibility

The adjacent-pair census uses one candidate per consecutive activity session for the same player. A pair qualifies as a **recorded link** only if it stays within one continuity segment and the origin has a recorded inactivity witness. This preserves observed ordering without inferring that the intervening calendar interval was fully observed.

| Link result | p1 | p2 | Combined |
| --- | ---: | ---: | ---: |
| Potential consecutive pairs | 54,679 | 44,238 | 98,917 |
| Structurally eligible recorded links | 43,710 | 37,487 | 81,197 |
| Unavailable across a continuity barrier | 10,969 | 6,751 | 17,720 |

There were 1,025 accounts with fewer than two sessions and a further 117 with multiple sessions but no recorded eligible link. Among eligible links, 79,106 had rounds at both endpoints, 65,057 shared at least one funding source, 42,215 had the same nonempty funding sets, and 72,663 had positive elapsed spans on both sides. These are individual prerequisites. They can overlap and do not establish that any particular pair has two finite features. An observed end witness exists for 70,452 destination sessions on eligible links. Require a separate point-in-time gate for both endpoints and any destination feature.

The median recorded end-to-start gap on eligible links was 5.30 days (P25 0.50, P75 24.08, P90 92.63, P95 175.13 and P99 415.39 days). The minimum was 3,601 seconds and the maximum about 1,651 days. There were 18,013 links longer than 30 days and 1,121 longer than 365 days. These elapsed intervals cannot establish inactivity throughout. Prospective link eligibility remains unresolved even for shorter gaps. The number of recorded eligible links with an outcome at an endpoint timestamp or between sessions was 2,277. Keep that information in outcome-side quality checks.

Changes in stake size, session duration, gaming intensity, F2 characteristics, F3 frequency and F4 occupancy can be represented per family once comparability rules are approved. Duration and intensity require consistent clocks and denominators. Stake comparisons require compatible native currencies and funding and a positive origin denominator for relative change. F2 needs common signal/run definitions and finite values at both endpoints, F3 needs the same vocabulary and observable opportunities, and F4 needs the same frozen model and adequate modeled coverage. A change or marker involving the destination cannot be available until the inputs it depends on are available. [State and transition schema proposals](session_preflight_data_contract.md#family-specific-tables)

## Recorded self-exclusion and temporal availability

| Recorded outcome evidence | p1 | p2 | Combined |
| --- | ---: | ---: | ---: |
| Activation records | 1,474 | 1,736 | 3,210 |
| Accounts with recorded activation | 648 | 346 | 994 |
| Accounts with multiple recorded activations | 279 | 228 | 507 |
| Accounts with suffix flag | 652 | 348 | 1,000 |
| Suffix flag with no activation in supplied rows | 4 | 2 | 6 |

Every account with a recorded activation had the suffix flag in this snapshot. Six suffix-flagged accounts had no corresponding row and were excluded from the count of recorded activations. These discrepancies need provider adjudication. The source-order first recorded activation may follow an earlier activation outside the extract. The counts describe an administrative record in the supplied cohort. They cannot establish absence of risk, diagnosis or population prevalence.

The history-span distribution runs from the first source record to the first recorded activation, including unknown intervals. The session count includes any activity session with its last qualifying source row before that first activation. Pre-activation witnesses require the recorded session-end evidence to occur strictly earlier. There were no raw timestamp ties with the first activation. Ties still need an explicit strictly-earlier rule in a future availability contract.

| Distribution across 994 accounts | Min | Max | Mean | Median | P25 | P75 | P90 | P95 | P99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Recorded span before first activation, days | 0.0031 | 1,461.01 | 121.07 | 3.31 | 0.16 | 97.6 | 440.23 | 735.58 | 1,142.85 |
| Activity sessions ending before first activation | 0 | 898 | 9.28 | 3 | 1 | 8 | 19 | 34 | 76.28 |
| Prior sessions with earlier end witness | 0 | 236 | 6 | 2 | 0 | 6 | 14 | 26 | 67.21 |
| Rounds before first activation | 0 | 32,437 | 2,821.51 | 1,604 | 818.5 | 3,248.25 | 5,891.2 | 10,734.8 | 20,551.53 |
| Activity sessions starting after first activation | 0 | 208 | 9.45 | 3 | 1 | 10 | 23 | 38 | 92.56 |
| Rounds after first activation | 0 | 31,788 | 2,478.57 | 905.5 | 22 | 2,460.25 | 7,057.3 | 12,002 | 22,842.25 |

There were 9,227 prior sessions, including 5,965 with an earlier recorded end witness. Another 3,262 prior sessions lacked that witness, so their complete features cannot be attributed to the pre-activation decision time. Four accounts had no prior activity session despite at least one prior source row. Among accounts with prior sessions, 300 had no earlier recorded end witness. The calendar span was at most one day for 406 accounts, at most seven days for 544 and at most 30 days for 658. Two sessions intersected a first activation, and three intersected any activation under both the UTC and source-order checks. There were 9,389 sessions starting after the first activation. Across 770 accounts, 2,463,697 complete rounds occurred after it, demonstrating the leakage risk in assigning full histories or straddling sessions to pre-outcome observations.

For retrospective analysis, retain separate outcome-side categories for earlier sessions with recorded end evidence, earlier sessions with an unresolved end, straddling sessions, and later activity. For a future pre-outcome representation, admit only data available strictly before the index time. A partial session could use a separately defined causal prefix if approved. Whole-session summaries, later inactivity evidence, smoothed HMM summaries, filled-in funding and withdrawals with retrospectively known status are potential leakage channels. Unknown observation coverage and retrospective classification also affect apparent barriers and opportunities. No prospective target or predictor availability follows from this census. AUD-01, AUD-02 and AUD-11 remain open. [Prior audit](../AUDIT_REPORT.md#findings) · [Availability fields in schema](session_preflight_data_contract.md#common-tables-and-keys)

## Split and delivery proposal

The candidate 70/15/15 proportional account split has feasible stratum counts in the existing data. The roster has a traceable minimum of 580 accounts used in dedicated pilots, audits or individual timelines. The earlier full-population descriptive work and this preflight cover the entire extract. A literal exclusion of all previously explored accounts leaves no untouched internal test cohort. A genuinely independent test needs a new untouched extract. A locked internal holdout after aggregate exposure is an explicit alternative that needs owner approval and a complete inventory of account-level prior use before any assignment.

The proposed tables keep metadata, outcomes and eventual split manifest in `common/` and separate state, transition and optional marker matrices for each family. Typed Parquet is the preferred candidate for full matrices and internal runs, with CSV for compact review tables and JSON for dictionaries and provenance. With one change column per potential state column, the planning case is roughly 121–125 million numeric cells, or 0.98–1.02 GB of uncompressed binary values and validity bits before keys. This estimate uses 634–659 total state columns across independent tables. Exact adoption, marker and transition widths, compression, physical layout and treatment of censored links require approval. [Data schemas, split targets and size estimates](session_preflight_data_contract.md)

## Computational cost and verification

The preflight processed 28.52 million events in one package pass per worker. Measured job time was 48.90 seconds for p1 and 35.12 seconds for p2, with 84.00 total CPU seconds including process setup. The workers ran concurrently, so wall time was dominated by p1. Peak RSS was 268.3 MiB for p1 and 271.3 MiB for p2. Summing worker peaks gives a conservative concurrent bound of 539.6 MiB. Working memory held one decoded account at a time per worker, preexisting validation and metadata summaries, and aggregate histograms. The two checkpoints use about 6.6 MiB. [p1 resource log](../data/processed/session_preflight/p1.time) · [p2 resource log](../data/processed/session_preflight/p2.time)

| Future workload | Estimate or measurable planning unit |
| --- | --- |
| Shared preparation and F0/F1 | One source traversal plus feature calculation, encoding and output. The observed census took about 84 CPU seconds and is a preparation reference. The largest source history had 39,139 rows. Bounded in-memory account processing and separately streamed family outputs remain feasible. F0/F1 extraction and encoding time need a representative pilot. |
| F2 | At the current floor, up to 407,950 nonconstant signal-run calls. An illustrative mean of 0.5–3 ms per call would give about 3.4–20.4 CPU minutes for backend calls alone. This is a costing assumption. Actual time depends on run lengths and backend behavior. Keeping wide run results adds up to 72 MB of uncompressed values before metadata. |
| F3 | Full application cost depends on the final frozen vocabulary, matched-start counts and tokenization rules. Bounded-gap matching can branch into up to three new positions per hop before time and token pruning. Estimate discovery and scoring separately with the approved bounded pilot approach before any scale-up. |
| F4 | The 60-minute scenario has at most 28.15 million emissions to apply. Each dense K=2 transition pass can involve about 112.6 million state-pair terms before sequence overhead. Streaming one fragment at a time keeps inference arrays small. Fitting time, memory and future authorization require a separately measured budget, with no extrapolation of the old bounded convergence result to this population. |

**Independent verdict: pass for the descriptive preflight.** Three synthetic fixtures and 12 independently selected raw histories across both packages reproduced the ordered activity and comparator sessions, continuity and boundary witnesses, activation timing, F2 valid-run thresholds and both F4 structural scenarios. The raw replay checked 61,863 events, 214 activity sessions, 212 round sessions, 320 blocks, 8,707 tally checks and 662 histogram checks. The auditor reconciled 26 dependency fingerprints, both package checkpoints, 10,000 admitted history hash references, 1,417 aggregate counters, 3,132 summary fields and six historical comparator histograms. The 107,695 round-based sessions and all recorded activation counts matched the previous independent anchors. No significant implementation findings remained. The raw replay was bounded. True completeness, native session-feature yield, model stability and point-in-time availability remain unverified. [Independent verification evidence](../reports/session_preflight/independent_verification.json) · [Oracle](../audit/session_preflight_oracle.py)

The full integrated automated suite passed **202 tests** in 4.23 seconds, including 16 focused tests for the new utilities. The existing F0–F4 code, configurations and verified outputs were preserved. The stats file records its 26 dependency fingerprints and both intermediate digests. Checkpoints and logs live in `data/processed/session_preflight/`. The repository contains no row-level session, link, label or split export from this work. [Integration test log](../data/processed/session_preflight/integration_tests.txt) · [Research status](research_status.md#session-architecture-preflight-assignments)

Reproduce to new output paths with the pinned Python environment. With matching package checkpoints, run only the merge and independent oracle to recover the report evidence.

```bash
mkdir -p /tmp/ante-session-repro
for package in p1 p2; do
  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 .venv312/bin/python \
    -m audit.session_architecture_preflight scan --package "$package" \
    --checkpoint "/tmp/ante-session-repro/$package.json"
done
.venv312/bin/python -m audit.session_architecture_preflight merge \
  --checkpoints /tmp/ante-session-repro --out /tmp/ante-session-repro/statistics.json
.venv312/bin/python -m audit.session_preflight_oracle \
  --checkpoints /tmp/ante-session-repro --statistics /tmp/ante-session-repro/statistics.json
```

## Owner decisions for the next stage

1. Approve the conservative activity clock, or specify which residual bets, free-spin and financial statuses warrant a targeted sensitivity. Keep event occurrence and availability separate and confirm any watermark and continuity policy with the provider.
2. Approve a bounded session engineering pilot with a separate round gap. Decide whether F1 cross-session deposit links should be a new relation and whether F3 may include financial-only or edge activity in a versioned vocabulary. Retain the verified representations as references.
3. Decide how to compare F2 aggregations and choose any minimum run policy only after measuring finite characteristic yield. Review F4 currency support and freeze rules in the same training-only design. Set marker thresholds and minimum opportunity rules only after review of bounded results.
4. Approve candidate delivery schemas and decide whether any internal holdout after aggregate exposure is acceptable. Reserve external/new data for genuinely independent testing. Confirm provider coverage, activation ascertainment and availability before any prospective labels or evaluation.

Work stops at this verified preflight. The approved conceptual architecture can advance to a bounded session implementation only with an explicit owner instruction.
