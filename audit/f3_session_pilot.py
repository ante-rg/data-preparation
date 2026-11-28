"""Run and publish the bounded session F3 comparison on locked Training."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
import resource
from sys import intern
from tempfile import TemporaryDirectory
from time import monotonic, process_time

import pandas as pd

from audit.common_session_pilot import EDA_PATH, FX_PATH, FX_SHA256, ROOT, VALIDATION_PATH, _load_training_view
from audit.f0_session_pilot import (
    COMMON_ROOT, COMMON_SHA256, EXPECTED_EVENTS, EXPECTED_FINANCIAL_ONLY, EXPECTED_ROUNDS,
    EXPECTED_ROWS, EXPECTED_TRANSITIONS, ROSTER_SHA256, SPLIT_SHA256, _by_account, _read_inputs,
)
from audit.f2_session_pilot import _binding, _json_bytes, _verify_references, _write_result
from audit.game_stake_pilot import F2_DERIVATION_SHA256, _verified_f2
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.f3_session_analysis import analyze_variant, overlaps, vocabulary_summary
from gambling_research.features.f3_session_matrices import build_matrices, table_specs
from gambling_research.features.f3_session_mining import discovery_accounts, score_session, split_accounts
from gambling_research.features.f3_session_tokens import SessionTokens, tokenize_account
from gambling_research.features.f3_v2_mining import Discovery, select_v2, support_floor
from gambling_research.features.f3_v2_pilot import (
    MEMORY_BYTES, WALL_SECONDS, MiningLimitError, _mine_bounded, _pattern_fields,
    _profile_sample, _redundancy, _stability, _stability_subsets,
)
from gambling_research.features.f3_v2_tokens import Token
from gambling_research.features.family_publication import publish_family, read_family
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.publication import _writer_lock, feature_bundle_directory, file_sha256


VERSION = "session-patterns-v1"
OUTPUT = COMMON_ROOT / "f3-session-v1"
CONTRACT = ROOT / "docs/f3_session_contract.md"
PROCESSED = ROOT / "data/processed"
LEGACY_PINS = {
    "f3_pilot": "3a0c491f25945d135fef6e24c8bdd3590c50556b4199016cca6a42dae69dca6d",
    "f3_v2": "8a0af970e90012ac4e312957fef5cf22e2f527a2d37053332e30965dd589e787",
    "f3_v2_profile": "c06d0a55846c9d7ac362b02f345c3eed242e088102ba05748a638b8b6995bced",
}
GAME_PIN = "6b7d0cd4333466ca45c908833332fc0b6cf68d19af7d511ee9cb085670007f26"
REVIEW_PIN = "44608a305a26a9e3a64d9d64a90150e35924b238e3f965e43c3089231c57e967"
LIMITS = {"wall_seconds": WALL_SECONDS, "peak_rss_bytes": MEMORY_BYTES}
PARTITION_SIZE = {"discovery": 192, "application": 48}
THRESHOLDS = {"primary": ("1", "0.50"), "sensitivity": ("0.20", "0.25")}
FUNDINGS = ("REAL", "BONUS", "MIXED")


@dataclass(frozen=True, slots=True)
class Account:
    key: str
    package: str
    size_band: int

    @property
    def stratum(self):
        return self.package, self.size_band


@dataclass(frozen=True, slots=True)
class Job:
    token_policy: str
    matching: str
    max_skips: int
    max_seconds: int | None
    variant_prefix: str
    first_suffix: int

    @property
    def name(self):
        return f"{self.token_policy}-{self.matching}"

    @property
    def options(self):
        return {"extended": self.token_policy != "base",
                "max_skips": self.max_skips, "max_seconds": self.max_seconds}

    @property
    def variants(self):
        suffix = "-S" if self.token_policy == "sensitivity" else ""
        return tuple((f"F3-{self.variant_prefix}{self.first_suffix + offset}{suffix}", policy)
                     for offset, policy in enumerate(("global", "category")))


JOBS = tuple(Job(policy, mode, skips, seconds, prefix, slot)
             for policy, prefix in (("base", "A"), ("primary", "B"), ("sensitivity", "B"))
             for mode, skips, seconds, slot in (("contiguous", 0, None, 1), ("bounded-gap", 2, 1800, 3)))


def _read(path):
    return json.loads(path.read_bytes())


def _verify(path, expected):
    if file_sha256(path) != expected:
        raise ValueError(f"Fingerprint differs for {path.name}")


def _verify_payloads(directory, expected):
    path = directory / "provenance.json"
    _verify(path, expected)
    manifest = _read(path)
    for name, digest in manifest["artifacts_sha256"].items():
        _verify(directory / name, digest)
    return manifest


def _verify_baseline():
    _verify_references()
    cached_binding, switches = _verified_f2()
    f2_root = COMMON_ROOT / "f2-pilot-v1"
    f2_stats = _read(f2_root / "derivation_statistics.json")
    _verify(f2_root / "analysis.json", f2_stats["analysis_sha256"])
    game_root = COMMON_ROOT / "game-stake-v1"
    game = _verify_payloads(game_root, GAME_PIN)
    if (game["fx_sha256"], game["f2_derivation_sha256"], game["input_binding"]) != (
            FX_SHA256, F2_DERIVATION_SHA256, cached_binding):
        raise ValueError("Accepted game-aware analysis refers to different inputs")
    for path, digest in game["source_fingerprints"].items():
        _verify(ROOT / path, digest)
    for directory, digest in LEGACY_PINS.items():
        manifest = _verify_payloads(PROCESSED / directory, digest)
        for path, fingerprint in manifest["source_code_sha256"].items():
            if Path(path).name in {"sequential_patterns.py", "f3_v2_tokens.py", "f3_v2_mining.py", "f3_v2_pilot.py"}:
                _verify(ROOT / "src/gambling_research" / path, fingerprint)
    _verify(PROCESSED / "f3_review/vocabulary_review.json", REVIEW_PIN)
    return cached_binding, switches, _read(game_root / "comparison.json")["fundings"]


def _sources():
    features = ROOT / "src/gambling_research/features"
    paths = [Path(__file__).resolve(), CONTRACT, EDA_PATH, FX_PATH, VALIDATION_PATH,
             ROOT / "requirements-research.txt", ROOT / "pyproject.toml",
             ROOT / "audit/common_session_pilot.py", ROOT / "audit/f0_session_pilot.py",
             ROOT / "src/gambling_research/loader.py", ROOT / "src/gambling_research/normalization.py",
             ROOT / "src/gambling_research/validation.py", ROOT / "src/gambling_research/eda/coverage.py"]
    paths.extend(features / f"{name}.py" for name in (
        "activity_topology", "common_data", "common_parquet", "common_split", "extraction",
        "fixed_fx", "sequences", "sequential_patterns", "f2_session_signals",
        "family_publication", "publication", "f3_v2_mining", "f3_v2_pilot", "f3_v2_tokens",
        "f3_session_analysis", "f3_session_matrices", "f3_session_mining", "f3_session_tokens"))
    paths.extend(ROOT / "data/raw" / package / "README.md" for package in ("p1", "p2"))
    return {str(path.relative_to(ROOT)): file_sha256(path) for path in paths}


def _checkpoint_source_digest(output, sources):
    """Authenticate a narrowly scoped continuation of checkpoints made before publication."""
    current = sha256(_json_bytes(sources)).hexdigest()
    receipt = output / "checkpoint_compatibility.json"
    if not receipt.exists():
        return current
    details = _read(receipt)
    previous_runner = output / "prepublication_runner.py"
    _verify(previous_runner, details["previous_runner_sha256"])
    original_sources = sources | {"audit/f3_session_pilot.py": details["previous_runner_sha256"]}
    previous = sha256(_json_bytes(original_sources)).hexdigest()
    if (details["reviewed_scope"] != "reference threshold Decimal decoding after vocabulary freeze"
            or previous != details["checkpoint_source_fingerprints_sha256"]
            or current != details["publication_source_fingerprints_sha256"]):
        raise ValueError("The prepublication checkpoint compatibility receipt differs")
    return previous


def _accounts(locked, roster):
    accounts = {}
    for package in ("p1", "p2"):
        members = sorted((locked.accounts[key].file_size, key) for key in roster
                         if locked.accounts[key].source_package == package)
        for band in range(5):
            for _, key in members[band * len(members) // 5:(band + 1) * len(members) // 5]:
                accounts[key] = Account(key, package, band)
    return [accounts[key] for key in roster]


def _partition(output, accounts):
    assignments = split_accounts(accounts)
    if Counter(assignments.values()) != PARTITION_SIZE:
        raise ValueError("F3 requires exactly 192 discovery and 48 application accounts")
    rows = [{"player_id": account.key, "package": account.package, "size_band": account.size_band,
             "f3_partition": assignments[account.key]} for account in accounts]
    path = output / "internal_split.json"
    fingerprint = _write_result(path, {"version": "f3-session-discovery-application-v1",
                                      "training_roster_sha256": ROSTER_SHA256, "rows": rows})
    discovery = discovery_accounts(accounts, assignments)
    return assignments, discovery, fingerprint


def _elapsed(wall, cpu):
    return {"wall_seconds": monotonic() - wall, "cpu_seconds": process_time() - cpu,
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}


def _checkpoint(directory, binding, *, generate, save, load):
    path = directory / "evidence.jsonl.gz"
    manifest_path = directory / "manifest.json"
    if manifest_path.exists():
        manifest = _read(manifest_path)
        if manifest["binding"] != binding:
            raise ValueError(f"Checkpoint binding differs for {path.name}")
        _verify(path, manifest["payload_sha256"])
        return load(path), manifest
    if directory.exists():
        raise ValueError(f"Incomplete checkpoint directory: {directory.name}")
    with TemporaryDirectory(prefix=".checkpoint-", dir=directory.parent) as temporary:
        stage = Path(temporary) / "payload"
        stage.mkdir(mode=0o700)
        staged = stage / path.name
        result, details = generate()
        save(staged, result)
        manifest = {"binding": binding, "payload_sha256": file_sha256(staged),
                    "payload_bytes": staged.stat().st_size, **details}
        _write_result(stage / manifest_path.name, manifest)
        stage.rename(directory)
    return result, manifest


def _gzip_writer(path):
    return gzip.GzipFile(filename=str(path), mode="wb", mtime=0)


def _token_wire(token):
    return token.base, token.timestamp_ns, token.source_position, token.items, token.unknown


def _save_tokens(path, sessions):
    with _gzip_writer(path) as stream:
        for key, observation in sessions.items():
            primary = [[_token_wire(token) for token in fragment] for fragment in observation.primary]
            differences = [[i, j, right.items, right.unknown]
                           for i, (left_fragment, right_fragment) in
                           enumerate(zip(observation.primary, observation.sensitivity, strict=True))
                           for j, (left, right) in enumerate(zip(left_fragment, right_fragment, strict=True))
                           if left != right]
            stream.write(_json_bytes([key, primary, differences, observation.diagnostics]))


def _load_tokens(path):
    sessions = {}
    with gzip.open(path, mode="rt", encoding="utf-8") as stream:
        for line in stream:
            key, segments, edits, diagnostics = json.loads(line)
            primary = tuple(tuple(Token(intern(base), ns, position, tuple(map(intern, items)),
                                        tuple(map(intern, unknown)))
                                  for base, ns, position, items, unknown in segment) for segment in segments)
            split_edits = defaultdict(dict)
            for i, j, items, unknown in edits:
                original = primary[i][j]
                split_edits[i][j] = Token(original.base, original.timestamp_ns, original.source_position,
                                         tuple(map(intern, items)), tuple(map(intern, unknown)))
            sensitivity = tuple(tuple(split_edits[i].get(j, token) for j, token in enumerate(segment))
                                if i in split_edits else segment for i, segment in enumerate(primary))
            sessions[key] = SessionTokens(primary, sensitivity, diagnostics)
    return sessions


def _token_checkpoint(output, scope, selected, identity, locked, common, fx, binding):
    by_account = {name: _by_account(common.tables[name]) for name in ("sessions", "gaming_blocks")}
    selected = tuple(selected)
    expected = [row["session_id"] for key in selected for row in by_account["sessions"][key]]
    player_rows = {row["player_id"]: row for row in common.tables["players"].to_pylist()}
    validation = ValidationConfig.load(VALIDATION_PATH)
    eda = EDAConfig.load(EDA_PATH)

    def generate():
        started, cpu = monotonic(), process_time()
        tokens, outside = {}, Counter()
        events = rounds = 0
        for key in selected:
            view, item, _ = _load_training_view(locked, key, identity, validation, eda)
            player = player_rows[key]
            if (len(view.events), len(view.rounds)) != (player["source_event_count"], player["eligible_round_count"]):
                raise ValueError("Training source totals differ from the accepted common data")
            events += len(view.events)
            rounds += len(view.rounds)
            tokens.update(tokenize_account(view, by_account["sessions"][key], by_account["gaming_blocks"][key],
                                           fx.rates.get(item.currency), outside_diagnostics=outside))
        return tokens, {"accounts": len(selected), "sessions": len(tokens), "source_events": events,
                        "eligible_rounds": rounds, "outside_envelope_finance": dict(outside),
                        "preparation_resources": _elapsed(started, cpu)}

    data, manifest = _checkpoint(
        output / f"tokens-{scope}",
        binding | {"scope": scope, "selection_sha256": sha256(_json_bytes(selected)).hexdigest()},
        generate=generate, save=_save_tokens, load=_load_tokens)
    if list(data) != expected:
        raise ValueError("Token checkpoint does not preserve the selected common session order")
    return data, manifest


def _save_discovery(path, discovery):
    with _gzip_writer(path) as stream:
        stream.write(_json_bytes({"account_keys": discovery.account_keys, "eligible_mask": hex(discovery.eligible_mask),
                                 "diagnostics": discovery.diagnostics}))
        for pattern, mask in sorted(discovery.masks.items()):
            stream.write(_json_bytes([*pattern, hex(mask)]))


def _load_discovery(path):
    with gzip.open(path, mode="rt", encoding="utf-8") as stream:
        header = json.loads(next(stream))
        masks = {(tuple(bases), offset, modifier): int(mask, 16)
                 for bases, offset, modifier, mask in map(json.loads, stream)}
    return Discovery(tuple(header["account_keys"]), int(header["eligible_mask"], 16), masks, header["diagnostics"])


def _segments(tokens, policy):
    return tokens.sensitivity if policy == "sensitivity" else tokens.primary


def _mining_checkpoint(output, scope, job, token_data, by_account, accounts, binding, token_manifest):
    histories = {account.key: tuple(segment for row in by_account[account.key]
                                    for segment in _segments(token_data[row["session_id"]], job.token_policy))
                 for account in accounts}

    def generate():
        with TemporaryDirectory(prefix=".mining-", dir=output) as scratch:
            evidence, resources = _mine_bounded(Path(scratch), job.name, histories, job.options)
        return evidence, {"resources": resources, "observed_candidates": len(evidence.masks),
                          "eligible_discovery_accounts": evidence.eligible_mask.bit_count(),
                          "matching_diagnostics": evidence.diagnostics}

    result, manifest = _checkpoint(
        output / f"candidates-{scope}-{job.name}",
        binding | {"scope": scope, "token_checkpoint_sha256": token_manifest["payload_sha256"],
                   "job": job.name, "matching": job.options, "limits": LIMITS},
        generate=generate, save=_save_discovery, load=_load_discovery)
    if result.account_keys != tuple(sorted(histories)):
        raise ValueError("Mining checkpoint account set differs from the discovery partition")
    return result, manifest


def _frozen_vocabulary(evidence, selected):
    denominator = evidence.eligible_mask.bit_count()
    return [{
        **_pattern_fields(pattern), "id": f"p{ordinal:03d}",
        "support_accounts": evidence.masks[pattern].bit_count(), "eligible_discovery_accounts": denominator,
        "support_fraction": evidence.masks[pattern].bit_count() / denominator,
    } for ordinal, pattern in enumerate(selected, 1)]


def _qualification(evidence):
    floor = support_floor(evidence.eligible_mask.bit_count())
    qualified = Counter(_pattern_fields(pattern)["category"] for pattern, mask in evidence.masks.items()
                        if mask.bit_count() >= floor)
    return {"observed_candidates": len(evidence.masks), "qualified_candidates": sum(qualified.values()),
            "qualified_categories": dict(qualified), "support_floor_accounts": floor,
            "eligible_discovery_accounts": evidence.eligible_mask.bit_count()}


def _patterns(vocabulary):
    return tuple((tuple(row["tokens"]), -1 if row["modifier_position"] is None else row["modifier_position"],
                  row["modifier"] or "") for row in vocabulary)


def _fit(output, by_account, accounts, token_data, token_manifest, binding):
    vocabularies, candidate_pins, vocabulary_analyses = {}, {}, {}
    subsets = _stability_subsets(accounts)
    for job in JOBS:
        evidence, manifest = _mining_checkpoint(
            output, "discovery", job, token_data, by_account, accounts, binding, token_manifest)
        candidate_pins[job.name] = manifest["payload_sha256"]
        qualification = _qualification(evidence)
        for variant, policy in job.variants:
            portfolio = policy == "category"
            selected = select_v2(evidence, portfolio=portfolio)
            vocabularies[variant] = _frozen_vocabulary(evidence, selected)
            vocabulary_analyses[variant] = {
                **qualification, "vocabulary": vocabulary_summary(vocabularies[variant]),
                "stability": _stability(evidence, selected, subsets, portfolio),
                "discovery_support_redundancy": _redundancy(evidence, selected, accounts),
            }
        print(f"Discovery {job.name}: {qualification['qualified_candidates']} qualified", flush=True)
    freeze = {"binding": binding, "candidate_sha256": candidate_pins, "vocabularies": vocabularies,
              "discovery_analyses": vocabulary_analyses}
    frozen_path = output / "frozen_vocabularies.json"
    frozen_pin = _write_result(frozen_path, freeze)
    return _read(frozen_path), frozen_pin


def _reconcile(tokens, common, switches, game):
    owners = dict(zip(common.tables["sessions"]["session_id"].to_pylist(),
                      common.tables["sessions"]["player_id"].to_pylist(), strict=True))
    reconciliation = {}
    for funding in (None, *FUNDINGS):
        suffix = f"/{funding}" if funding else ""
        switched = [key for key, session in tokens.items()
                    if session.diagnostics.get(f"game_changes{suffix}", 0)]
        counts = {
            "game_changes": sum(session.diagnostics.get(f"game_changes{suffix}", 0) for session in tokens.values()),
            "adjacent_pairs": sum(session.diagnostics.get(f"adjacent_pairs{suffix}", 0)
                                  for session in tokens.values()),
            "affected_sessions": len(switched), "affected_accounts": len({owners[key] for key in switched}),
        }
        reference = switches["funding"][funding] if funding else switches["overall_counts"]
        if any(reference[key] != value for key, value in counts.items()):
            raise ValueError("F3 game comparisons differ from the verified reference")
        if funding:
            for group in ("same_game", "game_change"):
                expected = reference["adjacent_pair_groups"][group]
                for observed_key, expected_key in (("stake_changes", "stake_changes"),
                                                    ("zero_preceding_stake", "zero_denominator_exclusions")):
                    observed = sum(session.diagnostics.get(f"{group}_{observed_key}{suffix}", 0)
                                   for session in tokens.values())
                    if observed != expected[expected_key]:
                        raise ValueError("F3 native game/stake pair counts differ from the verified reference")
            counts["qualifying"] = _reconcile_thresholds(tokens, game[funding]["cross_game"]["threshold_grid"], suffix)
        reconciliation[funding or "overall"] = counts
    return reconciliation


def _reconcile_thresholds(tokens, grid, suffix):
    qualification = {}
    for policy, (absolute, relative) in THRESHOLDS.items():
        record = next(row for row in grid["cells"] if Decimal(row["absolute_eur"]) == Decimal(absolute)
                      and Decimal(row["relative_fraction"]) == Decimal(relative))
        directions = {}
        for direction in ("increase", "decrease"):
            key = f"cross_game/{policy}/qualifying_{direction}{suffix}"
            observed = sum(session.diagnostics.get(key, 0) for session in tokens.values())
            if observed != record["both"][direction]["pairs"]:
                raise ValueError("F3 combined stake threshold differs from the verified reference")
            directions[direction] = observed
        qualification[policy] = directions
    return qualification


def _read_published(directory, common, vocabulary, metadata, documents):
    result = read_family(directory, common, table_specs(vocabulary))
    if result.documents != documents or any(result.manifest[key] != value for key, value in metadata.items()):
        raise ValueError("Existing F3 family differs from the frozen experiment")
    return result


def _score_job(job, token_data, vocabulary):
    union = tuple(dict.fromkeys(pattern for variant, _ in job.variants for pattern in _patterns(vocabulary[variant])))
    indices = {pattern: offset for offset, pattern in enumerate(union)}
    selection = {variant: tuple(indices[pattern] for pattern in _patterns(vocabulary[variant]))
                 for variant, _ in job.variants}
    scores, diagnostics = {}, {}
    for key, tokens in token_data.items():
        scores[key], diagnostics[key] = score_session(_segments(tokens, job.token_policy), union, **job.options)
    return scores, diagnostics, selection


def _configuration(job, policy):
    absolute, relative = THRESHOLDS.get(job.token_policy, (None, None))
    return {"token_policy": job.token_policy, "matching": job.matching, "matching_options": job.options,
            "vocabulary_selection": policy, "cross_game_absolute_eur": absolute,
            "cross_game_relative": relative, "min_pattern_length": 2, "max_pattern_length": 4,
            "max_optional_modifiers": 1, "minimum_support_fraction": .05, "minimum_support_accounts": 10}


def _publish(output, common, assignments, token_data, token_manifests, freeze, frozen_pin, binding, sources):
    vocabulary = freeze["vocabularies"]
    token_diags = {key: value.diagnostics for key, value in token_data.items()}
    results = {}
    for job in JOBS:
        job_scores, diagnostics, selection = _score_job(job, token_data, vocabulary)
        for variant, policy in job.variants:
            started, cpu = monotonic(), process_time()
            ordered = vocabulary[variant]
            indices = selection[variant]
            scores = {key: tuple(values[index] for index in indices) for key, values in job_scores.items()}
            specs, tables = build_matrices(common, ordered, scores, token_diags)
            analytics = analyze_variant(tables, ordered, assignments, token_diags, diagnostics, job.token_policy)
            analytics["outside_envelope_finance"] = {
                phase: manifest["outside_envelope_finance"] for phase, manifest in token_manifests.items()
            }
            evidence = {**freeze["discovery_analyses"][variant], **analytics}
            metadata = {
                "family": variant, "family_version": VERSION, "configuration": _configuration(job, policy),
                "source_fingerprints": sources,
                "fitted_artifact_dependencies": {
                    "frozen_vocabularies": frozen_pin,
                    "discovery_candidate_support": freeze["candidate_sha256"][job.name],
                    "internal_partition": binding["internal_split_sha256"],
                    **{f"{phase}_token_checkpoint": manifest["payload_sha256"]
                       for phase, manifest in token_manifests.items()},
                },
                "training_roster_sha256": ROSTER_SHA256, "fx_snapshot_sha256": FX_SHA256,
                "preserved_reference_sha256": binding["preserved_reference_sha256"],
            }
            documents = {"vocabulary.json": ordered, "analysis.json": evidence}
            # Family JSON normalizes tuple-valued token lists to arrays.
            documents = json.loads(_json_bytes(documents))
            directory = output / variant
            if not (directory / ".current").exists():
                publish_family(directory, common, specs, tables, metadata=metadata, documents=documents)
            publication = _read_published(directory, common, ordered, metadata, documents)
            if (tables["states"].num_rows, tables["transitions"].num_rows) != (
                    EXPECTED_ROWS["sessions"], EXPECTED_TRANSITIONS):
                raise ValueError("Published F3 observation counts differ from the accepted common keys")
            results[variant] = {
                "configuration": metadata["configuration"], "vocabulary": evidence["vocabulary"],
                "qualified_candidates": evidence["qualified_candidates"],
                "stability": evidence["stability"]["jaccard"],
                "distinct_discovery_support_vectors": evidence["discovery_support_redundancy"][
                    "distinct_positive_support_vectors"],
                "partitions": evidence["partitions"],
                "generation": publication.directory.name,
                "manifest_sha256": file_sha256(publication.directory / "provenance.json"),
                "artifact_bytes": {path.name: path.stat().st_size for path in sorted(publication.directory.iterdir())},
            }
            _write_result(output / f"publication-{variant}.json", results[variant])
            resource_path = output / f"resources-{variant}.json"
            if not resource_path.exists():
                _write_result(resource_path, _elapsed(started, cpu))
            print(f"Published {variant}: {len(ordered)} patterns", flush=True)
    return results


def run(output, *, partition_only=False, profile_only=False):
    output = Path(output).resolve()
    if not output.is_relative_to(COMMON_ROOT) or output == COMMON_ROOT:
        raise ValueError("Keep F3 checkpoints in a dedicated restricted processed-data directory")
    if output.name != OUTPUT.name and not output.name.startswith("f3-session-"):
        raise ValueError("F3 output requires a dedicated F3 session directory")
    if pd.options.mode.string_storage != "python":
        raise ValueError("Use the verified Python pandas string backend")
    output.mkdir(mode=0o700, parents=False, exist_ok=True)
    if output.stat().st_mode & 0o077:
        raise ValueError("F3 checkpoint directory must be owner-only")
    started, cpu = monotonic(), process_time()
    with _writer_lock(output):
        return _run_locked(output, started, cpu, partition_only=partition_only, profile_only=profile_only)


def _run_locked(output, started, cpu, *, partition_only, profile_only):
    cached_binding, switches, game = _verify_baseline()
    identity, locked, common, roster = _read_inputs()
    if cached_binding != _binding(locked, common, roster):
        raise ValueError("The live Training generation differs from the preserved F2 checkpoint")
    fx = FixedFXSnapshot.load(FX_PATH)
    if fx.fingerprint != FX_SHA256:
        raise ValueError("Frozen FX snapshot differs")
    accounts = _accounts(locked, roster)
    assignments, discovery_keys, split_pin = _partition(output, accounts)
    train = [account for account in accounts if account.key in discovery_keys]
    application = [account for account in accounts if assignments[account.key] == "application"]
    split_summary = {"sha256": split_pin, "account_counts": PARTITION_SIZE,
                     "strata": [{"package": package, "size_band": band, "counts": dict(group)}
                                for (package, band), group in _stratum_counts(accounts, assignments).items()]}
    if partition_only:
        return split_summary
    sources = _sources()
    binding = {"version": VERSION, "common_generation": {"id": common.manifest["generation_id"], "sha256": COMMON_SHA256},
               "locked_split_sha256": SPLIT_SHA256, "training_roster_sha256": ROSTER_SHA256,
               "internal_split_sha256": split_pin, "fx_snapshot_sha256": FX_SHA256,
               "ordered_training_source_sha256": cached_binding["ordered_training_source_sha256"],
               "source_fingerprints_sha256": _checkpoint_source_digest(output, sources),
               "preserved_reference_sha256": cached_binding["accepted_family_sha256"] | {
                   "F2_derivation": F2_DERIVATION_SHA256, "F2_cache": _read(
                       COMMON_ROOT / "f2-pilot-v1/derivation_statistics.json")["cache_manifest_sha256"],
                   "game_stake": GAME_PIN, "F3_v1_review": REVIEW_PIN, **LEGACY_PINS},
               "cross_game_thresholds": {key: list(values) for key, values in THRESHOLDS.items()}}
    by_account = _by_account(common.tables["sessions"])
    profile_keys = _profile_sample(train)
    profile = [account for account in train if account.key in profile_keys]

    def tokenize(scope, subset):
        return _token_checkpoint(output, scope, [account.key for account in subset], identity, locked, common, fx, binding)

    profile_data, profile_tokens = tokenize("profile", profile)
    profile_stats = {}
    for job in JOBS:
        _, manifest = _mining_checkpoint(output, "profile", job, profile_data, by_account, profile, binding, profile_tokens)
        profile_stats[job.name] = manifest
    _write_result(output / "resource_profile.json", {"limits": LIMITS, "tokens": profile_tokens, "jobs": profile_stats})
    print(f"Profile complete: {len(profile)} discovery accounts, {len(JOBS)} mining jobs", flush=True)
    if profile_only:
        return {"profile_accounts": len(profile), "jobs": len(profile_stats), "internal_split": split_summary}
    del profile_data

    discovery, discovery_tokens = tokenize("discovery", train)
    freeze, frozen_pin = _fit(output, by_account, train, discovery, discovery_tokens, binding)
    _verify(output / "frozen_vocabularies.json", frozen_pin)
    app, app_tokens = tokenize("application", application)
    token_manifests = {"discovery": discovery_tokens, "application": app_tokens}
    token_data = discovery | app
    totals = (
        sum(info["source_events"] for info in token_manifests.values()),
        sum(info["eligible_rounds"] for info in token_manifests.values()), len(token_data),
        common.tables["gaming_blocks"].num_rows,
        sum(common.tables["session_links"]["structurally_eligible"].to_pylist()),
        sum(common.tables["sessions"]["financial_only"].to_pylist()),
    )
    if totals != (EXPECTED_EVENTS, EXPECTED_ROUNDS, EXPECTED_ROWS["sessions"], EXPECTED_ROWS["gaming_blocks"],
                  EXPECTED_TRANSITIONS, EXPECTED_FINANCIAL_ONLY):
        raise ValueError("F3 tokenized observations differ from the accepted common pilot")
    reconciliation = _reconcile(token_data, common, switches, game)
    results = _publish(output, common, assignments, token_data, token_manifests, freeze, frozen_pin, binding, sources)
    if _sources() != sources:
        raise ValueError("A bound source file changed during the F3 experiment")
    _verify(output / "frozen_vocabularies.json", frozen_pin)
    _verify_baseline()
    statistics = {
        "binding": binding, "publication_source_fingerprints_sha256": sha256(_json_bytes(sources)).hexdigest(),
        "internal_split": split_summary, "frozen_vocabularies_sha256": frozen_pin,
        "common_observations": dict(zip(("source_events", "eligible_rounds", "activity_sessions", "gaming_blocks",
                                        "eligible_links", "financial_only_sessions"), totals, strict=True)),
        "game_stake_reconciliation": reconciliation, "representations": results,
        "all_pairwise_vocabulary_overlaps": overlaps(freeze["vocabularies"]),
        "candidate_sha256": freeze["candidate_sha256"],
    }
    _write_result(output / "comparative_analysis.json", statistics)
    if not (output / "run_resources.json").exists():
        _write_result(output / "run_resources.json", _elapsed(started, cpu))
    return {**statistics["common_observations"], "variants": list(results),
            "comparative_analysis_sha256": file_sha256(output / "comparative_analysis.json")}


def _stratum_counts(accounts, assignments):
    counts = defaultdict(Counter)
    for account in accounts:
        counts[account.stratum][assignments[account.key]] += 1
    return dict(sorted(counts.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--partition-only", action="store_true")
    modes.add_argument("--profile-only", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args.out, partition_only=args.partition_only, profile_only=args.profile_only)
    except MiningLimitError as error:
        print(f"Mining stopped. Completed checkpoint files remain at {args.out}. {error}", flush=True)
        raise SystemExit(1) from error
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
