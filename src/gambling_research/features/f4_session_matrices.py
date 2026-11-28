"""Session-level summaries and adjacent changes from a single frozen F4 model."""

from collections import Counter, defaultdict
from itertools import combinations
from math import isfinite

import numpy as np
import pyarrow as pa

from .common_parquet import _is_digest
from .f4_data import ANNOTATION_FIELDS, FUNDING, MIN_MODELED_ROUNDS
from .f4_features import _definitions, _fragments, _summarize
from .family_publication import encode_table


_SWITCH_COUNT = "f4__switch_count"
_STATE_COUNTS = {
    "eligible_rounds": ("rounds", "Accepted eligible rounds in the activity session."),
    "source_blocks": ("blocks", "Accepted gaming blocks in the activity session."),
    "compatible_pairs": ("round pairs", "Consecutive eligible round pairs within accepted gaming blocks."),
    "game_switches": ("round pairs", "Within-block compatible pairs with a different observed game ID."),
    "game_boundaries": ("boundaries", "Additional fragment starts introduced by game-aware segmentation."),
    "policy_fragments": ("fragments", "Fragments after the sequence policy and before emission availability checks."),
    "valid_fragments": ("fragments", "Consecutive valid fragments before warm-up and minimum length."),
    "missing_emission_boundaries": ("boundaries", "Additional fragment starts after unavailable emissions."),
    "unsupported_currency_rounds": ("rounds", "Eligible rounds without a frozen currency scale."),
    "unusable_fx_rounds": ("rounds", "Eligible rounds with an unusable frozen FX conversion."),
    "unscorable_rounds": ("rounds", "Eligible rounds with unusable emissions, apart from unsupported reference scales."),
    "warmup_rounds": ("rounds", "First eligible valid round excluded from each valid fragment."),
    "short_fragment_rounds": ("rounds", "Rounds after warm-up excluded by minimum fragment length."),
    "short_fragments": ("fragments", "Valid fragments with fewer than five rounds after warm-up."),
    "modeled_rounds": ("rounds", "Rounds scored by the frozen model."),
    "sequences": ("fragments", "Independent modeled fragments scored by the frozen model."),
}
_TERMINAL = {
    "final_round_offset": ("int64", "rounds", "Eligible rounds after the last modeled round."),
    "final_activity_offset_seconds": ("float64", "seconds", "Elapsed time from the last modeled round to the last recorded qualifying activity."),
    "terminal_eligible_round_modeled": ("bool", "indicator", "Whether the last eligible round is the last modeled round."),
}
_STATUS = ("converted", "missing_currency", "invalid_currency", "unsupported_currency",
           "missing_amount", "invalid_amount", "unrepresentable_amount")


def _field(kind, unit, definition, *, nullable=False):
    return {"type": kind, "unit": unit, "definition": definition, "nullable": nullable}


def _state_fields(states):
    if type(states) is not int or not 1 <= states <= 4:
        raise ValueError("F4 matrix state count must be from one through four")
    no_rounds = "The session has no modeled rounds."
    fields = {}
    for name, (unit, definition) in _definitions(states).items():
        null = no_rounds
        zero = "The defined summary is exactly zero at Float64 precision."
        if "_to_" in name:
            null += " The fraction is also null when the source state has no outgoing decoded edge."
            zero = "There is an outgoing decoded edge but none goes to the destination state."
        elif name.endswith("_dwell_mean_rounds"):
            complete = "complete " if name.endswith("_complete_dwell_mean_rounds") else ""
            null += f" The mean is also null when the state has no {complete}observed run."
            zero = "A defined dwell has positive round length."
        elif name.endswith("_runs"):
            zero = "No run satisfies this definition in a scoreable session."
        elif name == "f4__switch_rate":
            null += " The rate is also null when there are no within-fragment edges."
            zero = "Within-fragment edges are present and no decoded state switches."
        fields[name] = _field("int64" if unit == "count" else "float64", unit, definition, nullable=True) | {
            "null_rule": null, "zero_rule": zero,
        }
    fields[_SWITCH_COUNT] = _field(
        "int64", "count", "Number of Viterbi state changes along within-fragment edges.", nullable=True,
    ) | {"null_rule": no_rounds, "zero_rule": "No within-fragment decoded state switch occurred."}
    return fields


