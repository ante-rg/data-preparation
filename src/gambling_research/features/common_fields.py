"""Logical field contract shared by account preparation and Parquet storage."""

SCHEMA_VERSION = "session-common-v1"
SOURCE_DATASET_VERSION = "provider-v4"
ACCOUNT_NAMESPACE = "ante-provider-v4-account"
IDENTITY_VERSION = "hmac-sha256-v1"
RETROSPECTIVE_ASSUMPTION = "supplied_history_treated_as_complete"
SESSION_BOUNDARIES = ("extract_edge", "inactivity", "source_order_gap")
BLOCK_BOUNDARIES = ("activity_session_edge", "continuity_break", "funding_switch", "gaming_gap")
LINK_EXCLUSIONS = ("source_order_gap", "conservative_continuity_break")
CONTEXT_ASSIGNMENTS = ("in_session", "intersession", "before_first", "after_last", "no_sessions")
BONUS_CLASSES = {
    "UpdateBonusBalance": ("balance_credit", "balance_debit", "balance_update_zero", "balance_update_unknown"),
    "FreeRound": ("free_round_payout_record",),
    "FreeRoundChanged": ("free_round_status_record",),
    "FreeBetAwarded": ("free_bet_award_record",),
    "GameAction:fbbet": ("free_bet_action",),
    "GameAction:fbwin": ("free_bet_action",),
}

PRIMARY_KEYS = {
    "players": "player_id",
    "sessions": "session_id",
    "gaming_blocks": "block_id",
    "session_links": "transition_id",
    "context": "context_id",
    "outcomes": "activation_id",
    "splits": "player_id",
}

_RECORDED = "Descriptive evidence from the supplied extract. Point-in-time availability is unverified."
_UNVERIFIED = "Null in this schema version because verified provider evidence is unavailable."


def _field(physical, meaning, derivation, *, unit=None, nullable=False, allowed=None,
           role="metadata", availability=_RECORDED):
    return {
        "type": physical,
        "nullable": nullable,
        "meaning": meaning,
        "unit": unit,
        "allowed": list(allowed) if allowed is not None else None,
        "derivation": derivation,
        "role": role,
        "availability": availability,
    }


def _key(meaning, derivation, *, nullable=False, role="metadata"):
    return _field("string", meaning, derivation, nullable=nullable, role=role)


def _timestamp(meaning, derivation, *, nullable=False, role="metadata"):
    return _field("timestamp_ns_utc", meaning, derivation, unit="UTC nanoseconds",
                  nullable=nullable, role=role)


def _position(meaning, derivation, *, nullable=False, role="metadata"):
    return _field("int64", meaning, derivation, unit="zero-based admitted source position",
                  nullable=nullable, role=role)


def _order(meaning, derivation, *, role="metadata"):
    return _field("int64", meaning, derivation, unit="provider source order", role=role)


def _count(meaning, derivation):
    return _field("int64", meaning, derivation, unit="count", role="diagnostic")


def _ordinal(meaning, derivation, *, role="metadata"):
    return _field("int64", meaning, derivation, unit="one-based ordinal", role=role)


def _elapsed(meaning, derivation):
    return _field("int64", meaning, derivation, unit="nanoseconds", role="diagnostic")


def _boundary(meaning, derivation, allowed):
    return _field("string", meaning, derivation, allowed=allowed, role="diagnostic")


def _flags(meaning, derivation):
    return _field("int64", meaning, derivation, unit="ContinuityBreak bitmask", role="diagnostic")


def _segment(meaning, derivation):
    return _field("int64", meaning, derivation, unit="zero-based conservative segment ID", role="diagnostic")


def _unknown(physical, meaning, *, unit=None, role="diagnostic"):
    return _field(physical, meaning, "Unavailable verified evidence", unit=unit, nullable=True,
                  allowed=(), role=role, availability=_UNVERIFIED)


