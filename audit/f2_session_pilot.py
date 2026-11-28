"""Profile, cache and derive the six session F2 representations on locked Training."""

import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import resource
from tempfile import NamedTemporaryFile
from time import monotonic, process_time

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from audit.common_session_pilot import EDA_PATH, ROOT, VALIDATION_PATH, _load_training_view
from audit.f0_session_pilot import (
    COMMON_ROOT, COMMON_SHA256, EXPECTED_EVENTS, EXPECTED_FINANCIAL_ONLY, EXPECTED_ROUNDS,
    EXPECTED_ROWS, EXPECTED_TRANSITIONS, ROSTER_SHA256, SPLIT_SHA256, _by_account, _read_inputs,
)
from audit.f1_session_pilot import F0_SHA256, _verify_f0_checkpoint
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.f2_game_analysis import GameSwitchAnalysis
from gambling_research.features.f2_session_cache import (
    BACKEND_VERSION, CACHE_VERSION, LENGTH_THRESHOLDS, MINIMUM_RUN_LENGTH, RunCache, publish_cache, read_cache,
)
from gambling_research.features.f2_session_matrices import VARIANTS, build_matrices, table_specs
from gambling_research.features.f2_session_readiness import analyze_variants
from gambling_research.features.f2_session_signals import POLICIES, iter_blocks, segment_block
from gambling_research.features.family_publication import publish_family, read_family
from gambling_research.features.publication import _writer_lock, feature_bundle_directory, file_sha256

F1_SHA256 = "0de6e8ec7743be1889b5b318d5b7399b9e4dce04348fcc506fab0bf9d506efaf"
CONTRACT = ROOT / "docs/f2_session_contract.md"



def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
            ).encode("utf-8")


def _write_result(path, result):
    payload = _json_bytes(result)
    if path.exists():
        if path.read_bytes() != payload:
            raise ValueError("Existing analytical checkpoint has different contents")
    else:
        with NamedTemporaryFile(dir=path.parent, delete=False) as output:
            output.write(payload)
            temporary = Path(output.name)
        try:
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return sha256(payload).hexdigest()


def _resource(started, cpu):
    return {"seconds": monotonic() - started, "cpu_seconds": process_time() - cpu,
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}


def _verify_references():
    _verify_f0_checkpoint()
    directory = feature_bundle_directory(COMMON_ROOT / "f1-pilot-v1")
    data = (directory / "provenance.json").read_bytes()
    if sha256(data).hexdigest() != F1_SHA256:
        raise ValueError("F2 requires the accepted F1 manifest")
    for name, digest in json.loads(data)["artifacts_sha256"].items():
        if file_sha256(directory / name) != digest:
            raise ValueError("Accepted F1 payload fingerprint differs")


def _inputs():
    if version("pycatch22") != BACKEND_VERSION or pd.options.mode.string_storage != "python":
        raise ValueError("Use the isolated common environment with Python string storage and pycatch22 1.0.2")
    _verify_references()
    return _read_inputs()


def _binding(locked, common, accounts):
    histories = [[account, locked.accounts[account].source_sha256] for account in accounts]
    return {
        "common_generation": {"id": common.manifest["generation_id"], "sha256": COMMON_SHA256},
        "locked_split_sha256": SPLIT_SHA256,
        "training_roster_sha256": ROSTER_SHA256,
        "ordered_training_source_sha256": sha256(_json_bytes(histories)).hexdigest(),
        "training_account_count": len(accounts),
        "scope": "training_only_pilot" if len(accounts) == EXPECTED_ROWS["players"] else "training_profile",
        "accepted_family_sha256": {"F0": F0_SHA256, "F1": F1_SHA256},
        "segmentation_policies": POLICIES,
        "minimum_finite_run_length": MINIMUM_RUN_LENGTH,
        "backend_version": BACKEND_VERSION,
    }


