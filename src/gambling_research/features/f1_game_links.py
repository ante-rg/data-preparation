"""Compare observed game composition directly across accepted adjacent links."""

from collections import Counter, defaultdict
from fractions import Fraction
from math import fsum

from .f0_readiness import _distribution
from .f1_game_pairs import game_totals, matched_game_means
from .f1_inputs import FUNDINGS
from .f1_readiness import _equal_group_distribution
from .f1_transition import _float_value


_SCOPE = "One structurally eligible common adjacent-session link within the same account and funding."
_ARITHMETIC = (
    "Compute game means, round weights and differences in exact native arithmetic. "
    "Convert EUR measures with frozen FX. Convert to Float64 only after calculation."
)

_FEATURES = {
    "jaccard": {
        "definition": "Jaccard overlap of the eligible, observed origin and destination game sets.",
        "interpretation": "Measures overlap in played games between the two adjacent sessions.",
        "formula": "Distinct games in both endpoints divided by distinct games in either endpoint.",
        "numerator": "Distinct observed games shared by both endpoints.",
        "denominator": "Distinct observed games in the union of both endpoint game sets.",
        "null_rule": "Neither endpoint has an eligible funding round.",
        "zero_rule": "At least one endpoint has eligible funding rounds and the observed game sets have no intersection.",
        "source_evidence": "Authenticated common link, session membership, funding, and exact source game identity of eligible rounds.",
        "game_comparison": "Exact observed game identity; counts each game once per funding and endpoint.",
        "relationship_to_other_families": (
            "F0 counts per-session games. This measures shared identity on a link. F2–F4 characterize sequences."
        ),
        "type": "float64", "unit": "fraction", "nullable": True,
    },
    "controlled_relative_change": {
        "definition": "Signed relative mean stake change standardized to the origin round mix over shared games.",
        "interpretation": "Measures change in recorded stake size within the games observed at both endpoints.",
        "formula": "Weighted destination per-game mean stake minus weighted origin per-game mean stake, divided by the weighted origin mean. "
                   "Both endpoint means use each shared game's origin round count divided by the total origin rounds on shared games.",
        "numerator": "Destination minus origin weighted mean stake using the same origin shared-game mix.",
        "denominator": "Strictly positive origin weighted mean stake on shared games.",
        "null_rule": "No shared game, no positive weighted origin stake, or no finite Float64 result.",
        "zero_rule": "The two exact weighted mean stakes coincide and the origin baseline is positive.",
        "source_evidence": "Authenticated eligible rounds with native stake and observed games on both endpoints of the common link.",
        "game_comparison": "Shared exact game identities; conditioning on shared games with an identical origin weighting at both endpoints.",
        "relationship_to_other_families": (
            "F0 mean stake changes use the full observed round mix. F1 response means concern trigger-bounded windows. "
            "This is a direct common-link measure. F2–F4 characterize sequences separately."
        ),
        "arithmetic": _ARITHMETIC,
        "type": "float64", "unit": "fraction", "nullable": True,
    },
}


def _coverage_field(kind, unit, definition, *, nullable=False):
    return {"type": kind, "unit": unit, "definition": definition, "nullable": nullable}


_COUNTS = {
    "origin_games": "Distinct observed origin games.",
    "destination_games": "Distinct observed destination games.",
    "shared_games": "Distinct observed games shared by both endpoints.",
    "destination_only_games": "Distinct destination games absent from the origin observation.",
    "origin_only_games": "Distinct origin games absent from the destination observation.",
    "origin_rounds": "Eligible origin rounds.",
    "destination_rounds": "Eligible destination rounds.",
    "origin_shared_rounds": "Eligible origin rounds in shared games.",
    "destination_shared_rounds": "Eligible destination rounds in shared games.",
}
_SHARES = {
    "origin_shared_round_share": "Origin rounds in shared games divided by eligible origin rounds. Null without origin rounds.",
    "destination_shared_round_share": "Destination rounds in shared games divided by eligible destination rounds. Null without destination rounds.",
}
_FLAGS = {
    "both_endpoints_observed": "Both endpoints have eligible rounds in the funding category.",
    "no_shared_games": "Both endpoints have observed gaming in the funding category and the observed game sets are disjoint.",
    "fx_available": "A positive exact frozen EUR coefficient is available for the account currency.",
    "unrestricted_positive_origin_mean": "The unrestricted comparison has an origin mean strictly above zero.",
    "controlled_positive_origin_mean": "The shared-game comparison has a weighted origin mean strictly above zero.",
}
_EUR = {
    "controlled_origin_mean_eur": "Origin mean after standardization to the origin round mix over shared games.",
    "controlled_destination_mean_eur": "Destination mean standardized to the same origin round mix over shared games.",
    "controlled_change_eur": "Signed destination minus origin mean stake under the shared-game standardization.",
    "unrestricted_change_eur": "Signed destination minus origin mean stake using all eligible rounds at each endpoint.",
    "unrestricted_minus_controlled_eur": "Unrestricted change minus standardized change on the same comparable link.",
}
_DIRECTIONS = {
    "unrestricted_direction": "Direction of the unrestricted mean stake change as minus one, zero or one.",
    "controlled_direction": "Direction of the standardized mean stake change as minus one, zero or one.",
}
_COVERAGE = {
    **{name: _coverage_field("int64", "count", meaning) for name, meaning in _COUNTS.items()},
    **{name: _coverage_field("float64", "fraction", meaning, nullable=True) for name, meaning in _SHARES.items()},
    **{name: _coverage_field("bool", "flag", meaning) for name, meaning in _FLAGS.items()},
    **{name: _coverage_field("float64", "EUR", meaning, nullable=True) | {"arithmetic": _ARITHMETIC}
       for name, meaning in _EUR.items()},
    **{name: _coverage_field("int64", "direction", meaning, nullable=True) for name, meaning in _DIRECTIONS.items()},
    "unrestricted_relative_change": _coverage_field(
        "float64", "fraction", "Unrestricted signed mean stake change divided by the positive unrestricted origin mean.",
        nullable=True,
    ),
    "unrestricted_minus_controlled_relative": _coverage_field(
        "float64", "fraction", "Unrestricted relative change minus standardized relative change on the same comparable link.",
        nullable=True,
    ),
    "sign_agreement": _coverage_field(
        "bool", "flag", "Exact native unrestricted and standardized changes share a direction. Two observed zeros agree.",
        nullable=True,
    ),
    "opposite_signs": _coverage_field(
        "bool", "flag", "Exact native unrestricted and standardized changes have opposite signs. Two nonzero changes are required.",
        nullable=True,
    ),
    "invalid_numeric_fields": _coverage_field(
        "list_string", "feature names", "Exact descriptors unavailable after finite Float64 export validation.",
    ),
}