def table_specs(states):
    """Declare predictors and diagnostics for a frozen state count."""
    predictors = _state_fields(states)
    transitions = {
        f"{name}_change": _field(
            field["type"], field["unit"],
            f"Destination minus origin using {name} from the same frozen model and transformation. "
            "Each endpoint is summarized independently.", nullable=True,
        ) | {
            "null_rule": "Either endpoint has an unavailable descriptor.",
            "zero_rule": "Both endpoint descriptors are defined and equal.",
        }
        for name, field in predictors.items()
    }
    coverage = {
        "frozen_model_sha256": _field("string", "digest", "Frozen HMM, GMM and transformation artifact identity."),
        "currency": _field("string", "ISO code", "Recorded native account currency."),
        "financial_only": _field("bool", "indicator", "Accepted common session has financial activity and no eligible rounds."),
        "scoreable": _field("bool", "indicator", "At least one modeled fragment was scored."),
        "available_features": _field("int64", "features", "Number of defined intrinsic descriptors."),
        "within_fragment_edges": _field("int64", "round pairs", "Modeled Viterbi edges used in switching statistics."),
    }
    coverage.update({name: _field("int64", unit, definition)
                     for name, (unit, definition) in _STATE_COUNTS.items()})
    coverage.update({name: _field(kind, unit, definition, nullable=True)
                     for name, (kind, unit, definition) in _TERMINAL.items()})
    coverage.update({
        name: _field("int64", "records", f"Observed {name.replace('_', ' ')} before modeled rounds within compatible fragments.")
        for name in ANNOTATION_FIELDS
    })
    coverage.update({
        f"fx_{status}_rounds": _field("int64", "rounds", f"Rounds assigned EUR conversion status {status}.")
        for status in _STATUS
    })
    for funding in FUNDING:
        coverage.update({
            f"{funding.lower()}_{name}": _field("int64", unit, f"{funding} coverage. {definition}")
            for name, (unit, definition) in _STATE_COUNTS.items()
        })

    links = {
        "frozen_model_sha256": coverage["frozen_model_sha256"],
        "available_feature_pairs": _field("int64", "features", "Descriptors available at both endpoints."),
        "scoreable": _field("bool", "indicator", "Both endpoints have a modeled fragment."),
    }
    for endpoint in ("origin", "destination"):
        for name in ("financial_only", "scoreable", "modeled_rounds", "within_fragment_edges",
                     "available_features", *_TERMINAL):
            links[f"{endpoint}_{name}"] = coverage[name] | {
                "definition": f"{endpoint.capitalize()} session. {coverage[name]['definition']}",
            }
    links.update({
        f"{name}_endpoints": _field(
            "int64", "endpoint mask", "Bit 1 denotes defined at the origin and bit 2 at the destination.",
        ) | {"allowed": [0, 1, 2, 3]}
        for name in predictors
    })
    return {"states": ("session_id", predictors), "transitions": ("transition_id", transitions),
            "state_coverage": ("session_id", coverage), "transition_coverage": ("transition_id", links)}


def legacy_mapping(states):
    """Map every verified legacy descriptor and diagnostic to its session counterpart."""
    return {
        "legacy_scope": "One row per account observation, re-evaluated inside each common activity session.",
        "legacy_features": {name: {"session_feature": name, "adjacent_change": f"{name}_change",
                                  "adaptation": "Same formula over independently scored session fragments."}
                            for name in _definitions(states)},
        "legacy_coverage": {"observation_id": "player_id and session_id", "modeled_rounds": "modeled_rounds",
                            "within_fragment_edges": "within_fragment_edges", "final_round_offset": "final_round_offset"},
        "added_features": {_SWITCH_COUNT: "Exact integer numerator of the verified within-fragment switch rate."},
        "added_terminal_coverage": ["final_activity_offset_seconds", "terminal_eligible_round_modeled"],
        "state_identity": "State labels are ordered inside the associated frozen model. Labels do not align variants.",
    }


def _common_round_ranges(common, sessions):
    blocks = defaultdict(list)
    for block in common.tables["gaming_blocks"].select(
        ["player_id", "session_id", "block_id", "funding_source", "round_count"],
    ).to_pylist():
        blocks[block["session_id"]].append(block)

    ranges, next_round, known_blocks = {}, defaultdict(int), set()
    for session in sessions:
        player, session_id = session["player_id"], session["session_id"]
        start = next_round[player]
        offset = start
        owned = {}
        for block in blocks.pop(session_id, ()):
            block_id = block["block_id"]
            if block["player_id"] != player or block_id in known_blocks or block["round_count"] <= 0:
                raise ValueError("Invalid common F4 gaming block")
            known_blocks.add(block_id)
            end = offset + block["round_count"]
            owned[block_id] = (block["funding_source"], offset, end)
            offset = end
        if offset - start != session["eligible_round_count"] or len(owned) != session["gaming_block_count"]:
            raise ValueError("F4 common gaming block counts disagree with the containing session")
        ranges[session_id] = (start, offset, owned)
        next_round[player] = offset
    if blocks:
        raise ValueError("F4 common gaming blocks must resolve to a session")
    return ranges


