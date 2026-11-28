"""Trace every frozen full-history F1 definition into the session representation."""

from collections import Counter

from .f1_inputs import FUNDINGS
from .loss_deposit import FIELDS as LOSS_FIELDS
from .win_response import FIELDS as WIN_FIELDS


_DIAGNOSTICS = {"left_censored_loss_runs", "right_censored_loss_runs", "zero_stake_rounds"}
_REPLACEMENTS = {"continued_play_same_session": "deposit_after_loss_same_block_followup_count"}
_CROSS_DEPOSIT = {
    "loss_deposit_links": "cross_deposit_after_loss_count",
    "mean_loss_to_deposit_seconds": "cross_deposit_after_loss_mean_loss_to_event_seconds",
}


def legacy_mapping(legacy, digest, state_fields, coverage_fields, transition_fields):
    """Check the legacy artifact and every destination in the new contract."""
    definitions = {}
    for family, fields in (("loss_deposit", LOSS_FIELDS), ("win_response", WIN_FIELDS)):
        for funding in FUNDINGS:
            for name in fields:
                legacy_name = f"{family}__{funding}_{name}"
                table, target, disposition, rationale = (
                    "states", name, "adapted_to_activity_session_scope",
                    "Same source definition evaluated within the common activity session and compatible gaming blocks",
                )
                if name in _DIAGNOSTICS:
                    table, disposition = "state_coverage", "moved_to_diagnostics"
                    rationale = "Retained as censor or round-eligibility evidence for the current session"
                elif name in _REPLACEMENTS:
                    target, disposition = _REPLACEMENTS[name], "replaced"
                    rationale = "Follow-up explicitly requires the original eligible gaming block"
                elif name == "observed_run_losses":
                    target = "observed_run_losses_eur"
                    rationale = "Observed positive loss magnitude uses exact native amounts and fixed nominal EUR conversion"
                entries = [{"disposition": disposition, "destination_table": table,
                            "destination_feature": f"{funding}_{target}", "reason": rationale}]
                if name in _CROSS_DEPOSIT:
                    entries.append({"disposition": "moved_to_transition_representation", "destination_table": "transitions",
                                    "destination_feature": f"{funding}_{_CROSS_DEPOSIT[name]}",
                                    "reason": "The adjacent-session form uses terminal loss evidence and the destination financial prefix"})
                definitions[legacy_name] = entries

    frozen = {name for name in legacy["features"] if name.startswith(("loss_deposit__", "win_response__"))}
    if len(frozen) != 120 or frozen != set(definitions):
        raise ValueError("The F1 mapping must cover all 120 frozen legacy definitions")
    available = {"states": state_fields, "state_coverage": coverage_fields, "transitions": transition_fields}
    mapped = {name: set() for name in available}
    for entries in definitions.values():
        for entry in entries:
            table, target = entry["destination_table"], entry["destination_feature"]
            if target not in available[table]:
                raise ValueError(f"Unexpected F1 legacy mapping destination {target}")
            mapped[table].add(target)
    return {
        "mapping_version": "legacy-120-to-session-behavior-v1",
        "legacy_dictionary_sha256": digest,
        "legacy_feature_count": len(frozen),
        "legacy_group_counts": dict(Counter(name.split("__", 1)[0] for name in frozen)),
        "disposition_counts": dict(Counter(item["disposition"] for entries in definitions.values() for item in entries)),
        "definitions": {name: definitions[name] for name in legacy["features"] if name in frozen},
        "introduced": {table: [name for name in available[table] if name not in mapped[table]] for table in available},
    }
