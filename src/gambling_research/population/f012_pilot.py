"""Compatibility reads using the pinned numerical pilot, without source access."""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import resource
from time import monotonic, process_time

import pyarrow as pa
import pyarrow.compute as pc

from audit import f0_session_pilot as f0_pilot
from audit import f1_game_aware_pilot as f1_game_pilot
from audit import f2_session_pilot as f2_pilot
from audit.game_stake_pilot import F2_DERIVATION_SHA256
from audit.marker_phase_a_inputs import GAME_MANIFEST
from gambling_research.features.family_publication import read_family
from gambling_research.features.publication import file_sha256
from gambling_research.population.f012 import (
    F1_CONTROL_SPECS,
    F1_GAME_SPECS,
    F2_DIAGNOSTIC_SCHEMA,
    derive_f2,
    project_f1_control,
    representation_dictionary,
)

F2_CACHE_SHA256 = "ffc72617f9796436d46096993e99778fbd88259a797038b12e8e3a9b18608053"


def _read_pinned_json(path: Path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Accepted F2 derivation fingerprint mismatch")
    return json.loads(raw)


@dataclass(frozen=True, slots=True)
class AcceptedF2Pilot:
    common: object
    roster: tuple[str, ...]
    cache: object
    representations: dict
    _run_bounds: dict
    _diagnostics: dict

    def account_runs(self, account):
        if account not in self._run_bounds:
            raise ValueError("F2 cache account is outside the pinned Training pilot")
        start, count = self._run_bounds[account]
        return self.cache.table.slice(start, count)

    def compare_account(self, fresh):
        """Check all cache rows and block diagnostics against the same admitted history."""
        if not self.account_runs(fresh.player_id).equals(fresh.runs, check_metadata=True):
            raise ValueError("F2 run estimates or identity differ from the accepted cache")
        expected = pa.Table.from_pylist(self._diagnostics[fresh.player_id], schema=F2_DIAGNOSTIC_SCHEMA)
        if not expected.equals(fresh.block_diagnostics, check_metadata=True):
            raise ValueError("F2 block diagnostics differ from the accepted cache")

    def read_family(self, variant):
        root = f0_pilot.COMMON_ROOT / "f2-pilot-v1" / variant
        family = f2_pilot._read_bound_variant(root, variant.removeprefix("F2-"), self.common, self.cache)
        if file_sha256(family.directory / "provenance.json") != self.representations[variant]["manifest_sha256"]:
            raise ValueError("Accepted F2 representation manifest mismatch")
        return family


def open_accepted_f2_pilot():
    """Authenticate the pinned common, split, Training roster and immutable run cache."""
    _, locked, common, roster = f2_pilot._inputs()
    root = f0_pilot.COMMON_ROOT / "f2-pilot-v1"
    derivation = _read_pinned_json(root / "derivation_statistics.json", F2_DERIVATION_SHA256)
    if derivation["cache_manifest_sha256"] != F2_CACHE_SHA256 or set(derivation["representations"]) != {
        f"F2-{variant}" for variant in f2_pilot.VARIANTS
    }:
        raise ValueError("Accepted F2 derivation inventory mismatch")
    cache = f2_pilot.read_cache(root / "cache", expected_manifest_sha256=F2_CACHE_SHA256)
    f2_pilot._verify_cache_binding(cache, f2_pilot._binding(locked, common, roster))
    ordered_players = iter(cache.table["player_id"].to_pylist())
    current = next(ordered_players, None)
    offset = 0
    bounds = {}
    for player in roster:
        start = offset
        while current == player:
            offset += 1
            current = next(ordered_players, None)
        bounds[player] = (start, offset - start)
        if not all(value == locked.accounts[player].source_sha256 for value in
                   cache.table["source_sha256"].slice(start, offset - start).to_pylist()):
            raise ValueError("Accepted F2 cache history fingerprint mismatch")
    if current is not None:
        raise ValueError("Accepted F2 cache rows are outside the ordered Training pilot")
    diagnostics = defaultdict(list, {player: [] for player in roster})
    for row in cache.documents["block_diagnostics.json"]:
        if row["player_id"] not in bounds:
            raise ValueError("Accepted F2 block diagnostics are outside the Training pilot")
        diagnostics[row["player_id"]].append(row)
    return AcceptedF2Pilot(common, tuple(roster), cache, derivation["representations"], bounds, diagnostics)


def _profile(started):
    return {"wall_seconds": monotonic() - started[0], "cpu_seconds": process_time() - started[1]}


def _for_accounts(table, accounts):
    account_list = pa.array(accounts, type=pa.string())
    return table.filter(pc.is_in(table["player_id"], value_set=account_list))


def verify_accepted_f012_artifacts(*, shard_sizes=(24, 37)):
    """Verify exact F1 control projection and rederive six F2 matrices for each shard layout."""
    started = monotonic(), process_time()
    pilot = open_accepted_f2_pilot()
    derivation = _profile(started)
    start_projection = monotonic(), process_time()
    original = read_family(f0_pilot.COMMON_ROOT / "f1-pilot-v1", pilot.common, F1_CONTROL_SPECS)
    if file_sha256(original.directory / "provenance.json") != f1_game_pilot.CONTROL_SHA256:
        raise ValueError("Accepted original F1 manifest mismatch")
    game = read_family(f0_pilot.COMMON_ROOT / "f1-game-aware-v1", pilot.common, F1_GAME_SPECS)
    if file_sha256(game.directory / "provenance.json") != GAME_MANIFEST:
        raise ValueError("Accepted game-aware F1 manifest mismatch")
    projection = project_f1_control(game.tables)
    f1 = {}
    for name, table in original.tables.items():
        if not table.equals(projection[name], check_metadata=True):
            raise ValueError("Accepted F1 control projection differs")
        f1[name] = {
            "rows": table.num_rows, "payload_columns": table.num_columns - 2,
            "control_parquet_bytes": (original.directory / f"{name}.parquet").stat().st_size,
            "game_aware_parquet_bytes": (game.directory / f"{name}.parquet").stat().st_size,
        }
    if representation_dictionary("F1") != original.dictionary or representation_dictionary("F1-GAME") != game.dictionary:
        raise ValueError("Population F1 dictionary differs from the accepted pilot")
    projection_time = _profile(start_projection)
    f2 = {}
    for variant in pilot.representations:
        reading = monotonic(), process_time()
        reference = pilot.read_family(variant)
        if representation_dictionary(variant) != reference.dictionary:
            raise ValueError("Population F2 dictionary differs from the accepted pilot")
        f2[variant] = {"read_and_verify": _profile(reading), "layouts": {}}
        for size in shard_sizes:
            if type(size) is not int or size < 1:
                raise ValueError("Pilot parity requires a positive shard size")
            seconds, cpu = 0.0, 0.0
            counts = dict.fromkeys(reference.tables, 0)
            for start in range(0, len(pilot.roster), size):
                accounts = pilot.roster[start:start + size]
                common = {name: _for_accounts(pilot.common.tables[name], accounts) for name in ("sessions", "session_links")}
                runs = pa.concat_tables([pilot.account_runs(account) for account in accounts])
                one_shard = monotonic(), process_time()
                tables = derive_f2(common, runs, variant)
                elapsed = _profile(one_shard)
                seconds += elapsed["wall_seconds"]
                cpu += elapsed["cpu_seconds"]
                for name, table in tables.items():
                    if not table.equals(reference.tables[name].slice(counts[name], table.num_rows), check_metadata=True):
                        raise ValueError(f"F2 pilot exact key/schema/value mismatch for {variant}/{name}")
                    counts[name] += table.num_rows
            if counts != {name: table.num_rows for name, table in reference.tables.items()}:
                raise ValueError("Population F2 parity omitted accepted pilot rows")
            f2[variant]["layouts"][str(size)] = {"rows": counts, "derive_wall_seconds": seconds, "derive_cpu_seconds": cpu}

    return {
        "status": "exact_match",
        "scope": "accepted_training_pilot_publications",
        "raw_histories_opened": 0,
        "accounts": len(pilot.roster),
        "f1_projection": {"tables": f1, "resource": projection_time},
        "f2": {
            "cache_sha256": pilot.cache.manifest_sha256, "cache_runs": pilot.cache.table.num_rows,
            "cache_read_resource": derivation, "variants": f2, "backend_calls": 0,
        },
        "total_resource": _profile(started),
        "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = verify_accepted_f012_artifacts()
    with args.out.open("x", encoding="utf-8") as target:
        json.dump(result, target, indent=2, sort_keys=True, allow_nan=False)
        target.write("\n")


if __name__ == "__main__":
    main()
