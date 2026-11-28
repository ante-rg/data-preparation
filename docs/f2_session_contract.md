# F2 session contract v1

The approved descriptive experiment uses the accepted common 240-account Training pilot and locked split. Every state corresponds to an activity session and every transition corresponds to a structurally eligible adjacent common link. Financial-only and short sessions remain in the tables. Source admission is read-only and verifies the locked source fingerprint before resolving common positions. Outcome fields, provider game identifiers and diagnostic data are outside predictor columns.

## Signals and segmentation

Each funding category contributes a separate set of five signals sampled on successive eligible rounds: native stake; gross payout minus stake; current stake divided by previous positive compatible stake minus one; elapsed UTC seconds since the previous compatible round; and gross payout divided by positive current stake. Preserve Decimal arithmetic and the verified Float64 finite/underflow protections. Undefined samples split runs. Zero stakes and net results, and zero intervals at timestamp ties, remain observed. No currency conversion or regular-time interpolation is applied.

Policy A (`game-independent-v1`) starts with accepted activity-session gaming blocks, which preserve inactivity, funding, continuity and source-order boundaries. Policy B (`game-aware-v1`) adds boundaries at observed game changes for stake, net result, stake change and payout ratio. Eligible v4 rounds require game identity. Each new same-game sequence starts with unavailable stake change. Repeated games separated by other games stay in separate sequences. The pace signal uses the original gaming blocks under both policies.

Within-run catch22 normalization is mathematically invariant to positive constant scale factors. Decimal division, Float64 conversion and backend normalization introduce finite-precision effects. Extremely small or large values can alter representability. Threshold-dependent characteristic calculations can amplify near-ties.

## Cache, aggregation and transitions

The cache records source-aligned finite runs, policy membership, sample semantics and backend results. Identical source ranges with equivalent predecessor semantics, numerical inputs and calculation configuration reuse estimates. Missing sample diagnostics are separate from finite runs. The backend is pycatch22 1.0.2 with internal normalization, the existing extreme-scale guard, `catch24=False` and `mask_nans=False`. Evaluate nonconstant finite runs of at least 24 samples. Structural length coverage uses 8, 24, 40, 48 and 79 samples. Rescaled range requires 40 and detrended fluctuation requires 79. Keep legacy finite fallbacks and treat nonfinite characteristic values as unavailable. Numeric values alone do not identify fallback causes.

For each characteristic and session, aggregate finite run estimates with weight 1 in A1/B1, sample count in A2/B2 and square root of sample count in A3/B3. At a half-weight tie use the midpoint between the adjacent estimates. Each transition uses destination minus origin with null propagation and detection of nonrepresentable differences. Coverage tracks contributing runs and endpoint availability separately. Every representation has 330 state and 330 transition features with its own manifest and dictionary.

The game and aggregation comparisons are descriptive sensitivity analyses. No outcome-informed tuning, prediction, marker assignment or selection of a primary representation is in scope. AUD-01, AUD-02 and AUD-11 remain open.
