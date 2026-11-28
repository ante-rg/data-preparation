"""Serial account traversal and ordered population shards."""
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path
import sqlite3
from time import monotonic, process_time
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from gambling_research.behavioral.config import BehavioralConfig
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.common_data import prepare_common_account
from gambling_research.features.common_fields import FIELDS, PRIMARY_KEYS
from gambling_research.features.common_parquet import ROW_GROUP_SIZE, _make_table, parquet_schema
from gambling_research.features.extraction import prepare_history
from gambling_research.features.fixed_fx import FixedFXSnapshot

from . import f012, f3, f4
from .checkpoint import StageCheckpoint, atomic_json, restricted_directory
from .plan import CONFIGS
from .scope import AccessGrant, CommonBinding, FX_PATH, RawOpener, fingerprint

F2_VARIANTS = tuple(f"F2-{policy}{weight}" for policy in "AB" for weight in (1, 2, 3))
F4_VARIANTS = ("F4-A1", "F4-A2", "F4-B2")
F01_REPS = ("F0", "F1", "F1-GAME")
FAMILY_TABLES = ("states", "transitions", "state_coverage", "transition_coverage")
KEYS = {"state": ("player_id", "session_id"), "transition": ("player_id", "transition_id")}


def write_table(path, table):
    pq.write_table(table, path, row_group_size=ROW_GROUP_SIZE, version="2.6")


def family_file(representation, table):
    return f"{representation}.{table}.parquet"


def common_tables(path):
    return {name: pq.read_table(path / f"{name}.parquet") for name in FIELDS}


def observation_tables(tables):
    links = tables["session_links"]
    return {"state": tables["sessions"].select(KEYS["state"]),
            "transition": links.filter(links["structurally_eligible"]).select(KEYS["transition"])}


