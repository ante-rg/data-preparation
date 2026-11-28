"""Descriptive changes between supplied adjacent common sessions."""

from decimal import Context, Decimal, Inexact, InvalidOperation, MAX_EMAX, MAX_PREC, MIN_EMIN, Overflow
from fractions import Fraction
from math import isfinite
from numbers import Integral, Real

from .f0_state import STATE_FEATURES


_MONEY_TYPE = "decimal128_38_2"
_STATE_FIELDS = {"player_id", "session_id", *STATE_FEATURES}
_LINK_FIELDS = {"player_id", "transition_id", "from_session_id", "to_session_id", "structurally_eligible"}
_INT64_MAX = 2**63 - 1


def _transition_fields():
    fields = {}
    for name, state in STATE_FEATURES.items():
        comparability = "Adjacent sessions of the same account, with the same F0 definition and funding scope."
        common = {
            "nullable": True,
            "source_feature": name,
            "funding": state.get("funding"),
            "endpoint_comparability": comparability,
        }
        absolute = {
            **common,
            "type": state["type"],
            "unit": state["unit"],
            "operator": "destination - origin",
            "definition": f"Signed difference in {name} using unrounded endpoints.",
            "null_rule": "Either endpoint is unavailable.",
            "zero_rule": "Both available endpoints have the same value.",
        }
        if state["type"] == _MONEY_TYPE:
            absolute["rounding"] = "ordinary"
            absolute["zero_rule"] += " A sub-cent difference can also round to zero at export."
        fields[f"abs_change__{name}"] = absolute
        if state["relative_change"]:
            fields[f"rel_change__{name}"] = {
                **common,
                "type": "float64",
                "unit": "fraction",
                "operator": "(destination - origin) / origin",
                "definition": f"Relative difference in {name} using unrounded endpoints.",
                "null_rule": "Either endpoint is unavailable or the observed origin is zero.",
                "zero_rule": "Both available endpoints have the same strictly positive value.",
            }
    return fields


TRANSITION_FEATURES = _transition_fields()
TRANSITION_COVERAGE_FIELDS = {
    "unavailable_origin_features": {
        "type": "list_string", "nullable": False, "unit": "state feature name",
        "definition": "State fields unavailable at the origin, in state dictionary order.",
    },
    "unavailable_destination_features": {
        "type": "list_string", "nullable": False, "unit": "state feature name",
        "definition": "State fields unavailable at the destination, in state dictionary order.",
    },
    "zero_origin_relative_features": {
        "type": "list_string", "nullable": False, "unit": "state feature name",
        "definition": "Relative-change fields with two available endpoints and an observed zero origin.",
    },
}


def _state_value(name, field, value):
    if value is None:
        return None
    column_type = field["type"]
    if column_type == _MONEY_TYPE:
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError(f"Invalid Decimal state endpoint for {name}")
    elif column_type == "int64":
        if isinstance(value, bool) or not isinstance(value, Integral) or not 0 <= value <= _INT64_MAX:
            raise ValueError(f"Invalid integer state endpoint for {name}")
        value = int(value)
    elif column_type == "float64":
        if isinstance(value, (bool, Integral)) or not isinstance(value, Real) or not isfinite(value):
            raise ValueError(f"Invalid Float64 state endpoint for {name}")
        value = float(value)
    else:
        raise ValueError(f"Unsupported state field type for {name}")
    if field["relative_change"] and value < 0:
        raise ValueError(f"Expected a nonnegative state endpoint for {name}")
    return value


def _difference_decimal(destination, origin):
    # Align the finite coefficients with enough precision for one carry digit.
    # Decimal arithmetic otherwise depends on the caller's active context.
    if not origin:
        return destination
    if not destination:
        return origin.copy_negate()
    if origin == destination:
        return Decimal(0)
    exponent = min(origin.as_tuple().exponent, destination.as_tuple().exponent)
    precision = max(origin.adjusted(), destination.adjusted()) - exponent + 2
    if precision > MAX_PREC:
        raise OverflowError("Monetary difference exceeds Decimal precision")
    exact = Context(prec=precision, Emin=MIN_EMIN, Emax=MAX_EMAX, traps=[Inexact, InvalidOperation, Overflow])
    try:
        return exact.subtract(destination, origin)
    except (Inexact, InvalidOperation, Overflow) as exc:
        raise OverflowError("Monetary difference does not fit exact Decimal arithmetic") from exc


def _float_change(value):
    try:
        result = float(value)
    except OverflowError as exc:
        raise OverflowError("F0 change exceeds Float64 range") from exc
    if not isfinite(result) or (result == 0 and value != 0):
        raise OverflowError("F0 change exceeds Float64 range")
    return result


