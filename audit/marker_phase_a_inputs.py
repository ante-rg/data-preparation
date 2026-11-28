"""Read-only authentication of the accepted session pilot for marker analysis."""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json

import pyarrow.parquet as pq

from audit import f0_session_pilot as f0
from audit import f1_game_aware_pilot as game
from audit import f1_session_pilot as f1
from audit import f2_session_pilot as f2
from audit import f3_session_pilot as f3
from audit import f4_session_pilot as f4
from audit.game_stake_pilot import F2_DERIVATION_SHA256
from gambling_research.features import f3_session_matrices, f4_session_fit, f4_session_matrices
from gambling_research.features.f3_v2_pilot import _stability_subsets
from gambling_research.features.family_publication import read_family
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.publication import file_sha256

ROOT = f0.ROOT
BASE = f0.COMMON_ROOT
GAME_MANIFEST = "783912fb54eea10ad01b31e91772de9043fd464a8fc291a6ba532269e6bf83b8"
F4_FREEZE = "b62a3263cbf2f2d3d3e955c893c03e10f5dad976f5b37f81ed99d56e3fecec8f"
F4_PUBLICATION = "b44dfe77455d9959c698eace1d029214a58b5a30b1e8dc4469dcbcfad2efb6dd"
F3_EQUIVALENCES = {f"F3-B{number}-S": f"F3-B{number}" for number in range(1, 5)}
FAMILY_TABLES = {"state": "states", "transition": "transitions",
                 "state_coverage": "state_coverage", "transition_coverage": "transition_coverage"}


@dataclass
class Pilot:
    inputs: dict
    discovery: frozenset
    application: frozenset
    subsamples: tuple
    provenance: dict
    protected: dict


def verify_files(files):
    """Verify files and activation symlinks against their recorded starting content."""
    for path, expected in files.items():
        actual = str(path.readlink()) if path.is_symlink() else file_sha256(path)
        if actual != expected:
            raise ValueError(f"Protected research dependency changed: {path}")


def _read(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"Accepted fingerprint differs: {path}")
    return json.loads(raw)


def validate_partition(rows, roster, locked):
    observed = [row["player_id"] for row in rows]
    if observed != list(roster) or len(observed) != len(set(observed)):
        raise ValueError("Partition and accepted ordered Training roster differ")
    groups = {name: frozenset(row["player_id"] for row in rows if row["f3_partition"] == name)
              for name in ("discovery", "application")}
    if groups["discovery"] & groups["application"] or set.union(*(set(x) for x in groups.values())) != set(roster):
        raise ValueError("Invalid discovery/application membership")
    if any(locked.rows[key]["split"] != "train" for key in observed):
        raise ValueError("Marker inputs include an account outside locked Training")
    return groups


def indexed(table, key):
    frame = table.to_pandas()
    return frame.set_index(["player_id", key], verify_integrity=True) if key != "player_id" else (
        frame.set_index("player_id", verify_integrity=True))


def _as_input(family):
    result = {}
    for logical, physical in FAMILY_TABLES.items():
        table = family.tables[physical]
        result[logical] = indexed(table, table.column_names[1])
    return result | {"manifest": family.manifest, "dictionary": family.dictionary,
                     "documents": family.documents}