def strata(locked, partition="train"):
    result = {}
    for package in ("p1", "p2"):
        keys = sorted((key for key, item in locked.accounts.items()
                       if item.source_package == package and locked.rows[key]["split"] == partition),
                      key=lambda key: (locked.accounts[key].file_size, key))
        for band in range(5):
            for key in keys[band * len(keys) // 5:(band + 1) * len(keys) // 5]:
                result[key] = (package, band)
    return result


def _timed(call, telemetry, name):
    wall, cpu = monotonic(), process_time()
    result = call()
    telemetry[name] = {"wall_seconds": monotonic() - wall, "cpu_seconds": process_time() - cpu}
    return result


class AccountEvidence:
    """Reuse authenticated account-local work across the nested Training scopes."""

    def __init__(self, root, scope, locked, identity, plan, *, freeze_sha256=None):
        self.scope, self.locked = scope, locked
        self.plan_inputs = plan["account_inputs"]
        self.strata = strata(locked, scope.partition)
        self.freeze_sha256 = freeze_sha256
        self.root = restricted_directory(root / "account-evidence" / fingerprint(self.plan_inputs))
        self.allowed = frozenset(scope.accounts)
        grant = AccessGrant(scope.sha256, scope.dataset, self.allowed, scope.partition, scope.purpose,
                            frozenset({"account-evidence"}), freeze_sha256=freeze_sha256)
        self.opener = RawOpener(scope, grant, locked, identity)
        self.identity = identity
        self.validation = ValidationConfig.load(CONFIGS[0])
        self.eda = EDAConfig.load(CONFIGS[1])
        self.behavioral = BehavioralConfig.load(CONFIGS[2])
        self.fx = FixedFXSnapshot.load(FX_PATH)
        if self.fx.fingerprint != scope.fx_sha256:
            raise ValueError("Population scope requires the accepted fixed FX snapshot")

    def _binding(self, key):
        if key not in self.allowed:
            raise PermissionError("Account evidence is outside the exact authorized roster")
        item = self.locked.accounts[key]
        return {"inputs": self.plan_inputs, "account": key, "source_sha256": item.source_sha256,
                "source_bytes": item.file_size, "stratum": self.strata[key], "currency": item.currency,
                "membership": self.locked.rows[key]}

    def read(self, key):
        return StageCheckpoint.open(self.root / key, self._binding(key))

    def prepare(self, key):
        return StageCheckpoint.run(self.root / key, self._binding(key), lambda path: self._produce(key, path))

    def _produce(self, key, path):
        telemetry = {}

        def prepare():
            source, item = self.opener.open(key, "account-evidence", freeze_sha256=self.freeze_sha256)
            view = prepare_history(source, item.provider_id, item.currency, self.validation, self.eda)
            prepared = prepare_common_account(view, source_package=item.source_package, namespace=self.scope.namespace,
                                              currency_status=item.currency_status, fx=self.fx, identity=self.identity,
                                              gaming_gap_minutes=self.scope.topology[2])
            prepared.tables["splits"] = [self.locked.rows[key]]
            for name, rows in prepared.tables.items():
                write_table(path / f"{name}.parquet", _make_table(name, rows))
            with (path / "event-identity.bin").open("xb") as handle:
                for event in view.events.event_id:
                    handle.write(sha256(event.encode()).digest())
            return view, item, prepared

        view, item, prepared = _timed(prepare, telemetry, "common")
        result = _timed(lambda: f012.extract_f01(view, prepared, fx=self.fx, config=self.behavioral,
                                                 gaming_gap_ns=self.scope.topology[2] * 60 * 10**9),
                        telemetry, "f01")
        for name, tables in (("F0", result.f0), ("F1-GAME", result.f1_game), ("F1", result.f1_control)):
            for table, values in tables.items():
                write_table(path / family_file(name, table), values)
        write_table(path / "destination_history.parquet", result.history)

        def cache():
            evidence = f012.extract_f2_account(view, prepared, source_sha256=item.source_sha256)
            write_table(path / "f2_runs.parquet", evidence.runs)
            write_table(path / "f2_block_diagnostics.parquet", evidence.block_diagnostics)
            return evidence

        f2 = _timed(cache, telemetry, "f2_cache")

        def tokens():
            f3.write_tokens(path / "f3_tokens.json.gz", f3.prepare_account(view, prepared.tables, self.fx))

        def emissions():
            f4.write_account(path / "f4_emissions.json.gz",
                             f4.prepare_account(view, prepared.tables, self.fx, self.strata[key]))

        _timed(tokens, telemetry, "f3_tokens")
        _timed(emissions, telemetry, "f4_emissions")
        return {"account": key, "ordered_keys": {name: fingerprint([row[PRIMARY_KEYS[name]] for row in rows])
                                                  for name, rows in prepared.tables.items()},
                "counts": {name: len(rows) for name, rows in prepared.tables.items()},
                "source_events": len(view.events), "eligible_rounds": len(view.rounds),
                "eligible_links": sum(row["structurally_eligible"] for row in prepared.tables["session_links"]),
                "financial_only_sessions": sum(row["financial_only"] for row in prepared.tables["sessions"]),
                "funding": dict(Counter(view.rounds.funding_source)), "resources": telemetry,
                "f01": result.telemetry, "f2": f2.statistics}


def _identities(path):
    with path.open("rb") as stream:
        block = stream.read(32 * ROW_GROUP_SIZE)
        while block:
            if len(block) % 32:
                raise ValueError("Invalid source event identity checkpoint")
            yield from ((block[i:i + 32],) for i in range(0, len(block), 32))
            block = stream.read(32 * ROW_GROUP_SIZE)


def verify_global_uniqueness(path, accounts):
    """Check source identities and semantic common keys using disk-bound uniqueness."""
    with sqlite3.connect(path) as index:
        index.execute("PRAGMA journal_mode = OFF")
        index.execute("PRAGMA synchronous = OFF")
        index.execute("CREATE TABLE events (identity BLOB PRIMARY KEY) WITHOUT ROWID")
        index.execute("CREATE TABLE observations (kind TEXT, id TEXT, PRIMARY KEY(kind, id)) WITHOUT ROWID")
        index.execute("BEGIN")
        try:
            for checkpoint in accounts:
                index.executemany("INSERT INTO events VALUES (?)", _identities(checkpoint.directory / "event-identity.bin"))
                for kind, key in PRIMARY_KEYS.items():
                    table = pq.read_table(checkpoint.directory / f"{kind}.parquet", columns=[key])
                    index.executemany("INSERT INTO observations VALUES (?, ?)", ((kind, value) for value in table[key].to_pylist()))
        except sqlite3.IntegrityError as exc:
            raise ValueError("Duplicate source event or research key across the approved scope") from exc
        index.commit()
        return {"source_event_ids": index.execute("SELECT count(*) FROM events").fetchone()[0],
                "common_observation_ids": index.execute("SELECT count(*) FROM observations").fetchone()[0]}


def _merge(paths, name):
    return pa.concat_tables([pq.read_table(path / name) for path in paths])


def _score_bound(path, tables, accounts, frozen_f3, frozen_f4):
    common = SimpleNamespace(tables=tables)
    for variant, frozen in frozen_f3.items():
        results = []
        for checkpoint in accounts:
            account_common = SimpleNamespace(tables=common_tables(checkpoint.directory))
            _, values, _ = f3.score(account_common, f3.read_tokens(checkpoint.directory / "f3_tokens.json.gz"), frozen)
            results.append(values)
        for name in FAMILY_TABLES:
            write_table(path / family_file(variant, name), pa.concat_tables([item[name] for item in results]))
    for variant, frozen in frozen_f4.items():
        results = []
        for checkpoint in accounts:
            account_common = SimpleNamespace(tables=common_tables(checkpoint.directory))
            _, values, _ = f4.score(account_common, f4.read_account(checkpoint.directory / "f4_emissions.json.gz"), frozen)
            results.append(values)
        for name in FAMILY_TABLES:
            write_table(path / family_file(variant, name), pa.concat_tables([item[name] for item in results]))


def common_shard(path, binding, accounts):
    def write(stage):
        sources = [item.directory for item in accounts]
        tables = {}
        for name in FIELDS:
            tables[name] = _merge(sources, f"{name}.parquet")
            write_table(stage / f"{name}.parquet", tables[name])
        ordered = tables["players"]["player_id"].to_pylist()
        expected = [item.record["evidence"]["account"] for item in accounts]
        if ordered != expected:
            raise ValueError("Common shard misaligned with declared roster")
        observations = observation_tables(tables)
        return {"accounts": ordered, "ordered_key_sha256": {name: fingerprint(table.to_pylist())
                                                             for name, table in observations.items()},
                "key_rows": {name: table.num_rows for name, table in observations.items()},
                "common_rows": {name: table.num_rows for name, table in tables.items()}}
    return StageCheckpoint.run(path, binding, write)


def numerical_shard(path, binding, common, accounts, frozen_f3, frozen_f4):
    def write(stage):
        source_paths = [item.directory for item in accounts]
        tables = common_tables(common.directory)
        telemetry = {}
        for name in F01_REPS:
            for table in FAMILY_TABLES:
                file = family_file(name, table)
                if name != "F1":
                    write_table(stage / file, _merge(source_paths, file))
        write_table(stage / "destination_history.parquet", _merge(source_paths, "destination_history.parquet"))
        runs = _merge(source_paths, "f2_runs.parquet")
        write_table(stage / "f2_runs.parquet", runs)
        write_table(stage / "f2_block_diagnostics.parquet", _merge(source_paths, "f2_block_diagnostics.parquet"))
        for variant in F2_VARIANTS:
            def derive():
                for table, values in f012.derive_f2(tables, runs, variant).items():
                    write_table(stage / family_file(variant, table), values)
            _timed(derive, telemetry, variant)
        _timed(lambda: _score_bound(stage, tables, accounts, frozen_f3, frozen_f4), telemetry, "frozen_scoring")
        return {"common_checkpoint_sha256": common.sha256, "resources": telemetry, "f2_runs": runs.num_rows}
    return StageCheckpoint.run(path, binding, write)


def make_common_binding(scope, plan, common_shards, locked):
    hashers = {name: sha256() for name in KEYS}
    observed = []
    for checkpoint in common_shards:
        observed.extend(checkpoint.record["evidence"]["accounts"])
        for name, keys in observation_tables(common_tables(checkpoint.directory)).items():
            for key in keys.to_pylist():
                hashers[name].update(bytes.fromhex(fingerprint(key)))
    if tuple(observed) != scope.accounts:
        raise ValueError("Common generation does not preserve exact flattened roster")
    return CommonBinding(scope.sha256, scope.accounts,
                         fingerprint([(key, locked.accounts[key].source_sha256) for key in scope.accounts]),
                         scope.split_sha256, tuple((item.directory.name, item.sha256) for item in common_shards),
                         tuple((name, digest.hexdigest()) for name, digest in hashers.items()),
                         fingerprint({name: str(parquet_schema(name)) for name in FIELDS}),
                         scope.topology, scope.fx_sha256, plan["account_inputs"]["code_sha256"],
                         plan["account_inputs"]["runtime_sha256"])
