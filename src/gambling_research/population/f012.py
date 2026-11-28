"""Account-local F0–F2 adapters for verified retrospective common observations."""

from collections import Counter
from dataclasses import dataclass
from time import monotonic, process_time

import pyarrow as pa
import pyarrow.compute as pc

from audit import f0_session_pilot as f0_pilot
from audit import f1_game_aware_pilot as f1_game_pilot
from audit import f1_session_pilot as f1_pilot
from gambling_research.features import f2_session_cache as catch22_cache
from gambling_research.features.common_parquet import _is_digest
from gambling_research.features.f0_state import extract_account as extract_f0_states
from gambling_research.features.f0_transition import extract_transitions as extract_f0_transitions
from gambling_research.features.f2_session_matrices import VARIANTS, build_matrices, table_specs
from gambling_research.features.f2_session_signals import iter_blocks, segment_block
from gambling_research.features.family_publication import _dictionary, _schema, encode_table

F0_VERSION = f0_pilot.FAMILY_VERSION
F1_CONTROL_VERSION = f1_pilot.VERSION
F1_GAME_VERSION = f1_game_pilot.VERSION

F0_SPECS = f0_pilot.TABLE_SPECS
F1_CONTROL_SPECS = f1_pilot.TABLE_SPECS
F1_GAME_SPECS = f1_game_pilot.TABLE_SPECS
HISTORY_SCHEMA = f1_game_pilot.HISTORY_SCHEMA
F2_RUN_SCHEMA = catch22_cache._SCHEMA
F2_DIAGNOSTIC_SCHEMA = pa.schema(
    [pa.field(name, pa.string(), nullable=False)
     for name in ("player_id", "session_id", "block_id", "funding_source", "policy", "signal")]
    + [pa.field(name, pa.int64(), nullable=False)
       for name in ("observed_samples", "missing_samples", "undefined_samples", "invalid_samples",
                    "sequences", "game_boundaries")]
)


def _tables(prepared):
    return getattr(prepared, "tables", prepared)


def _encode(specs, rows):
    return {name: encode_table(*spec, rows[name]) for name, spec in specs.items()}


def _expected_keys(source):
    for name, table, key in (("state", "sessions", "session_id"), ("transition", "session_links", "transition_id")):
        rows = source[table]
        if isinstance(rows, pa.Table):
            if name == "transition":
                rows = rows.filter(rows["structurally_eligible"])
            yield name, rows.select(["player_id", key])
        else:
            rows = [row for row in rows if name == "state" or row["structurally_eligible"]]
            yield name, pa.table({col: pa.array([row[col] for row in rows], type=pa.string())
                                  for col in ("player_id", key)})


def _check_keys(tables, source):
    for scope, keys in _expected_keys(source):
        values = tables[scope + "s"]
        coverage = tables[scope + "_coverage"]
        for table in (values, coverage):
            for column in keys.column_names:
                if not keys[column].equals(table[column]):
                    raise ValueError(f"{scope} rows differ from ordered common keys")


def _elapsed(start):
    return {"wall_seconds": monotonic() - start[0], "cpu_seconds": process_time() - start[1]}


def project_f1_control(game_tables):
    """Expose the exact original F1 schema over authenticated game-aware tables."""
    if set(game_tables) != set(F1_GAME_SPECS):
        raise ValueError("Missing game-aware F1 feature or coverage table")
    projected = {}
    for name, (key, fields) in F1_CONTROL_SPECS.items():
        declared = _schema(*F1_GAME_SPECS[name])
        if not game_tables[name].schema.equals(declared, check_metadata=True):
            raise ValueError(f"Unexpected game-aware F1 schema for {name}")
        expected = _schema(key, fields)
        projected[name] = game_tables[name].select(expected.names)
        if not projected[name].schema.equals(expected, check_metadata=True):
            raise ValueError(f"Original F1 physical schema differs for {name}")
    return projected


def _history_table(rows, source):
    state = {row["session_id"] for row in source["sessions"]}
    links = {row["transition_id"] for row in source["session_links"] if row["structurally_eligible"]}
    account = source["players"][0]["player_id"]
    ordinals = Counter()
    position = -1
    for row in rows:
        if set(row) != set(HISTORY_SCHEMA.names):
            raise ValueError("F1 historical fields differ from the accepted schema")
        scope, observation, destination = row["scope"], row["observation_id"], row["destination_position"]
        if (
            row["player_id"] != account
            or observation not in (links if scope.startswith("cross_") else state)
            or not row["origin_position"] < destination
            or destination < position
        ):
            raise ValueError("F1 historical context is not aligned to the common chronology")
        position = destination
        group = scope, observation
        ordinals[group] += 1
        if row["comparison_ordinal"] != ordinals[group]:
            raise ValueError("F1 historical opportunity ordinals differ from common chronology")
    return pa.Table.from_pylist(rows, schema=HISTORY_SCHEMA)