def _relative_change(left, right, absolute):
    if not isinstance(absolute, Decimal):
        return _float_change((Fraction(right) - Fraction(left)) / Fraction(left))
    if not absolute:
        return 0.0
    shift = left.adjusted()
    # Float64 cannot represent a nonzero ratio at these orders of magnitude.
    if not -324 <= absolute.adjusted() - shift <= 309:
        raise OverflowError("F0 change exceeds Float64 range")

    def scaled(value):
        sign, digits, exponent = value.as_tuple()
        return Fraction(Decimal((sign, digits, exponent - shift)))

    # Cancel the common base-ten scale before creating exact integer ratios.
    return _float_change(scaled(absolute) / scaled(left))


def _require_ids(*values):
    if not all(isinstance(value, str) and value.strip() for value in values):
        raise ValueError("F0 observation identifiers must be nonblank strings")


def _states_by_key(rows):
    indexed = {}
    previous = {}
    next_session = {}
    ordinals = {}
    for row in rows:
        if set(row) != _STATE_FIELDS:
            raise ValueError("F0 state row fields do not match the state dictionary")
        player_id, session_id = row["player_id"], row["session_id"]
        _require_ids(player_id, session_id)
        key = player_id, session_id
        if key in indexed:
            raise ValueError("Duplicate F0 state observation key")
        indexed[key] = {name: _state_value(name, field, row[name]) for name, field in STATE_FEATURES.items()}
        preceding = previous.get(player_id)
        if preceding is None:
            ordinals[key] = 1
        else:
            ordinals[key] = ordinals[preceding] + 1
            next_session[preceding] = key
        previous[player_id] = key
    return indexed, next_session, ordinals


def _link_endpoints(link, states, next_session, ordinals):
    if not _LINK_FIELDS <= link.keys():
        raise ValueError("Common session link has missing fields")
    player_id, transition_id = link["player_id"], link["transition_id"]
    source, target = link["from_session_id"], link["to_session_id"]
    _require_ids(player_id, transition_id, source, target)
    origin, destination = (player_id, source), (player_id, target)
    if origin not in states or destination not in states:
        raise ValueError("Common session link endpoints must be F0 states of the link account")
    if next_session.get(origin) != destination:
        raise ValueError("Common session link endpoints must be consecutive in chronological order")
    if "transition_ordinal" in link and (type(link["transition_ordinal"]) is not int
                                         or link["transition_ordinal"] != ordinals[origin]):
        raise ValueError("Common session link ordinal does not match the origin session")
    if type(link["structurally_eligible"]) is not bool:
        raise ValueError("Common session link eligibility must be Boolean")
    return origin, destination


def _changes(player_id, transition_id, origin, destination):
    key = {"player_id": player_id, "transition_id": transition_id}
    row = key.copy()
    origin_unavailable = []
    destination_unavailable = []
    origin_zero = []
    for name, spec in STATE_FEATURES.items():
        left, right = origin[name], destination[name]
        if left is None:
            origin_unavailable.append(name)
        if right is None:
            destination_unavailable.append(name)
        absolute = relative = None
        if left is not None and right is not None:
            if spec["type"] == _MONEY_TYPE:
                absolute = _difference_decimal(right, left)
            else:
                absolute = right - left
                if spec["type"] == "float64":
                    absolute = _float_change(absolute)
            if spec["relative_change"]:
                if left == 0:
                    origin_zero.append(name)
                else:
                    relative = _relative_change(left, right, absolute)
        row[f"abs_change__{name}"] = absolute
        if spec["relative_change"]:
            row[f"rel_change__{name}"] = relative
    coverage = {
        **key,
        "unavailable_origin_features": origin_unavailable,
        "unavailable_destination_features": destination_unavailable,
        "zero_origin_relative_features": origin_zero,
    }
    return row, coverage


def extract_transitions(state_rows, links):
    """Return feature and coverage rows for structurally eligible common links.

    Supply complete state rows in common chronological order within each account.
    Their keys resolve link endpoints. Link eligibility and identifiers come from
    the verified common generation, and output preserves the supplied link order.
    """
    states, next_session, ordinals = _states_by_key(state_rows)
    rows = []
    coverage = []
    seen_links = set()
    seen_origins = set()
    for link in links:
        origin, destination = _link_endpoints(link, states, next_session, ordinals)
        key = link["player_id"], link["transition_id"]
        if key in seen_links or origin in seen_origins:
            raise ValueError("Duplicate common transition key or endpoint pair")
        seen_links.add(key)
        seen_origins.add(origin)
        if link["structurally_eligible"]:
            values, diagnostic = _changes(*key, states[origin], states[destination])
            rows.append(values)
            coverage.append(diagnostic)
    return rows, coverage