_PLAYER = _key("Pseudonymous research account key", "Keyed digest of version, namespace and exact provider account ID")
_SESSION = _key("Stable activity session key", "Keyed digest of account, topology version and first qualifying event ID")
_LINK = _key("Stable directed adjacent-link key", "Keyed digest of account and ordered endpoint session IDs")
_ASSUMPTION = _field(
    "string", "Retrospective handling of supplied history", "Owner-approved policy",
    allowed=(RETROSPECTIVE_ASSUMPTION,),
    availability="Research assumption for the extract. Observed coverage and completion are unverified.",
)
_AVAILABLE = _unknown("timestamp_ns_utc", "Earliest independently verified availability", unit="UTC nanoseconds")
_COVERAGE = _unknown("bool", "Independently verified continuous observation coverage")
_TOPOLOGY = _field("string", "Activity topology version", "Accepted activity topology")

FIELDS = {
    "players": {
        "player_id": _PLAYER,
        "source_package": _field("string", "Provider package of this history", "Admitted package roster", allowed=("p1", "p2")),
        "account_namespace": _field("string", "Provider account identity namespace", "Recorded roster metadata"),
        "dataset_version": _field("string", "Source dataset version", "Version of the admitted contract", allowed=(SOURCE_DATASET_VERSION,)),
        "identity_version": _field("string", "Research key derivation policy", "Common identity implementation", allowed=(IDENTITY_VERSION,)),
        "currency": _field("string", "Mapped account currency code", "Validated currency mapping", nullable=True, unit="ISO-style currency code"),
        "currency_metadata_status": _field("string", "Availability of provider currency metadata", "Validated package mapping", allowed=("known", "unknown")),
        "fx_snapshot_version": _field("string", "Version of frozen nominal EUR rates", "Loaded FX snapshot"),
        "conversion_available": _field("bool", "Frozen rate exists for the mapped currency", "Currency coverage of the loaded FX snapshot", role="diagnostic"),
        "first_recorded_utc": _timestamp("First source event time", "First admitted source row", nullable=True),
        "last_recorded_utc": _timestamp("Last source event time", "Last admitted source row", nullable=True),
        "source_event_count": _count("Admitted source rows", "All normalized records including separately governed outcomes"),
        "eligible_round_count": _count("Eligible rounds in this account", "Shared normalized complete-round view"),
        "retrospective_assumption": _ASSUMPTION,
        "verified_coverage": _COVERAGE,
    },
    "sessions": {
        "player_id": _PLAYER,
        "session_id": _SESSION,
        "session_ordinal": _ordinal("Chronological position of this activity session", "Accepted topology order"),
        "session_definition_version": _TOPOLOGY,
        "start_utc": _timestamp("Time of first qualifying activity", "Accepted session first qualifying source row"),
        "last_activity_utc": _timestamp("Time of last qualifying activity", "Accepted session last qualifying source row"),
        "first_event_position": _position("First activity reference", "Accepted first qualifying source row"),
        "last_event_position": _position("Last activity reference", "Accepted last qualifying source row"),
        "first_source_order": _order("Source order at first activity", "Accepted first qualifying source row"),
        "last_source_order": _order("Source order at last activity", "Accepted last qualifying source row"),
        "duration_ns": _elapsed("Observed first-to-last activity span", "Recorded last activity time minus start time"),
        "qualifying_event_count": _count("Rounds and nonzero observed deposit or withdrawal records", "Accepted activity positions"),
        "eligible_round_count": _count("Eligible rounds within this activity session", "Round membership in accepted gaming blocks"),
        "deposit_count": _count("Positive observed deposit records", "Positive nonzero DepositWithdraw activity"),
        "withdrawal_count": _count("Negative observed withdrawal records", "Negative nonzero DepositWithdraw activity"),
        "financial_only": _field("bool", "Session contains financial activity and zero eligible rounds", "Accepted session round count is zero", role="diagnostic"),
        "gaming_block_count": _count("Gaming blocks nested inside the session", "Accepted gaming topology"),
        "real_round_count": _count("Eligible REAL rounds", "Accepted same-funding block round counts for REAL"),
        "bonus_round_count": _count("Eligible BONUS rounds", "Accepted same-funding block round counts for BONUS"),
        "mixed_round_count": _count("Eligible MIXED rounds", "Accepted same-funding block round counts for MIXED"),
        "first_continuity_segment": _segment("Conservative segment at first activity", "Shared continuity topology"),
        "last_continuity_segment": _segment("Conservative segment at last activity", "Shared continuity topology"),
        "continuity_break_flags": _flags("Conservative breaks in the inclusive activity span", "Bitwise union of source break flags"),
        "left_boundary": _boundary("Recorded reason for activity start", "Accepted activity-v1 topology", SESSION_BOUNDARIES),
        "right_boundary": _boundary("Recorded reason for activity end", "Accepted activity-v1 topology", SESSION_BOUNDARIES),
        "left_witness_utc": _timestamp("Previous qualifying activity when the left boundary is inactivity", "Immediately preceding session endpoint if within the same source-history segment", nullable=True),
        "left_witness_position": _position("Reference for previous qualifying activity witness", "Immediately preceding session endpoint if the left boundary is inactivity", nullable=True),
        "right_witness_utc": _timestamp("Next qualifying activity when the right boundary is inactivity", "Immediately following session start if within the same source-history segment", nullable=True),
        "right_witness_position": _position("Reference for next qualifying activity witness", "Immediately following session start if the right boundary is inactivity", nullable=True),
        "retrospective_assumption": _ASSUMPTION,
        "verified_available_utc": _AVAILABLE,
        "verified_coverage": _COVERAGE,
    },
    "gaming_blocks": {
        "player_id": _PLAYER,
        "session_id": _SESSION,
        "block_id": _key("Stable gaming-block key", "Keyed digest of account, session key, topology version, gaming gap and first round event ID"),
        "block_ordinal": _ordinal("Chronological gaming-block position within the session", "Accepted gaming topology grouped by session"),
        "funding_source": _field("string", "Observed provider funding category", "Funding shared by eligible rounds in the block", allowed=("REAL", "BONUS", "MIXED")),
        "first_round_position": _position("First eligible round and inclusive source range start", "Accepted gaming block first round"),
        "last_round_position": _position("Last eligible round and inclusive source range end", "Accepted gaming block last round"),
        "first_round_source_order": _order("Source order of first eligible round", "Accepted gaming block first round"),
        "last_round_source_order": _order("Source order of last eligible round", "Accepted gaming block last round"),
        "round_count": _count("Number of eligible rounds in the block", "Accepted gaming block membership"),
        "continuity_segment": _segment("Shared conservative segment of the block", "Accepted gaming topology"),
        "left_boundary": _boundary("Gaming break before this block", "Session edge, else conservative break, funding switch, or gaming gap in priority order", BLOCK_BOUNDARIES),
        "right_boundary": _boundary("Gaming break after this block", "Session edge, else conservative break, funding switch, or gaming gap in priority order", BLOCK_BOUNDARIES),
        "gaming_gap_minutes": _field("float64", "Configured round inactivity gap", "Accepted gaming topology parameter", unit="minutes"),
        "topology_version": _TOPOLOGY,
    },
    "session_links": {
        "player_id": _PLAYER,
        "transition_id": _LINK,
        "from_session_id": _key("Origin session key", "Immediately preceding activity session"),
        "to_session_id": _key("Destination session key", "Immediately following activity session"),
        "transition_ordinal": _ordinal("Chronological link position within the account", "Adjacent pair order"),
        "gap_ns": _elapsed("Recorded origin-end to destination-start interval", "Destination first activity time minus origin last activity time"),
        "continuity_clear": _field("bool", "Both endpoints share a conservative continuity segment", "Accepted topology link status", role="diagnostic"),
        "structurally_eligible": _field("bool", "Recorded adjacent-link structural eligibility", "Accepted conservative continuity status", role="diagnostic"),
        "ineligibility_reason": _field("string", "Reason an adjacent candidate is structurally unavailable", "Source order gap, else other conservative break; eligible links are null", nullable=True, allowed=LINK_EXCLUSIONS, role="diagnostic"),
        "continuity_break_flags": _flags("Conservative break reasons between the endpoints", "Bitwise union after origin last activity through destination first activity"),
        "from_event_position": _position("Origin last activity and inclusive range start", "Origin endpoint source position"),
        "to_event_position": _position("Destination first activity and inclusive range end", "Destination endpoint source position"),
        "from_source_order": _order("Source order of origin last activity", "Origin endpoint source order"),
        "to_source_order": _order("Source order of destination first activity", "Destination endpoint source order"),
        "destination_left_boundary": _boundary("Recorded destination start evidence", "Destination activity session left boundary", SESSION_BOUNDARIES),
        "destination_right_boundary": _boundary("Recorded destination end evidence", "Destination activity session right boundary", SESSION_BOUNDARIES),
        "destination_right_witness_utc": _timestamp("Recorded witness of a destination-end inactivity gap", "Destination activity session right witness", nullable=True),
        "destination_right_witness_position": _position("Reference of a destination-end inactivity gap witness", "Destination activity session right witness", nullable=True),
        "verified_available_utc": _AVAILABLE,
        "verified_coverage": _COVERAGE,
    },
    "context": {
        "player_id": _PLAYER,
        "context_id": _key("Stable context record key", "Keyed digest of account and original event ID in context domain"),
        "assignment": _field("string", "Exclusive non-extending event assignment", "Accepted activity topology interval or extract edge", allowed=CONTEXT_ASSIGNMENTS),
        "session_id": _key("Owning session for in-session context", "Accepted activity session key within its qualifying envelope", nullable=True),
        "transition_id": _key("Owning link for intersession context", "Accepted candidate link key for intersession interval", nullable=True),
        "source_position": _position("Reference to the recorded non-extending event", "Admitted source order"),
        "source_order": _order("Provider order of the context event", "Normalized source row"),
        "recorded_utc": _timestamp("Recorded event timestamp", "Normalized source row"),
        "event_type": _field("string", "Original retained event type", "Prepared row event type"),
        "bonus_classification": _field("string", "Observed bonus-related source classification", "Source type and signed observed balance modification where applicable", nullable=True, allowed=sorted({value for values in BONUS_CLASSES.values() for value in values}), role="diagnostic"),
        "continuity_segment": _segment("Conservative segment of the retained row", "Shared continuity topology"),
        "continuity_break_flags": _flags("Conservative breaks at the retained row", "Shared continuity topology"),
    },
    "outcomes": {
        "player_id": {**_PLAYER, "role": "outcome"},
        "activation_id": _key("Stable recorded activation key", "Keyed digest of account and original event ID in activation domain", role="outcome"),
        "activation_ordinal": _ordinal("Chronological recorded activation position", "Accepted administrative outcome source order", role="outcome"),
        "recorded_utc": _timestamp("Recorded administrative activation timestamp", "Original selfexclusevOn event", role="outcome"),
        "source_position": _position("Reference to the administrative event", "Admitted source order", role="outcome"),
        "source_order": _order("Source order of the administrative event", "Normalized source row", role="outcome"),
        "ascertainment_status": _field("string", "Administrative record with unverified ascertainment", "The source contains an activation event. Coverage is unverified.", allowed=("recorded_activation",), role="outcome"),
        "verified_available_utc": {**_AVAILABLE, "role": "outcome"},
        "verified_expiry_utc": _unknown("timestamp_ns_utc", "Validated expiry time", unit="UTC nanoseconds", role="outcome"),
        "verified_release_utc": _unknown("timestamp_ns_utc", "Validated release time", unit="UTC nanoseconds", role="outcome"),
    },
    "splits": {
        "player_id": _PLAYER,
        "split": _field("string", "Locked account-grouped assignment", "Complete roster split joined on research account key", allowed=("train", "validation", "internal_test")),
        "split_version": _field("string", "Locked assignment version", "Split manifest identity and assignment configuration"),
    },
}