@dataclass(frozen=True, slots=True)
class F01Account:
    f0: dict[str, pa.Table]
    f1_game: dict[str, pa.Table]
    history: pa.Table
    telemetry: dict

    @property
    def f1_control(self):
        return project_f1_control(self.f1_game)


def extract_f01(view, prepared, *, fx, config, gaming_gap_ns):
    """Score F0 and both F1 variants from a single admitted account view."""
    source = _tables(prepared)
    if len(source["players"]) != 1:
        raise ValueError("F0/F1 extraction requires one admitted account")
    if config.loss_to_deposit_mode != "next_deposit":
        raise ValueError("F1 requires the accepted next-deposit policy")

    started = monotonic(), process_time()
    states, coverage = extract_f0_states(view, source["sessions"], source["gaming_blocks"], source["context"], fx)
    transitions, transition_coverage = extract_f0_transitions(states, source["session_links"])
    f0 = _encode(F0_SPECS, {"states": states, "transitions": transitions, "state_coverage": coverage,
                            "transition_coverage": transition_coverage})
    _check_keys(f0, source)
    f0_time = _elapsed(started)

    started = monotonic(), process_time()
    control_rows = f1_pilot.calculate_account(view, source, fx=fx, config=config, gaming_gap_ns=gaming_gap_ns)
    controls = _encode(F1_CONTROL_SPECS, control_rows)
    originals = {name: {row[key]: row for row in controls[name].to_pylist()}
                 for name, (key, _) in F1_CONTROL_SPECS.items()}
    control_time = _elapsed(started)

    started = monotonic(), process_time()
    supplements, opportunities = f1_game_pilot._account(view, source, originals, fx, config, gaming_gap_ns)
    f1_game = f1_game_pilot._assemble(controls, _encode(f1_game_pilot.SUPPLEMENT_SPECS, supplements))
    _check_keys(f1_game, source)
    history = _history_table(opportunities, source)
    game_time = _elapsed(started)

    started = monotonic(), process_time()
    projected = project_f1_control(f1_game)
    if any(not table.equals(projected[name], check_metadata=True) for name, table in controls.items()):
        raise ValueError("Original F1 projection differs from its separately calculated control")
    return F01Account(f0, f1_game, history, {
        "f0": f0_time,
        "f1_control": control_time,
        "f1_game_supplement_and_history": game_time,
        "f1_projection_verification": _elapsed(started),
        "f1_projection_avoided_typed_bytes": sum(table.nbytes for table in controls.values()),
        "f1_history_typed_bytes": history.nbytes,
    })


def _variant(representation):
    name = representation.removeprefix("F2-")
    try:
        return VARIANTS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown population F2 representation {representation}") from exc


def representation_dictionary(representation):
    """Return the accepted ordered fields and their representation-specific definitions."""
    if representation in {"F0", F0_VERSION, f"F0/{F0_VERSION}"}:
        family, version, specs = "F0", F0_VERSION, F0_SPECS
    elif representation in {"F1", F1_CONTROL_VERSION, f"F1/{F1_CONTROL_VERSION}"}:
        family, version, specs = "F1", F1_CONTROL_VERSION, F1_CONTROL_SPECS
    elif representation in {"F1-GAME", F1_GAME_VERSION, f"F1/{F1_GAME_VERSION}"}:
        family, version, specs = "F1", F1_GAME_VERSION, F1_GAME_SPECS
    else:
        family = "F2"
        version = f"session-catch22-v1-{representation.removeprefix('F2-')}"
        specs = table_specs(*_variant(representation))
    return _dictionary(specs, {"family": family, "family_version": version})


@dataclass(frozen=True, slots=True)
class F2Account:
    player_id: str
    source_sha256: str
    runs: pa.Table
    block_diagnostics: pa.Table
    statistics: dict