def _funding_fields(fields, role):
    return {
        f"{funding}_game_link_{name}": spec | {
            "funding": funding, "group": "direct_link_composition", "observation_scope": _SCOPE,
            "evidence_role": role,
        }
        for funding in FUNDINGS
        for name, spec in fields.items()
    }


LINK_COMPOSITION_FEATURES = _funding_fields(_FEATURES, "direct-link")
LINK_COMPOSITION_COVERAGE = _funding_fields(_COVERAGE, "diagnostic")


def session_composition(session, games):
    """Build reusable game totals for one session, separately for each funding."""
    return {
        funding: game_totals(
            (round_ for block in session.blocks if block[0].funding == funding for round_ in block), games
        )
        for funding in FUNDINGS
    }


def _relative(delta, base):
    return delta / base if delta is not None and base > 0 else None


def _direction(delta):
    return (delta > 0) - (delta < 0) if delta is not None else None


def _link_values(origin, destination, rate):
    shared = origin.keys() & destination.keys()
    union_size = len(origin) + len(destination) - len(shared)
    origin_rounds = sum(count for count, _ in origin.values())
    destination_rounds = sum(count for count, _ in destination.values())
    origin_shared_rounds = sum(origin[game][0] for game in shared)
    destination_shared_rounds = sum(destination[game][0] for game in shared)

    both = bool(origin_rounds and destination_rounds)
    origin_mean = None
    unrestricted_delta = None
    if both:
        origin_mean = sum(Fraction(total) for _, total in origin.values()) / origin_rounds
        destination_mean = sum(Fraction(total) for _, total in destination.values()) / destination_rounds
        unrestricted_delta = destination_mean - origin_mean
    controlled_origin, controlled_destination = matched_game_means(origin, destination)
    controlled_delta = controlled_destination - controlled_origin if shared else None
    unrestricted_relative = _relative(unrestricted_delta, origin_mean)
    controlled_relative = _relative(controlled_delta, controlled_origin)

    unrestricted_direction = _direction(unrestricted_delta)
    controlled_direction = _direction(controlled_delta)
    relative_difference = (unrestricted_relative - controlled_relative
                           if unrestricted_relative is not None and controlled_relative is not None else None)
    paired_difference = unrestricted_delta - controlled_delta if shared else None
    exact_eur = {
        "controlled_origin_mean_eur": controlled_origin,
        "controlled_destination_mean_eur": controlled_destination,
        "controlled_change_eur": controlled_delta,
        "unrestricted_change_eur": unrestricted_delta,
        "unrestricted_minus_controlled_eur": paired_difference,
    }
    return {
        "origin_games": len(origin),
        "destination_games": len(destination),
        "shared_games": len(shared),
        "destination_only_games": len(destination) - len(shared),
        "origin_only_games": len(origin) - len(shared),
        "origin_rounds": origin_rounds,
        "destination_rounds": destination_rounds,
        "origin_shared_rounds": origin_shared_rounds,
        "destination_shared_rounds": destination_shared_rounds,
        "jaccard": Fraction(len(shared), union_size) if union_size else None,
        "origin_shared_round_share": Fraction(origin_shared_rounds, origin_rounds) if origin_rounds else None,
        "destination_shared_round_share": (
            Fraction(destination_shared_rounds, destination_rounds) if destination_rounds else None
        ),
        "both_endpoints_observed": both,
        "no_shared_games": both and not shared,
        "fx_available": rate is not None,
        "unrestricted_positive_origin_mean": origin_mean is not None and origin_mean > 0,
        "controlled_positive_origin_mean": controlled_origin is not None and controlled_origin > 0,
        **{name: value * rate if rate is not None and value is not None else None for name, value in exact_eur.items()},
        "unrestricted_relative_change": unrestricted_relative,
        "controlled_relative_change": controlled_relative,
        "unrestricted_minus_controlled_relative": relative_difference,
        "unrestricted_direction": unrestricted_direction,
        "controlled_direction": controlled_direction,
        "sign_agreement": unrestricted_direction == controlled_direction if shared else None,
        "opposite_signs": unrestricted_direction * controlled_direction == -1 if shared else None,
    }


