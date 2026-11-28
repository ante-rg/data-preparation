"""Map the frozen 63-column full-history F0 dictionary to session F0."""

from collections import Counter


_ACCOUNT_STATES = {
    "deposit_count": "deposit_count",
    "deposit_amount": "deposit_amount_eur",
    "withdrawal_count": "withdrawal_count",
    "withdrawal_amount": "withdrawal_amount_eur",
    "bonus_credit": "bonus_credit_eur",
    "bonus_debit": "bonus_debit_eur",
    "free_round_bonus_credit": "free_round_payout_eur",
    "mean_deposit_gap_seconds": "mean_deposit_gap_seconds",
}
_ACCOUNT_DIAGNOSTICS = {
    "zero_transaction_count": "zero_transaction_count",
    "bonus_credit_observed": "bonus_credit_observed_eur",
    "bonus_debit_observed": "bonus_debit_observed_eur",
    "missing_bonus_amount_count": "missing_bonus_amount_count",
    "withdrawal_reserved_count": "withdrawal_reserved_count",
    "withdrawal_reserved_amount": "withdrawal_reserved_amount_eur",
    "withdrawal_cancelled_count": "withdrawal_cancelled_count",
    "withdrawal_cancelled_amount": "withdrawal_cancelled_amount_eur",
}
_ACCOUNT_REMOVED = {
    "deposit_active_days", "sessions", "mean_session_elapsed_seconds",
    "median_session_elapsed_seconds", "total_session_elapsed_seconds",
}
_ROUND_STATES = {
    "rounds": "rounds",
    "total_wagered": "total_wagered_eur",
    "total_winnings": "total_winnings_eur",
    "net_gambling_result": "net_gambling_result_eur",
    "mean_stake": "mean_stake_eur",
    "min_stake": "min_stake_eur",
    "max_stake": "max_stake_eur",
    "std_stake_sample": "std_stake_sample_eur",
    "observed_games": "observed_games",
    "losing_rounds": "losing_rounds",
    "winning_rounds": "winning_rounds",
    "break_even_rounds": "break_even_rounds",
}


def legacy_mapping(dictionary, dictionary_sha256, state_features, coverage_fields):
    """Require exact membership of the frozen legacy F0 feature set."""
    rules = {}

    def register(legacy, disposition, table, target, reason):
        rules[f"baseline__{legacy}"] = {
            "disposition": disposition,
            "destination_table": table,
            "destination_feature": target,
            "reason": reason,
        }

    for legacy, target in _ACCOUNT_STATES.items():
        reason = "Within the common activity session"
        if target.endswith("_eur"):
            reason += " with the frozen nominal EUR conversion"
        if target == "mean_deposit_gap_seconds":
            reason += " and consecutive deposits in the same conservative segment"
        register(f"account_{legacy}", "adapted_to_activity_session_scope", "states", target, reason)
    for legacy, target in _ACCOUNT_DIAGNOSTICS.items():
        register(f"account_{legacy}", "moved_to_diagnostics", "state_coverage", target,
                 "Retained as source or evaluability evidence for the common activity session")
    for legacy in _ACCOUNT_REMOVED:
        register(f"account_{legacy}", "removed", None, None,
                 "Summarizes historical active dates or multiple historical sessions")
    for funding in ("REAL", "BONUS", "MIXED"):
        for legacy, target in _ROUND_STATES.items():
            reason = "Eligible same-funding rounds inside the common activity session"
            if target.endswith("_eur"):
                reason += " with the frozen nominal EUR conversion"
            register(f"{funding}_{legacy}", "adapted_to_activity_session_scope", "states", f"{funding}_{target}", reason)
        for legacy in ("recorded_active_days", "rounds_per_recorded_active_day"):
            register(f"{funding}_{legacy}", "removed", None, None,
                     "Uses recorded calendar days rather than the intrinsic activity session")

    names = [name for name in dictionary["features"] if name.startswith("baseline__")]
    if len(names) != 63 or set(names) != set(rules):
        raise ValueError("Legacy mapping does not exactly cover the 63 frozen baseline definitions")
    targets = {"states": state_features, "state_coverage": coverage_fields}
    for entry in rules.values():
        table = entry["destination_table"]
        if table and entry["destination_feature"] not in targets[table]:
            raise ValueError("Legacy baseline maps to an unknown session feature or diagnostic")
    return {
        "mapping_version": "legacy-63-to-session-aggregates-v1",
        "legacy_dictionary_sha256": dictionary_sha256,
        "legacy_feature_count": len(names),
        "disposition_counts": dict(Counter(rule["disposition"] for rule in rules.values())),
        "definitions": {name: rules[name] for name in names},
    }
