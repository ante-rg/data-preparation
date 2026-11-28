# Session-based F3 contract

F3 applies a frozen vocabulary to each accepted activity session and each structurally eligible adjacent session link. The 240-account pilot contains 697,402 source events, 693,343 eligible rounds, 2,083 sessions, 3,231 gaming blocks, 1,807 eligible links and 19 financial-only sessions. The common data, locked split, Training roster and frozen FX snapshot are pinned. All source histories opened by F3 belong to that Training roster.

## Tokenization and opportunities

The common activity interval includes both endpoints. Its eligible activities are complete rounds and nonzero signed DepositWithdraw records. F3 retains eligible v1 finance tokens within that interval, including financial activity before the first round, after the last round and in financial-only sessions. Administrative outcomes, adjustments outside the vocabulary and intersession context are excluded. Bonus credit describes a positive observed bonus-balance adjustment. Counts of zero, missing, unusable or out-of-envelope finance are diagnostics. Token order is source order at exact UTC nanosecond precision.

A conservative continuity break starts a new fragment even when the activity session continues. Funding switches, game switches and gaming inactivity alone leave retained positions in the same motif fragment. Gaming blocks remain the scope for consecutive-round game and stake comparisons. A confirmed same-game comparison with positive preceding stake uses the inclusive 95%–105% stable band. A confirmed game switch gets GAME_SWITCH independently of monetary classification. Cross-game change requires both an absolute unrounded EUR difference and an absolute native relative difference at the chosen thresholds. The primary pair is EUR 1 and 50%; the sensitivity pair is EUR 0.20 and 25%. Equality passes a threshold. A cross-game change below either limit has no stake modifier and is tracked separately. Missing predecessor, game or monetary evidence is explicit. Native stake and gross payout are compared exactly. A significant win requires positive stake and gross payout of at least ten times stake.

Pace uses consecutive eligible rounds across funding changes within the same session and conservative fragment. A gaming gap above 60 minutes resets both pace prerequisites. A current zero gap yields a timestamp tie. A positive current gap needs a positive preceding gap to evaluate faster (at most half) or slower (at least twice). A positive current gap determines timestamp-tie absence independently of the ratio prerequisites. Historical stake references and future persistence windows are separate research descriptors.

## Discovery and frozen vocabularies

Within each package, the accepted pilot accounts are sorted by locked file size and research key and divided into five size bands. Reserve 48 application accounts, allocating proportional largest-remainder quotas first by package and then by band. Break remainder ties by package or size-band order. Within a stratum rank by SHA-256 of `f3-session-discovery-application-v1:<research key>`, then by research key. The other 192 accounts form discovery. The ten legacy fixed 80% subsample namespaces and stratified quota rules are applied to the new discovery roster.

Patterns contain two through four retained events with at most one optional modifier on one event. Game identity, individual amounts and account data are outside the vocabulary. Contiguous matching uses consecutive retained positions. Bounded-gap matching allows up to two skipped retained positions and 30 elapsed minutes per hop, inclusively. Both stay in a single fragment. For each pattern and structural start, any fully confirmed path wins; otherwise any base-compatible path with an unavailable required modifier makes the start unresolved. Other structurally possible starts are evaluated nonmatches. Overlapping starts count separately.

The support floor is the greater of ten accounts and the ceiling of 5% of discovery accounts with at least one structural start. Discovery support counts each account once. Rank by descending support, then by the lexicographic base-token tuple, modifier position and modifier name. Global selection uses the first 100 qualified patterns. Category selection retains up to 60 round-only, 30 mixed gameplay-finance and 10 finance-only patterns, then fills unused slots in the same global rank. A portfolio keeps the rank order. Both selections reuse the same candidate support. Freeze all twelve vocabularies before loading application histories.

| Variants | Token policy | Matching | Selection by suffix |
| --- | --- | --- | --- |
| F3-A1 through F3-A4 | Base | 1–2 contiguous, 3–4 bounded-gap | 1 and 3 global, 2 and 4 category |
| F3-B1 through F3-B4 | Extended primary | Same | Same |
| F3-B1-S through F3-B4-S | Extended sensitivity | Same | Same |

## State and transitions

For each pattern, presence is one for any confirmed start. When absence is resolved and opportunities exist, presence is zero. Unresolved absence or no structural opportunity produces null. Evaluable starts are structural starts less unresolved starts. Count is confirmed distinct starts when at least one start is evaluable, and null otherwise. Frequency divides confirmed starts by evaluable starts, with null for an unavailable denominator. Coverage holds structural, evaluable and unresolved starts plus lower-bound flags.

Appearance is one for a fully available 0→1 pair. Disappearance is one for a fully available 1→0 pair. Other fully available pairs receive zero, with null for unavailable endpoints. Signed count and frequency differences use the two observed values where available. Endpoint coverage tracks incomplete counts, so a delta between such observations is a difference of observed counts. Motif matching stays within each session. Identical frozen columns apply at both link endpoints.

Each variant uses the family publication contract with 3K state features and 4K transition features for vocabulary size K, plus two separate coverage tables. Independent analysis uses all ordered Training observations and reports discovery and application separately. Application is a descriptive transfer check within Training. The twelve representations remain available for comparison and the owner retains the final representation decision. AUD-01, AUD-02 and AUD-11 remain open.