def _group_fragments(batch, inference, states, players, ranges):
    by_session = defaultdict(list)
    for player, fragments in _fragments(batch, inference, states).items():
        for fragment in fragments:
            sequence, _, decoded, _ = fragment
            session_id = sequence.session_id
            if players.get(session_id) != player:
                raise ValueError("F4 fragment must belong to a common session of its account")
            _, _, blocks = ranges[session_id]
            if sequence.block_id not in blocks:
                raise ValueError("F4 fragment must belong to a common block of its session")
            funding, start, stop = blocks[sequence.block_id]
            rounds, source, times = map(np.asarray, (sequence.round_positions, sequence.source_positions, sequence.time_ns))
            arrays = (rounds, source, times)
            if (any(array.shape != decoded.shape or not np.issubdtype(array.dtype, np.integer) for array in arrays)
                    or funding != sequence.funding or len(decoded) < MIN_MODELED_ROUNDS
                    or not start < rounds[0] <= rounds[-1] < stop
                    or np.any(np.diff(rounds) != 1)
                    or np.any(source[1:] <= source[:-1]) or np.any(times[1:] < times[:-1])):
                raise ValueError("F4 fragment coordinates, funding or minimum length differ from the common block")
            by_session[session_id].append(fragment)
    return by_session


def _build_state(session, fragments, states, diagnostics, bounds, model_sha256):
    start, stop, blocks = bounds
    key = {name: session[name] for name in ("player_id", "session_id")}
    definitions = _definitions(states)
    fields, observed = _summarize(fragments, states, stop, definitions)
    if any(value is not None and not isfinite(value) for value in fields.values()):
        raise FloatingPointError("F4 session summary produced a nonfinite value")
    counts = {name: diagnostics[name] for name in _STATE_COUNTS}
    scoreable = bool(observed["modeled_rounds"])
    last_eligible = stop - 1 if stop > start else None
    if (diagnostics["last_eligible_round_position"] != last_eligible
            or counts["eligible_rounds"] != session["eligible_round_count"] or counts["source_blocks"] != len(blocks)
            or counts["modeled_rounds"] != observed["modeled_rounds"] or counts["sequences"] != len(fragments)):
        raise ValueError("F4 session coverage disagrees with the common or modeled round population")
    fields[_SWITCH_COUNT] = sum(
        int(np.count_nonzero(path[1:] != path[:-1])) for _, _, path, _ in fragments
    ) if scoreable else None
    offset = observed["final_round_offset"]
    terminal = {name: None for name in _TERMINAL}
    if scoreable:
        last_time_ns = int(fragments[-1][0].time_ns[-1])
        eligible_ns = diagnostics["last_eligible_time_ns"]
        activity_ns = session["last_activity_ns"]
        if (eligible_ns is None or not last_time_ns <= eligible_ns <= activity_ns
                or offset == 0 and last_time_ns != eligible_ns):
            raise ValueError("F4 terminal round times differ from the common activity envelope")
        terminal.update(final_round_offset=offset, final_activity_offset_seconds=(activity_ns - last_time_ns) / 10**9,
                        terminal_eligible_round_modeled=offset == 0)
    coverage = key | counts | terminal | {
        "frozen_model_sha256": model_sha256,
        "currency": diagnostics["currency"],
        "financial_only": session["financial_only"],
        "scoreable": scoreable,
        "available_features": sum(value is not None for value in fields.values()),
        "within_fragment_edges": observed["within_fragment_edges"],
    }
    coverage.update({name: diagnostics[name] for name in ANNOTATION_FIELDS})
    coverage.update({f"fx_{status}_rounds": diagnostics["fx_status_counts"].get(status, 0)
                     for status in _STATUS})
    for funding in FUNDING:
        fund = diagnostics["by_funding"][funding]
        coverage.update({f"{funding.lower()}_{name}": fund[name] for name in _STATE_COUNTS})
    return key | fields, coverage