def _fingerprints(stage):
    src = ROOT / "src/gambling_research"
    feature_dir = src / "features"
    paths = [Path(__file__).resolve(), CONTRACT, ROOT / "requirements-research.txt", ROOT / "pyproject.toml",
             ROOT / "config/features.toml", EDA_PATH, VALIDATION_PATH]
    if stage == "cache":
        paths += [ROOT / "audit/common_session_pilot.py", ROOT / "audit/f0_session_pilot.py",
                  ROOT / "audit/f1_session_pilot.py", ROOT / "data/raw/p1/README.md",
                  ROOT / "data/raw/p2/README.md", src / "loader.py", src / "normalization.py",
                  src / "validation.py", src / "eda/coverage.py", src / "eda/sessions.py"]
        paths += [feature_dir / f"{name}.py" for name in (
            "time_series", "common_data", "common_parquet", "common_split", "activity_topology",
            "publication", "f2_session_signals", "f2_session_cache", "f2_game_analysis")]
    else:
        paths += [feature_dir / f"{name}.py" for name in (
            "f2_session_cache", "f2_session_matrices", "f2_session_readiness",
            "family_publication", "common_parquet", "publication", "time_series")]
    return {path.relative_to(ROOT).as_posix(): file_sha256(path) for path in paths}


def _extract(identity, locked, common, accounts):
    sessions, blocks, links = (_by_account(common.tables[name])
                               for name in ("sessions", "gaming_blocks", "session_links"))
    games, cache = GameSwitchAnalysis(), RunCache()
    validation, eda = ValidationConfig.load(VALIDATION_PATH), EDAConfig.load(EDA_PATH)
    diagnostics = []
    totals = dict.fromkeys(("source_events", "eligible_rounds", "sessions", "gaming_blocks",
                            "candidate_links", "eligible_links", "financial_only_sessions"), 0)
    player_rows = {row["player_id"]: row for row in common.tables["players"].to_pylist()}
    for account in accounts:
        view, item, _ = _load_training_view(locked, account, identity, validation, eda)
        account_totals = (len(view.events), len(view.rounds))
        expected = player_rows[account]
        if account_totals != (expected["source_event_count"], expected["eligible_round_count"]):
            raise ValueError("Training source counts differ from the accepted common data")
        totals["source_events"] += account_totals[0]
        totals["eligible_rounds"] += account_totals[1]
        totals["sessions"] += len(sessions[account])
        totals["gaming_blocks"] += len(blocks[account])
        totals["candidate_links"] += len(links[account])
        totals["eligible_links"] += sum(link["structurally_eligible"] for link in links[account])
        totals["financial_only_sessions"] += sum(session["financial_only"] for session in sessions[account])
        for block, rounds in iter_blocks(view, sessions[account], blocks[account]):
            runs, block_diagnostics = segment_block(rounds)
            for run in runs:
                cache.add(block, run, source_sha256=item.source_sha256)
            grouping = {key: block[key] for key in ("player_id", "session_id", "block_id", "funding_source")}
            diagnostics.extend(grouping | row for row in block_diagnostics)
            games.observe_block(item.currency, block, rounds)
        games.finish_account(sessions[account])
    return cache, diagnostics, totals, games.report()