def extract_f2_account(view, prepared, *, source_sha256):
    """Compute each unique admissible catch22 run once within its complete account."""
    started = monotonic(), process_time()
    source = _tables(prepared)
    if not _is_digest(source_sha256) or len(source["players"]) != 1:
        raise ValueError("F2 accepts one admitted account bound to its source digest")
    player_id = source["players"][0]["player_id"]
    cache = catch22_cache.RunCache()
    diagnostics = []
    for block, rounds in iter_blocks(view, source["sessions"], source["gaming_blocks"]):
        if block["player_id"] != player_id:
            raise ValueError("F2 block is outside the admitted account")
        runs, coverage = segment_block(rounds)
        for run in runs:
            cache.add(block, run, source_sha256=source_sha256)
        keys = {name: block[name] for name in ("player_id", "session_id", "block_id", "funding_source")}
        diagnostics.extend(keys | row for row in coverage)
    rows = list(cache.rows())
    run_table = pa.Table.from_pylist(rows, schema=F2_RUN_SCHEMA)
    diagnostic_table = pa.Table.from_pylist(diagnostics, schema=F2_DIAGNOSTIC_SCHEMA)
    run_weights = Counter()
    for row in rows:
        for policy in row["policies"]:
            run_weights[(policy, row["signal"], row["status"])] += 1
    summary = cache.statistics() | {
        "unique_run_samples": sum(row["finite_samples"] for row in rows),
        "max_run_samples": max((row["finite_samples"] for row in rows), default=0),
        "rows": len(rows),
        "run_typed_bytes": run_table.nbytes,
        "diagnostic_typed_bytes": diagnostic_table.nbytes,
        "eligibility": [
            {"policy": policy, "signal": signal, "status": status, "runs": count}
            for (policy, signal, status), count in sorted(run_weights.items())
        ],
        "resource": _elapsed(started),
    }
    return F2Account(player_id, source_sha256, run_table, diagnostic_table, summary)


def derive_f2(prepared, runs, variant):
    """Derive one representation against one shard's ordered common grid."""
    source = _tables(prepared)
    if not isinstance(runs, pa.Table) or not runs.schema.equals(F2_RUN_SCHEMA, check_metadata=True):
        raise ValueError("F2 derivation requires an authenticated typed cache table")
    tables = build_matrices(source["sessions"], source["session_links"], runs, *_variant(variant)).tables
    _check_keys(tables, source)
    return tables


def _binding(common_sha256, ordered_sources):
    pairs = [list(item) for item in ordered_sources]
    if not _is_digest(common_sha256) or not pairs or any(
        len(pair) != 2 or any(not _is_digest(value) for value in pair) for pair in pairs
    ) or len(pairs) != len({pair[0] for pair in pairs}):
        raise ValueError("F2 cache needs a pinned common shard and unique, ordered source digests")
    return {"common_sha256": common_sha256, "ordered_sources": pairs}


def _verify_rows(runs, binding):
    order = {player: index for index, (player, _) in enumerate(binding["ordered_sources"])}
    sources = dict(binding["ordered_sources"])
    previous = -1
    for batch in runs.select(["player_id", "source_sha256"]).to_batches():
        for row in batch.to_pylist():
            player = row["player_id"]
            if sources.get(player) != row["source_sha256"] or order[player] < previous:
                raise ValueError("F2 cache run does not match the ordered shard sources")
            previous = order[player]


def publish_f2_shard(directory, accounts, *, common_sha256, ordered_sources):
    """Persist one bounded immutable cache shard with the accepted F2 physical format."""
    binding = _binding(common_sha256, ordered_sources)
    accounts = tuple(accounts)
    if [[account.player_id, account.source_sha256] for account in accounts] != binding["ordered_sources"]:
        raise ValueError("F2 cache account records differ from the ordered shard sources")
    diagnostics = []
    statistics = []
    for account in accounts:
        if not account.runs.schema.equals(F2_RUN_SCHEMA, check_metadata=True):
            raise ValueError("F2 account run evidence has an unexpected schema")
        _verify_rows(account.runs, {"ordered_sources": [[account.player_id, account.source_sha256]]})
        if not account.block_diagnostics.schema.equals(F2_DIAGNOSTIC_SCHEMA, check_metadata=True):
            raise ValueError("F2 account block diagnostics have an unexpected schema")
        if pc.any(pc.not_equal(account.block_diagnostics["player_id"], account.player_id)).as_py():
            raise ValueError("F2 account block diagnostics refer to a different account")
        diagnostics.extend(account.block_diagnostics.to_pylist())
        statistics.append(account.statistics)

    def rows():
        for account in accounts:
            for batch in account.runs.to_batches():
                yield from batch.to_pylist()

    catch22_cache.publish_cache(directory, rows(), metadata={"input_binding": binding},
                               documents={"block_diagnostics.json": diagnostics, "accounts.json": statistics})
    return open_f2_shard(directory, common_sha256=common_sha256, ordered_sources=binding["ordered_sources"],
                         expected_manifest_sha256=(directory / "provenance.sha256").read_text().strip())


def open_f2_shard(directory, *, common_sha256, ordered_sources, expected_manifest_sha256):
    """Verify a pinned F2 shard and its exact ordered account and source membership."""
    if not _is_digest(expected_manifest_sha256):
        raise ValueError("An externally pinned F2 cache manifest SHA-256 is required")
    binding = _binding(common_sha256, ordered_sources)
    cache = catch22_cache.read_cache(directory, expected_manifest_sha256=expected_manifest_sha256)
    if cache.manifest.get("input_binding") != binding:
        raise ValueError("F2 cache does not match the required common and source binding")
    _verify_rows(cache.table, binding)
    return cache