def _build_transition(link, state_rows, coverage_rows, predictors):
    key = {name: link[name] for name in ("player_id", "transition_id")}
    origin_id, destination_id = link["from_session_id"], link["to_session_id"]
    origin, destination = state_rows[origin_id], state_rows[destination_id]
    origin_coverage, destination_coverage = coverage_rows[origin_id], coverage_rows[destination_id]
    if not origin["player_id"] == destination["player_id"] == key["player_id"]:
        raise ValueError("F4 transition endpoints do not belong to the common link account")
    model_sha256 = origin_coverage["frozen_model_sha256"]
    if destination_coverage["frozen_model_sha256"] != model_sha256:
        raise ValueError("F4 adjacent session changes require the same frozen model at both endpoints")
    changes, diagnostics = key.copy(), key | {
        "frozen_model_sha256": model_sha256,
        "scoreable": origin_coverage["scoreable"] and destination_coverage["scoreable"],
    }
    for endpoint, row in (("origin", origin_coverage), ("destination", destination_coverage)):
        diagnostics.update({f"{endpoint}_{name}": row[name] for name in (
            "financial_only", "scoreable", "modeled_rounds", "within_fragment_edges", "available_features", *_TERMINAL,
        )})
    available_pairs = 0
    for name in predictors:
        left, right = origin[name], destination[name]
        endpoints = int(left is not None) + 2 * int(right is not None)
        value = right - left if endpoints == 3 else None
        if value is not None and not isfinite(value):
            raise FloatingPointError("F4 adjacent session difference is nonfinite")
        changes[f"{name}_change"] = value
        diagnostics[f"{name}_endpoints"] = endpoints
        available_pairs += endpoints == 3
    diagnostics["available_feature_pairs"] = available_pairs
    return changes, diagnostics


def build_matrices(common, batch, inference, states, session_coverage, model_sha256):
    """Summarize one model on all ordered common sessions and structurally eligible links."""
    if not _is_digest(model_sha256):
        raise ValueError("F4 matrices require a frozen model SHA-256 digest")
    specs = table_specs(states)
    columns = common.tables["sessions"].select([
        "player_id", "session_id", "eligible_round_count", "gaming_block_count", "financial_only", "last_activity_utc",
    ])
    columns = columns.set_column(
        5, "last_activity_ns", columns["last_activity_utc"].cast(pa.int64()),
    )
    sessions = columns.to_pylist()
    players = {row["session_id"]: row["player_id"] for row in sessions}
    if len(players) != len(sessions) or players.keys() != session_coverage.keys():
        raise ValueError("F4 coverage must match the unique common session keys")
    bounds = _common_round_ranges(common, sessions)
    grouped = _group_fragments(batch, inference, states, players, bounds)
    rows = {name: [] for name in specs}
    predictors = specs["states"][1]
    intrinsic, coverage = {}, {}
    for session in sessions:
        session_id = session["session_id"]
        fields, diagnostics = _build_state(
            session, grouped[session_id], states, session_coverage[session_id], bounds[session_id], model_sha256,
        )
        intrinsic[session_id] = fields
        coverage[session_id] = diagnostics
        rows["states"].append(fields)
        rows["state_coverage"].append(diagnostics)

    links = common.tables["session_links"]
    eligible = links.filter(links["structurally_eligible"])
    for link in eligible.select(["player_id", "transition_id", "from_session_id", "to_session_id"]).to_pylist():
        transition, diagnostics = _build_transition(link, intrinsic, coverage, predictors)
        rows["transitions"].append(transition)
        rows["transition_coverage"].append(diagnostics)
    return specs, {name: encode_table(*spec, rows[name]) for name, spec in specs.items()}


def _distribution(values):
    if not values.size:
        return {"n": 0}
    scale = max(abs(float(values.min())), abs(float(values.max()))) or 1.
    scaled = values / scale
    bounds = np.quantile(scaled, [0, .25, .5, .75, .95, 1]) * scale
    return {"n": int(values.size), "mean": float(scaled.mean() * scale),
            **dict(zip(("min", "p25", "median", "p75", "p95", "max"), bounds.tolist(), strict=True))}