def describe_link_composition(origin_totals, destination_totals, rate):
    """Compute directly scoped link composition features and coverage."""
    eur_rate = Fraction(rate) if rate is not None else None
    if eur_rate is not None and eur_rate <= 0:
        raise ValueError("Fixed EUR conversion requires a strictly positive rate")
    values = {}
    for funding in FUNDINGS:
        prefix = f"{funding}_game_link_"
        invalid = []
        for name, value in _link_values(origin_totals[funding], destination_totals[funding], eur_rate).items():
            column = prefix + name
            if value is not None and isinstance(value, Fraction):
                value = _float_value(value, column, invalid)
            values[column] = value
        values[prefix + "invalid_numeric_fields"] = invalid
    return values


def _support(conditions, accounts):
    by_account = Counter(account for condition, account in zip(conditions, accounts, strict=True) if condition)
    return {"links": sum(by_account.values()), "accounts": len(by_account),
            "links_per_contributing_account": _distribution(list(by_account.values()))}


def _proportion(flags, eligible, accounts):
    opportunities, positives = Counter(), Counter()
    for flag, observed, player in zip(flags, eligible, accounts, strict=True):
        if observed:
            opportunities[player] += 1
            positives[player] += bool(flag)
    return {
        "opportunity_links": sum(opportunities.values()),
        "opportunity_accounts": len(opportunities),
        "positive_links": sum(positives.values()),
        "positive_accounts": sum(count > 0 for count in positives.values()),
        "link_weighted_fraction": sum(positives.values()) / sum(opportunities.values()) if opportunities else None,
        "equal_account_weighted_fraction": (
            fsum(positives[player] / total for player, total in opportunities.items()) / len(opportunities)
            if opportunities else None
        ),
    }


def summarize_link_composition(rows):
    """Summarize opportunities and paired magnitudes without exposing account or game identifiers."""
    rows = tuple(rows)
    accounts = [row["player_id"] for row in rows]
    summary = {}
    for funding in FUNDINGS:
        columns = {name: [row[f"{funding}_game_link_{name}"] for row in rows]
                   for name in (*_FEATURES, *_COVERAGE)}
        both = columns["both_endpoints_observed"]
        shared = [count > 0 for count in columns["shared_games"]]
        paired = [value is not None for value in columns["sign_agreement"]]
        matched_measures = {}
        for scale, unrestricted, controlled, difference in (
            ("EUR", "unrestricted_change_eur", "controlled_change_eur", "unrestricted_minus_controlled_eur"),
            ("fraction", "unrestricted_relative_change", "controlled_relative_change",
             "unrestricted_minus_controlled_relative"),
        ):
            mask = [left is not None and right is not None for left, right
                    in zip(columns[unrestricted], columns[controlled], strict=True)]
            matched_measures[scale] = {
                "paired": _support(mask, accounts),
                **{name: _distribution([value for value, include in zip(columns[name], mask, strict=True) if include])
                   for name in (unrestricted, controlled, difference)},
                "sign_agreement": _proportion(columns["sign_agreement"], mask, accounts),
                "opposite_signs": _proportion(columns["opposite_signs"], mask, accounts),
            }
        summary[funding] = {
            "both_endpoints_observed": _support(both, accounts),
            "shared_games": _support(shared, accounts),
            "no_shared_games": _proportion(columns["no_shared_games"], both, accounts),
            "sign_agreement": _proportion(columns["sign_agreement"], paired, accounts),
            "opposite_signs": _proportion(columns["opposite_signs"], paired, accounts),
            "positive_controlled_origin_mean": _proportion(columns["controlled_positive_origin_mean"], shared, accounts),
            "positive_unrestricted_origin_mean": (
                _proportion(columns["unrestricted_positive_origin_mean"], both, accounts)
            ),
            "paired_change_distributions": matched_measures,
            "counts": {name: _distribution(columns[name]) for name in _COUNTS},
            "overlap": {name: {
                "link_weighted": _distribution(columns[name]),
                "equal_account_weighted": _equal_group_distribution(columns[name], accounts),
                "both_endpoints_observed": _distribution(
                    [value for value, include in zip(columns[name], both, strict=True) if include]
                ),
            } for name in ("jaccard", *_SHARES)},
            "invalid_numeric_fields": dict(Counter(field for fields in columns["invalid_numeric_fields"] for field in fields)),
        }
    return summary