def _prepare_cache(directory, profile_accounts=None):
    started, cpu = monotonic(), process_time()
    identity, locked, common, roster = _inputs()
    accounts = roster
    if profile_accounts is not None:
        accounts = [roster[(2 * index + 1) * len(roster) // (2 * profile_accounts)]
                    for index in range(profile_accounts)]
    binding = _binding(locked, common, accounts)
    fingerprints = _fingerprints("cache")
    cache, diagnostics, totals, games = _extract(identity, locked, common, accounts)
    if profile_accounts is None and tuple(totals.values()) != (
        EXPECTED_EVENTS, EXPECTED_ROUNDS, EXPECTED_ROWS["sessions"], EXPECTED_ROWS["gaming_blocks"],
        EXPECTED_ROWS["session_links"], EXPECTED_TRANSITIONS, EXPECTED_FINANCIAL_ONLY,
    ):
        raise ValueError("F2 extraction differs from accepted pilot totals")
    documents = {
        "extraction.json": {"counts": totals, "cache": cache.statistics(), "resources": _resource(started, cpu)},
        "block_diagnostics.json": diagnostics,
        "game_switching.json": games,
    }
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    cache_path = directory / "cache"
    publish_cache(cache_path, cache.rows(), metadata={"input_binding": binding, "source_fingerprints": fingerprints},
                  documents=documents)
    verified = read_cache(cache_path)
    result = documents["extraction.json"] | {"resources_including_publication": _resource(started, cpu),
        "cache_manifest_sha256": verified.manifest_sha256,
        "cache_rows": verified.table.num_rows, "cache_bytes": _directory_bytes(cache_path)}
    if profile_accounts is not None:
        result |= _profile_sizes(directory, verified, common, accounts, len(roster))
        result["resources_including_publication"] = _resource(started, cpu)
    _write_result(directory / "cache_statistics.json", result)
    return result


def _directory_bytes(directory):
    return sum(path.stat().st_size for path in directory.rglob("*") if path.is_file() and not path.is_symlink())


def _profile_sizes(directory, cache, common, accounts, pilot_size):
    selector = pa.array(accounts)
    sessions = common.tables["sessions"].filter(pc.is_in(common.tables["sessions"]["player_id"],
                                                               value_set=selector))
    links = common.tables["session_links"].filter(pc.is_in(common.tables["session_links"]["player_id"],
                                                                  value_set=selector))
    rows = cache.table.to_pylist()
    # Measure actual compressed payload sizes on representative A and B matrices.
    estimated = {}
    for policy in POLICIES:
        matrices = build_matrices(sessions, links, rows, policy, "unweighted")
        compressed = 0
        for table in matrices.tables.values():
            buffer = pa.BufferOutputStream()
            pq.write_table(table, buffer, version="2.6", row_group_size=8192)
            compressed += buffer.getvalue().size
        estimated[policy] = compressed
    return {
        "profile_account_selection": "Evenly spaced midpoints in accepted ordered roster.",
        "profile_parquet_bytes_for_one_variant_by_policy": estimated,
        "estimated_full_cache_bytes": round(_directory_bytes(directory / "cache") * pilot_size / len(accounts)),
        "estimated_full_six_variant_parquet_bytes": round(3 * sum(estimated.values()) * pilot_size / len(accounts)),
        "size_estimate_method": "Linear by account count from subset; family dictionaries, manifests and reports excluded.",
    }


def _verify_cache_binding(cache, expected_binding):
    if cache.manifest.get("input_binding") != expected_binding:
        raise ValueError("F2 cache differs from the authenticated common, roster, source or configuration binding")


def _cache_dependency(cache):
    return {"format": CACHE_VERSION, "relative_path": "../cache",
            "manifest_sha256": cache.manifest_sha256, "runs_sha256": cache.manifest["artifacts_sha256"]["runs.parquet"]}


def _variant_configuration(variant):
    policy, method = VARIANTS[variant]
    return {"representation": f"F2-{variant}", "segmentation": POLICIES[policy],
            "aggregation": method, "minimum_finite_run_length": MINIMUM_RUN_LENGTH,
            "structural_length_thresholds": list(LENGTH_THRESHOLDS),
            "backend": "pycatch22", "backend_version": BACKEND_VERSION,
            "catch24": False, "mask_nans": False}


def _family_metadata(variant, cache):
    return {
        "family": "F2", "family_version": f"session-catch22-v1-{variant}",
        "configuration": _variant_configuration(variant),
        "training_cache_dependency": _cache_dependency(cache),
        "training_input_binding": cache.manifest["input_binding"],
        "source_fingerprints": _fingerprints("derive") | {
            "training_roster": ROSTER_SHA256,
            "ordered_training_histories": cache.manifest["input_binding"]["ordered_training_source_sha256"],
        },
    }


def read_f2_family(directory, variant, *, expected_cache_sha256):
    """Verify the immutable run cache and the aligned, independently published variant."""
    directory = Path(directory)
    _, locked, common, accounts = _inputs()
    cache = read_cache(directory.parent / "cache", expected_manifest_sha256=expected_cache_sha256)
    _verify_cache_binding(cache, _binding(locked, common, accounts))
    return _read_bound_variant(directory, variant, common, cache)


def _read_bound_variant(directory, variant, common, cache):
    policy, method = VARIANTS[variant]
    family = read_family(directory, common, table_specs(policy, method))
    if (family.manifest.get("family") != "F2"
            or family.manifest.get("family_version") != f"session-catch22-v1-{variant}"
            or family.manifest.get("training_cache_dependency") != _cache_dependency(cache)
            or family.manifest.get("training_input_binding") != cache.manifest["input_binding"]
            or family.manifest["configuration"] != _variant_configuration(variant)):
        raise ValueError("F2 representation differs from its verified cache dependency or experiment version")
    return family


def _derive(directory, cache_sha256):
    started, cpu = monotonic(), process_time()
    _, locked, common, accounts = _inputs()
    cache = read_cache(directory / "cache", expected_manifest_sha256=cache_sha256)
    _verify_cache_binding(cache, _binding(locked, common, accounts))
    run_rows = cache.table.to_pylist()
    diagnostics = cache.documents["block_diagnostics.json"]
    variants = {name: build_matrices(common.tables["sessions"], common.tables["session_links"], run_rows, policy, method)
                for name, (policy, method) in VARIANTS.items()}
    analysis = analyze_variants(variants, run_rows, diagnostics)
    analysis["accepted_mixed_comparison"] = {
        "F0": "F0 counts and monetary aggregates retain observed MIXED rounds when eligible and available.",
        "F1": "All 461 MIXED blocks had at most ten rounds. All 439 loss and seven win follow-ups were truncated.",
        "F2": "MIXED descriptors require at least 24 finite, nonconstant samples in one run.",
        "accepted_manifest_sha256": {"F0": F0_SHA256, "F1": F1_SHA256},
    }
    analysis["game_switching"] = cache.documents["game_switching.json"]
    report_sha256 = _write_result(directory / "analysis.json", analysis)
    manifests = {}
    for name, (policy, method) in VARIANTS.items():
        destination = directory / f"F2-{name}"
        metadata = _family_metadata(name, cache)
        report = {
            "representation": f"F2-{name}", "comparison_report_sha256": report_sha256,
            "comparison_report": "../analysis.json", "readiness": analysis["readiness"][name],
            "accepted_mixed_comparison": analysis["accepted_mixed_comparison"],
            "game_switching_counts": {key: value for key, value in analysis["game_switching"]["overall_counts"].items()
                                      if not isinstance(value, dict)},
        }
        if feature_bundle_directory(destination) == destination:
            publish_family(destination, common, table_specs(policy, method), variants[name].tables,
                           metadata=metadata, documents={"analysis.json": report})
        family = _read_bound_variant(destination, name, common, cache)
        if (any(family.manifest.get(key) != value for key, value in metadata.items())
                or _json_bytes(family.documents["analysis.json"]) != _json_bytes(report)
                or any(not table.equals(family.tables[table_name])
                       for table_name, table in variants[name].tables.items())):
            raise ValueError("Existing F2 representation differs from the derived experiment")
        manifests[f"F2-{name}"] = {"manifest_sha256": file_sha256(family.directory / "provenance.json"),
                                   "bytes": _directory_bytes(family.directory)}
    statistics = {"cache_manifest_sha256": cache_sha256, "analysis_sha256": report_sha256,
                  "representations": manifests, "resources": _resource(started, cpu)}
    statistics_path = directory / "derivation_statistics.json"
    if statistics_path.exists():
        existing = json.loads(statistics_path.read_bytes())
        if {key: value for key, value in existing.items() if key != "resources"} != {
            key: value for key, value in statistics.items() if key != "resources"
        }:
            raise ValueError("Existing F2 derivation statistics differ from the verified experiment")
    else:
        _write_result(statistics_path, statistics)
    return statistics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="stage", required=True)
    for stage in ("profile", "cache", "derive"):
        options = subparsers.add_parser(stage)
        options.add_argument("--out", type=Path, required=True)
        if stage == "profile":
            options.add_argument("--accounts", type=int, choices=range(1, 25), default=12, metavar="1–24")
        if stage == "derive":
            options.add_argument("--cache-sha256", required=True)
    args = parser.parse_args()
    directory = args.out
    if directory.is_symlink() or not directory.resolve().is_relative_to(ROOT / "data/processed"):
        parser.error("Use a restricted destination under the ignored data/processed directory")
    if args.stage != "derive" and directory.exists():
        parser.error("Choose a new F2 output directory")
    with pd.option_context("mode.string_storage", "python"):
        if args.stage == "derive":
            if not (directory / "cache").is_dir():
                parser.error("Supply a completed F2 cache in the output directory")
            with _writer_lock(directory):
                result = _derive(directory, args.cache_sha256)
        else:
            result = _prepare_cache(directory, getattr(args, "accounts", None))
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