def _redundancy(values, names):
    pairs = []
    for left, right in combinations(range(len(names)), 2):
        x, y = values[:, left], values[:, right]
        matched = np.isfinite(x) & np.isfinite(y)
        x, y = x[matched], y[matched]
        if len(x) < 3 or x.min() == x.max() or y.min() == y.max():
            continue
        coefficient = np.corrcoef(x / np.max(np.abs(x)), y / np.max(np.abs(y)))[0, 1]
        if isfinite(coefficient):
            pairs.append({"features": [names[left], names[right]], "shared_rows": len(x),
                          "pearson": float(coefficient)})
    return {
        "minimum_shared_rows": 3,
        "absolute_pearson": _distribution(np.asarray([abs(row["pearson"]) for row in pairs])),
        "pairs_at_least_0_90": [row for row in pairs if abs(row["pearson"]) >= .90],
    }


def _readiness(table, coverage, assignments, name):
    players = np.asarray(table["player_id"].to_pylist(), dtype=str)
    phases = np.array([assignments[player] for player in players], dtype=str)
    covered = np.asarray(coverage["scoreable"].to_pylist(), dtype=bool)
    names = table.column_names[2:]
    values = np.column_stack([table[column].to_numpy(zero_copy_only=False) for column in names]).astype(np.float64)
    result = {}
    for phase in ("all", "discovery", "application"):
        mask = np.ones(len(players), dtype=bool) if phase == "all" else phases == phase
        scoped = values[mask]
        features = {}
        for feature, column in zip(names, scoped.T, strict=True):
            finite = column[np.isfinite(column)]
            features[feature] = {
                "available": int(finite.size), "null": int(column.size - finite.size),
                "zero": int((finite == 0).sum()), "all_null": finite.size == 0,
                "constant": bool(finite.size and finite.min() == finite.max()), "distribution": _distribution(finite),
            }
        result[phase] = report = {
            "rows": int(mask.sum()), "scoreable_rows": int((mask & covered).sum()),
            "accounts": len(set(players[mask])), "scoreable_accounts": len(set(players[mask & covered])),
            "features": features, "redundancy": _redundancy(scoped, names),
            "constant_columns": [feature for feature, row in features.items() if row["constant"]],
            "all_null_columns": [feature for feature, row in features.items() if row["all_null"]],
        }
        report.update({field: sum(row[field] for row in features.values()) for field in ("available", "null", "zero")})
        if name == "states":
            currencies = np.asarray(coverage["currency"].to_pylist(), dtype=str)
            rows = coverage.filter(pa.array(mask)).to_pylist()
            report["structural_totals"] = {field: sum(row[field] for row in rows) for field in _STATE_COUNTS}
            report["by_funding"] = {funding: {field: sum(row[f"{funding.lower()}_{field}"] for row in rows)
                                             for field in _STATE_COUNTS} for funding in FUNDING}
            by_currency = defaultdict(Counter)
            for row in rows:
                bucket = by_currency[row["currency"]]
                bucket.update({field: row[field] for field in _STATE_COUNTS})
                bucket["sessions"] += 1
                bucket["scoreable_sessions"] += row["scoreable"]
            for currency, bucket in by_currency.items():
                within_currency = mask & (currencies == currency)
                bucket["accounts"] = len(set(players[within_currency]))
                bucket["scoreable_accounts"] = len(set(players[within_currency & covered]))
            report["by_currency"] = {code: dict(bucket) for code, bucket in sorted(by_currency.items())}
            report["financial_only_sessions"] = sum(row["financial_only"] for row in rows)
            report["sessions_with_terminal_round_modeled"] = sum(row["terminal_eligible_round_modeled"] is True for row in rows)
        else:
            report["endpoint_bit_counts"] = {}
            for feature in names:
                bits = coverage[f"{feature.removesuffix('_change')}_endpoints"].to_numpy(zero_copy_only=False)[mask]
                report["endpoint_bit_counts"][feature] = {str(bit): int((bits == bit).sum()) for bit in range(4)}
            for endpoint in ("origin", "destination"):
                usable = coverage[f"{endpoint}_scoreable"].to_numpy(zero_copy_only=False)
                report[f"{endpoint}_scoreable_rows"] = int((mask & usable).sum())
    return result


def analyze_variant(tables, assignments):
    """Keep feature readiness and coverage separate for discovery and internal application."""
    if set(assignments.values()) - {"discovery", "application"}:
        raise ValueError("F4 analytical partitions must be discovery or application")
    analysis = {
        name: _readiness(tables[name], tables[coverage], assignments, name)
        for name, coverage in (("states", "state_coverage"), ("transitions", "transition_coverage"))
    }
    return {"partitions": {phase: {name: reports[phase] for name, reports in analysis.items()}
                           for phase in ("all", "discovery", "application")}}