def authenticate():
    preserved = game.verify_preservation()
    snapshot = _read(game.MAINTENANCE / "preservation_snapshot.json", game.PRESERVED_SHA256)
    protected = {ROOT / relative: binding for relative, binding in snapshot.items()}
    _, locked, common, roster = f0._read_inputs()
    fx = FixedFXSnapshot.load(game.FX_PATH)
    if fx.fingerprint != game.FX_SHA256 or common.manifest["fx_snapshot"]["sha256"] != fx.fingerprint:
        raise ValueError("Fixed FX snapshot differs from accepted common layer")
    f3_root = BASE / "f3-session-v1"
    partition = _read(f3_root / "internal_split.json", f4.F3_SPLIT)
    if partition["training_roster_sha256"] != f0.ROSTER_SHA256:
        raise ValueError("Internal partition binds a different Training roster")
    groups = validate_partition(partition["rows"], roster, locked)
    discovery, application = groups["discovery"], groups["application"]
    if (len(discovery), len(application)) != (192, 48):
        raise ValueError("Unexpected discovery/application allocation")
    accounts = f3._accounts(locked, roster)
    assignments = f3.split_accounts(accounts)
    saved_rows = partition["rows"]
    if any((row["player_id"], row["package"], row["size_band"], row["f3_partition"])
           != (account.key, account.package, account.size_band, assignments[account.key])
           for row, account in zip(saved_rows, accounts, strict=True)):
        raise ValueError("Frozen internal partition does not reproduce from accepted Training metadata")
    subsamples = tuple(frozenset(sample) for sample in _stability_subsets(
        [account for account in accounts if account.key in discovery]))
    if len(subsamples) != 10 or len(set(subsamples)) != 10 or any(
        len(sample) != 154 or not sample <= discovery for sample in subsamples
    ):
        raise ValueError("Unexpected deterministic 80% discovery subsets")

    inputs = {"discovery": discovery}
    manifests = {}
    dictionary_hashes = {}

    def add(name, path, pin, specs=None, loaded=None, generation=None):
        family = loaded if loaded is not None else read_family(path, common, specs)
        if file_sha256(family.directory / "provenance.json") != pin or (
            generation is not None and family.directory.name != generation
        ):
            raise ValueError(f"Unexpected accepted family manifest for {name}")
        manifests[name] = pin
        dictionary_hashes[name] = family.manifest["artifacts_sha256"]["feature_dictionary.json"]
        inputs[name] = _as_input(family)
        protected[path / ".current"] = str((path / ".current").readlink())
        protected[family.directory / "provenance.json"] = pin
        protected[family.directory / "provenance.sha256"] = file_sha256(family.directory / "provenance.sha256")
        protected.update({family.directory / filename: digest
                          for filename, digest in family.manifest["artifacts_sha256"].items()})
        return family

    game_root = BASE / "f1-game-aware-v1"
    add("F0", BASE / "f0-pilot-v1-verified", f1.F0_SHA256, f0.TABLE_SPECS)
    original = add("F1", BASE / "f1-pilot-v1", game.CONTROL_SHA256, f1.TABLE_SPECS)
    candidate = add("F1-GAME", game_root, GAME_MANIFEST, game.TABLE_SPECS)
    if any(not candidate.tables[name].select(table.column_names).equals(table, check_metadata=True)
           for name, table in original.tables.items()):
        raise ValueError("Game-aware F1 changed an original predictor or coverage cell")
    del original
    history_link = candidate.documents["historical_context.json"]
    checkpoint = game_root / "checkpoint"
    history_manifest_path = checkpoint / "manifest.json"
    history_manifest = _read(history_manifest_path, history_link["checkpoint_manifest_sha256"])
    history_path = checkpoint / "historical_context.parquet"
    if (history_manifest["artifacts_sha256"][history_path.name] != history_link["historical_context_parquet_sha256"]
            or file_sha256(history_path) != history_link["historical_context_parquet_sha256"]):
        raise ValueError("Accepted destination-game history payload changed")
    protected[history_manifest_path] = history_link["checkpoint_manifest_sha256"]
    protected.update({checkpoint / name: pin for name, pin in history_manifest["artifacts_sha256"].items()})

    game_stake = BASE / "game-stake-v1"
    game_manifest = f3._verify_payloads(game_stake, game.GAME_SHA256)
    if game_manifest["input_binding"] != f2._binding(locked, common, roster):
        raise ValueError("Game-aware stake evidence belongs to another pilot")
    protected[game_stake / "provenance.json"] = game.GAME_SHA256
    protected.update({game_stake / name: pin for name, pin in game_manifest["artifacts_sha256"].items()})

    f2_root = BASE / "f2-pilot-v1"
    derivation = _read(f2_root / "derivation_statistics.json", F2_DERIVATION_SHA256)
    if set(derivation["representations"]) != {f"F2-{name}" for name in f2.VARIANTS}:
        raise ValueError("The accepted F2 derivation requires six representations")
    cache = f2.read_cache(f2_root / "cache", expected_manifest_sha256=derivation["cache_manifest_sha256"])
    f2._verify_cache_binding(cache, f2._binding(locked, common, roster))
    for name, record in derivation["representations"].items():
        add(name, f2_root / name, record["manifest_sha256"],
            loaded=f2._read_bound_variant(f2_root / name, name.removeprefix("F2-"), common, cache))
    del cache

    vocabulary_freeze = _read(f3_root / "frozen_vocabularies.json", f4.F3_FROZEN)
    comparison = _read(f3_root / "comparative_analysis.json", f4.F3_COMPARISON)
    vocabulary_hashes = {}
    f3_records = comparison["representations"]
    expected_f3 = {f"F3-{policy}{number}" for policy in "AB" for number in range(1, 5)} | F3_EQUIVALENCES.keys()
    if set(f3_records) != expected_f3 or set(vocabulary_freeze["vocabularies"]) != expected_f3:
        raise ValueError("The frozen F3 representation inventory differs")
    for name, record in f3_records.items():
        vocabulary = vocabulary_freeze["vocabularies"][name]
        family = add(name, f3_root / name, record["manifest_sha256"],
                     f3_session_matrices.table_specs(vocabulary), generation=record["generation"])
        if family.documents["vocabulary.json"] != vocabulary or (
            family.manifest["fitted_artifact_dependencies"]["internal_partition"] != f4.F3_SPLIT
        ):
            raise ValueError(f"Unexpected vocabulary or discovery partition for {name}")
        vocabulary_hashes[name] = family.manifest["artifacts_sha256"]["vocabulary.json"]
    same_payloads = {"vocabulary.json"} | {f"{name}.parquet" for name in FAMILY_TABLES.values()}
    for sensitivity, primary in F3_EQUIVALENCES.items():
        if any(inputs[sensitivity]["manifest"]["artifacts_sha256"][name]
               != inputs[primary]["manifest"]["artifacts_sha256"][name] for name in same_payloads):
            raise ValueError("An accepted F3 threshold sensitivity differs from the primary payload")

    f4_root = BASE / "f4-session-v1"
    freeze = _read(f4_root / "freeze_summary.json", F4_FREEZE)
    publication = _read(f4_root / "publication_summary.json", F4_PUBLICATION)
    expected_f4 = {"F4-A1", "F4-A2", "F4-B2"}
    if (set(publication["published"]) != expected_f4 or freeze["variants"]["F4-B1"]["status"] != "inconclusive"
            or publication["binding"]["internal_split_sha256"] != f4.F3_SPLIT
            or freeze["binding"]["internal_split_sha256"] != f4.F3_SPLIT):
        raise ValueError("Unexpected F4 frozen model inventory")
    model_hashes, transform_hashes = {}, {}
    for name, record in publication["published"].items():
        status = freeze["variants"][name]
        model_path = f4_root / status["frozen_path"]
        model = f4_session_fit.read_frozen(model_path, status["frozen_sha256"])
        family = add(name, f4_root / name, record["manifest_sha256"],
                     f4_session_matrices.table_specs(model["selected_states"]), generation=record["generation"])
        if (family.documents["frozen_models.json"] != model
                or family.documents["transformations.json"] != model["transform"]
                or family.manifest["fitted_artifact_dependencies"]["frozen_model"] != status["frozen_sha256"]):
            raise ValueError(f"Published F4 model or transform differs: {name}")
        model_hashes[name] = status["frozen_sha256"]
        transform_hashes[name] = family.manifest["artifacts_sha256"]["transformations.json"]
        protected[model_path] = status["frozen_sha256"]

    keys = {"players": "player_id", "sessions": "session_id",
            "gaming_blocks": "block_id", "session_links": "transition_id"}
    shared = {name: indexed(common.tables[name], key) for name, key in keys.items()}
    shared["adjacent_links"] = shared["session_links"].loc[shared["session_links"]["structurally_eligible"]]
    shared["context"] = indexed(common.tables["context"], "context_id")
    players, sessions = shared["players"], shared["sessions"]
    counts = {"accounts": len(players), "source_events": int(players["source_event_count"].sum()),
              "eligible_rounds": int(sessions["eligible_round_count"].sum()), "sessions": len(sessions),
              "gaming_blocks": len(shared["gaming_blocks"]), "eligible_links": len(shared["adjacent_links"]),
              "financial_only_sessions": int(sessions["financial_only"].sum())}
    if counts != game.BASE_COUNTS or counts != history_manifest["counts"]:
        raise ValueError("Accepted Training pilot counts do not reconcile")
    history = pq.read_table(history_path).to_pandas()
    if (len(history) != history_link["rows"] or set(history["player_id"]) - set(roster)):
        raise ValueError("Historical evidence does not align to locked Training")
    inputs.update(common=shared, history=history)
    protected.update({
        game.FX_PATH: game.FX_SHA256, f3_root / "internal_split.json": f4.F3_SPLIT,
        f3_root / "frozen_vocabularies.json": f4.F3_FROZEN, f3_root / "comparative_analysis.json": f4.F3_COMPARISON,
        f4_root / "freeze_summary.json": F4_FREEZE, f4_root / "publication_summary.json": F4_PUBLICATION,
        f2_root / "derivation_statistics.json": F2_DERIVATION_SHA256,
    })
    provenance = {
        "common_manifest_sha256": f0.COMMON_SHA256, "common_generation": common.manifest["generation_id"],
        "split_sha256": f0.SPLIT_SHA256, "roster_sha256": f0.ROSTER_SHA256, "fx_sha256": fx.fingerprint,
        "partition_sha256": f4.F3_SPLIT, "population": counts,
        "discovery_accounts": len(discovery), "application_accounts": len(application),
        "subsample_accounts": [len(sample) for sample in subsamples],
        "subsample_sha256": [sha256("\n".join(sorted(sample)).encode()).hexdigest() for sample in subsamples],
        "family_manifests": manifests, "dictionary_sha256": dictionary_hashes,
        "f2_cache_sha256": derivation["cache_manifest_sha256"], "f3_freeze_sha256": f4.F3_FROZEN,
        "f3_vocabulary_sha256": vocabulary_hashes, "f3_equivalences": F3_EQUIVALENCES,
        "f4_freeze_sha256": F4_FREEZE, "f4_model_sha256": model_hashes,
        "f4_transform_sha256": transform_hashes, "f1_history_sha256": history_link["historical_context_parquet_sha256"],
        "preserved_maintenance_paths": preserved,
    }
    verify_files(protected)
    return Pilot(inputs, discovery, application, subsamples, provenance, protected)
