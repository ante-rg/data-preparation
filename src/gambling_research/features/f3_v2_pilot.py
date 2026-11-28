"""Run the approved descriptive F3 v2 comparison on the frozen v1 panel."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from hashlib import sha256
from itertools import combinations
import json
from multiprocessing import get_context
from pathlib import Path
import pickle
import platform
import resource
from statistics import median
from tempfile import TemporaryDirectory
from time import monotonic

import numpy as np
import pandas as pd

from ..config import ValidationConfig
from ..eda.config import EDAConfig
from ..eda.report import safe_target, serialize
from ..identity import EventIdentityRegistry
from ..loader import load_file
from .export import INDEX_FIELDS, package_catalog
from .extraction import full_history_observation_id, prepare_history
from .f3_v2_mining import CATEGORY_LIMITS, Score, discover_v2, pattern_category, score_v2, select_v2, support_floor
from .f3_v2_tokens import tokenize_v2
from .publication import file_sha256


GAP = 30
WALL_SECONDS = 600
MEMORY_BYTES = 2 * 1024**3
DISCOVERY = "discovery"
APPLICATION = "application"
EXPECTED_SPLIT_COUNTS = {DISCOVERY: 192, APPLICATION: 48}
STABILITY_REPLICATES = 10
INDEX_COLUMNS = tuple(name for name in INDEX_FIELDS if name != "player_id")
METRICS = {
    "presence": ("binary_presence", "One when a match is observed. Zero requires structural opportunity and resolved absence."),
    "count": ("matching_starts", "Count of distinct observed starts, a lower bound if any start is unresolved."),
    "frequency": ("fraction", "Observed matching starts divided by evaluable starts."),
    "session_support": ("fraction", "Sessions with a confirmed match divided by sessions with a match or evaluable absence."),
}
JOBS = (
    ("original_contiguous", 0, None, False),
    ("original_bounded_gap", 2, 1800, False),
    ("extended_contiguous", 0, None, True),
    ("extended_bounded_gap", 2, 1800, True),
)


class MiningLimitError(RuntimeError):
    """A mining job failed or exceeded an approved resource limit."""


@dataclass(frozen=True)
class Account:
    index: dict[str, str]
    split: str
    band: int
    path: Path
    raw_key: str
    input_hash: str

    @property
    def key(self):
        return self.index["observation_id"]

    @property
    def stratum(self):
        return self.index["source_package"], self.band


def _read_csv(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def _write_csv(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows)


def _write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=serialize) + "\n", encoding="utf-8")


def _write_jsonl(path, values):
    with path.open("w", encoding="utf-8") as stream:
        for value in values:
            stream.write(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n")


def _stable_key(namespace, key):
    return sha256(f"{namespace}:{key}".encode("utf-8")).digest()


def _frozen_files(baseline, manifest):
    hashes = manifest["artifacts_sha256"]
    required = {
        "observation_index.csv", "split_assignments.csv", "coverage.csv",
        "vocabulary.json", "pattern_presence_30m.csv", "feature_dictionary.json",
    }
    if not required <= hashes.keys() or hashes["vocabulary.json"] != manifest["vocabulary_sha256"]:
        raise ValueError("Frozen F3 v1 manifest lacks required artifacts or vocabulary identity")
    for name, digest in hashes.items():
        if Path(name).name != name or file_sha256(baseline / name) != digest:
            raise ValueError("Frozen F3 v1 artifact hash mismatch")


def _metadata_hashes_match(raw_root, manifest):
    for name, digest in manifest["source_metadata_sha256"].items():
        path = raw_root / name
        if not path.resolve().is_relative_to(raw_root.resolve()) or file_sha256(path) != digest:
            raise ValueError("Frozen F3 v1 provider metadata changed")


def _frozen_panel(raw_root, baseline, manifest, validation, eda):
    if (json.loads(json.dumps(asdict(validation), default=serialize)) != manifest["validation_configuration"]
            or json.loads(json.dumps(eda.to_dict())) != manifest["eda_configuration"]):
        raise ValueError("Validation or EDA configuration differs from the frozen F3 v1 experiment")
    if ("selfexclusevOn" not in validation.known_event_types
            or "selfexclusevOn" in eda.additional_continuity_break_types):
        raise ValueError("F3 requires self-exclusion to remain an administrative event without a boundary")
    _metadata_hashes_match(raw_root, manifest)
    _, lookup = package_catalog(raw_root, manifest["panel"]["packages"])
    index = _read_csv(baseline / "observation_index.csv")
    splits = _read_csv(baseline / "split_assignments.csv")
    if [row["observation_id"] for row in index] != [row["observation_id"] for row in splits]:
        raise ValueError("Frozen F3 index and splits are misaligned")

    selected = []
    hashes = manifest["raw_input_sha256"]
    bands = manifest["panel"]["size_bytes_band_by_selected_input"]
    for row, split in zip(index, splits, strict=True):
        if float(row["session_gap_minutes"]) != GAP:
            continue
        package = row["source_package"]
        source = lookup[package, row["player_id"]]
        key = f"{package}/{source['file']}"
        if row["history_mode"] != "full_history" or source["currency"] != row["currency"]:
            raise ValueError("F3 v2 requires the frozen full-history observation metadata")
        selected.append(Account(row, split["split"], bands[key], source["path"], key, hashes[key]))
    if ({item.raw_key for item in selected} != set(hashes) or len(selected) != len(hashes)
            or len({item.key for item in selected}) != len(selected)
            or len({item.index["player_id"] for item in selected}) != len(selected)):
        raise ValueError("Frozen F3 panel requires one unique 30-minute observation per account")
    return selected


def _tokenize(accounts, validation, eda, identity):
    sessions, diagnostics, bridges = {}, {}, {}
    for account in accounts:
        history = load_file(account.path)
        history.relative_path = account.raw_key
        if history.sha256 != account.input_hash:
            raise ValueError("A frozen F3 source history changed")
        index = account.index
        view = prepare_history(history, index["player_id"], index["currency"], validation, eda)
        identity.add_account(index["player_id"], account.raw_key)
        identity.add_events(account.raw_key, zip(view.events.event_id, view.events["_source_record"]))
        first, last = view.events.timestamp.iloc[0], view.events.timestamp.iloc[-1]
        if (full_history_observation_id(index["source_package"], index["player_id"], first, last, GAP) != account.key
                or len(view.events) != int(index["observed_event_count"])
                or len(view.rounds) != int(index["observed_round_count"])):
            raise ValueError("F3 reconstructed observations do not match the frozen index")
        sessions[account.key], diagnostics[account.key], bridges[account.key] = tokenize_v2(view, GAP)
    return sessions, diagnostics, bridges


def _strata(accounts):
    groups = defaultdict(list)
    for account in accounts:
        groups[account.stratum].append(account.key)
    return groups


def _profile_sample(accounts):
    return {min(keys, key=lambda key: (_stable_key("f3-v2-profile-v1", key), key))
            for keys in _strata(accounts).values()}


def _stability_subsets(accounts):
    strata = _strata(accounts)
    quotas = {stratum: 4 * len(keys) // 5 for stratum, keys in strata.items()}
    target = (4 * len(accounts) + 2) // 5
    remainders = sorted(strata, key=lambda key: (-(4 * len(strata[key]) % 5), key))
    for stratum in remainders[:target - sum(quotas.values())]:
        quotas[stratum] += 1
    return [
        {key for stratum, keys in strata.items()
         for key in sorted(keys, key=lambda key: (_stable_key(f"f3-v2-stability-v1:{replicate}", key), key))[:quotas[stratum]]}
        for replicate in range(STABILITY_REPLICATES)
    ]


def _mine_worker(result_file, accounts, options):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    old_soft, hard_limit = resource.getrlimit(resource.RLIMIT_AS)
    soft_limit = min(limit for limit in (MEMORY_BYTES, old_soft, hard_limit) if limit != resource.RLIM_INFINITY)
    resource.setrlimit(resource.RLIMIT_AS, (soft_limit, hard_limit))
    start = monotonic()
    try:
        result = discover_v2(accounts, **options)
        stats = {
            "wall_seconds": monotonic() - start,
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "address_space_limit_bytes": soft_limit,
        }
        with result_file.open("wb") as stream:
            pickle.dump((result, stats), stream, protocol=pickle.HIGHEST_PROTOCOL)
    except MemoryError:
        raise SystemExit(99) from None


def _mine_bounded(scratch, name, accounts, options):
    result_file = scratch / f"{name}.worker"
    worker = get_context("fork").Process(target=_mine_worker, args=(result_file, accounts, options))
    worker.start()
    try:
        worker.join(WALL_SECONDS)
        if worker.is_alive():
            raise MiningLimitError(f"{name} exceeded its {WALL_SECONDS}-second wall limit")
        if worker.exitcode == 99:
            raise MiningLimitError(f"{name} hit its address-space guard for the 2 GiB RSS limit")
        if worker.exitcode != 0:
            raise MiningLimitError(f"{name} mining worker failed with exit code {worker.exitcode}")
        with result_file.open("rb") as stream:
            result, stats = pickle.load(stream)
        if stats["peak_rss_kib"] * 1024 > MEMORY_BYTES:
            raise MiningLimitError(f"{name} exceeded its peak RSS limit")
        return result, stats
    finally:
        if worker.is_alive():
            worker.kill()
            worker.join()
        worker.close()


def _pattern_fields(pattern):
    tokens, offset, item = pattern
    return {"tokens": tokens, "modifier_position": None if offset == -1 else offset,
            "modifier": item or None, "category": pattern_category(pattern)}


def _range(values):
    return {"min": min(values), "median": median(values), "max": max(values)} if values else None


def _stability(discovery, selected, subsets, portfolio):
    occurrences = Counter()
    similarities = []
    base = set(selected)
    for subset in subsets:
        selected_subset = set(select_v2(discovery, subset=subset, portfolio=portfolio))
        occurrences.update(selected_subset)
        union = base | selected_subset
        similarities.append(len(base & selected_subset) / len(union) if union else None)
    return {
        "replicates": [
            {"accounts": len(subset), "jaccard_to_full": similarity}
            for subset, similarity in zip(subsets, similarities, strict=True)
        ],
        "jaccard": _range([value for value in similarities if value is not None]),
        "inclusion_counts": [
            _pattern_fields(pattern) | {
                "replicates": occurrences[pattern], "inclusion_rate": occurrences[pattern] / len(subsets),
                "in_full_selection": pattern in base,
            }
            for pattern in sorted(base | occurrences.keys())
        ],
    }


def _redundancy(discovery, patterns, accounts):
    masks = [discovery.masks[pattern] for pattern in patterns]
    intersections, unions = [], []
    for left, right in combinations(masks, 2):
        intersections.append((left & right).bit_count())
        unions.append((left | right).bit_count())
    similarities = [a / b for a, b in zip(intersections, unions, strict=True) if b]
    strata = _strata(accounts)
    breadth = defaultdict(list)
    for offset, key in enumerate(discovery.account_keys):
        if discovery.eligible_mask & (1 << offset):
            breadth[key] = sum(bool(mask & (1 << offset)) for mask in masks)
    return {
        "distinct_positive_support_vectors": len(set(masks)),
        "binary_pairs": len(intersections),
        "identical_pairs": sum(a == b for a, b in zip(intersections, unions, strict=True)),
        "pairs_jaccard_at_least_0_90": sum(10 * a >= 9 * b for a, b in zip(intersections, unions, strict=True)),
        "pair_jaccard": _range(similarities),
        "account_breadth": _range(list(breadth.values())),
        "account_breadth_by_stratum": [
            {"package": package, "size_band": band, "breadth": _range([breadth[key] for key in keys if key in breadth])}
            for (package, band), keys in sorted(strata.items())
        ],
    }


def _replay_candidates(discovery, review, baseline):
    candidate_support = {
        (tuple(row["tokens"]), -1, ""): int(row["support_accounts"]) for row in review["candidates"]
    }
    observed_support = {pattern: mask.bit_count() for pattern, mask in discovery.masks.items()}
    if observed_support != candidate_support or discovery.eligible_mask.bit_count() != review["eligible_discovery_accounts"]:
        raise ValueError("F3 original-contiguous support differs from the independently verified v1 reference")
    expected = json.loads((baseline / "vocabulary.json").read_text(encoding="utf-8"))["by_gap_minutes"][str(GAP)]
    ranked = select_v2(discovery)
    if ([(_pattern_fields(pattern)["tokens"], observed_support[pattern]) for pattern in ranked]
            != [(tuple(row["tokens"]), row["support_accounts"]) for row in expected["patterns"]]):
        raise ValueError("F3 original-contiguous vocabulary differs from the frozen v1 vocabulary")
    return tuple(row["name"] for row in expected["patterns"])


def _fit(stage, scratch, sessions, accounts, baseline, review, profile):
    vocabularies, summaries, telemetry, reference_names = {}, {}, {}, ()
    subsets = _stability_subsets(accounts)
    for name, skips, seconds, extended in JOBS:
        options = {"max_skips": skips, "max_seconds": seconds, "extended": extended}
        discovery, resources = _mine_bounded(scratch, name, sessions, options)
        telemetry[name] = resources
        count = discovery.eligible_mask.bit_count()
        floor = support_floor(count)
        summaries[name] = {
            "settings": options, "min_support_accounts": floor,
            "eligible_discovery_accounts": count, "observed_patterns": len(discovery.masks),
            "observed_by_category": dict(Counter(pattern_category(pattern) for pattern in discovery.masks)),
            "eligible_by_category": dict(Counter(pattern_category(pattern) for pattern, mask in discovery.masks.items()
                                                 if mask.bit_count() >= floor)),
            "mining_diagnostics": discovery.diagnostics,
            "portfolios": {},
        }
        if profile:
            continue
        if name == "original_contiguous":
            reference_names = _replay_candidates(discovery, review, baseline)
        _write_jsonl(stage / f"candidates_{name}.jsonl", (
            _pattern_fields(pattern) | {"support_accounts": discovery.masks[pattern].bit_count()}
            for pattern in sorted(discovery.masks, key=lambda p: (-discovery.masks[p].bit_count(), p))
        ))
        for selection in ("global", "portfolio"):
            policy = f"{name}_{selection}"
            patterns = select_v2(discovery, portfolio=selection == "portfolio")
            vocabularies[policy] = {
                "job": name, "settings": options, "selection": selection,
                "patterns": [
                    _pattern_fields(pattern) | {
                        "name": f"f3v2__{policy}__{rank:03}",
                        "support_accounts": discovery.masks[pattern].bit_count(),
                    }
                    for rank, pattern in enumerate(patterns, start=1)
                ],
            }
            selected_by_category = Counter(pattern_category(pattern) for pattern in patterns)
            selection_summary = {
                "selected": len(patterns),
                "selected_by_category": dict(selected_by_category),
                "redundancy": _redundancy(discovery, patterns, accounts),
                "stability": _stability(discovery, patterns, subsets, selection == "portfolio"),
            }
            if selection == "portfolio":
                eligible_by_category = summaries[name]["eligible_by_category"]
                initial = {category: min(limit, eligible_by_category.get(category, 0))
                           for category, limit in CATEGORY_LIMITS.items()}
                selection_summary["quotas"] = CATEGORY_LIMITS
                selection_summary["quota_selection"] = initial
                selection_summary["global_refill"] = {category: selected_by_category[category] - count
                                                      for category, count in initial.items()}
            summaries[name]["portfolios"][selection] = selection_summary
    return vocabularies, summaries, telemetry, reference_names


def _decode_pattern(row):
    return (tuple(row["tokens"]), -1 if row["modifier_position"] is None else row["modifier_position"],
            row["modifier"] or "")


def _score_tallies(accounts, scores):
    totals = {}
    for split in (DISCOVERY, APPLICATION):
        selected = [values for account, values in zip(accounts, scores, strict=True) if account.split == split]
        cells = [cell for values in selected for cell in values]
        totals[split] = {
            "accounts": len(selected),
            "accounts_with_match": sum(any(cell.presence == 1 for cell in values) for values in selected),
            "present_cells": sum(cell.presence == 1 for cell in cells),
            "absent_cells": sum(cell.presence == 0 for cell in cells),
            "blank_cells": sum(cell.presence is None for cell in cells),
            "normalized_frequency_defined_cells": sum(cell.frequency is not None for cell in cells),
            "session_support_defined_cells": sum(cell.session_support is not None for cell in cells),
            "structural_starts": sum(cell.structural_starts for cell in cells),
            "evaluable_starts": sum(cell.evaluable_starts for cell in cells),
            "unresolved_starts": sum(cell.unresolved_starts for cell in cells),
        }
    return totals


def _write_scores(stage, accounts, sessions, frozen, baseline, reference_names, summaries):
    coverage_fields = tuple(field.name for field in fields(Score) if field.name not in METRICS)
    coverage_path = stage / "score_coverage.csv"
    feature_sets = {}
    all_features = {}
    reference_scores = _read_csv(baseline / "pattern_presence_30m.csv")
    reference = {row["observation_id"]: tuple(row[name] for name in reference_names) for row in reference_scores}
    if [row["observation_id"] for row in reference_scores] != [account.key for account in accounts]:
        raise ValueError("Frozen F3 v1 scores do not align with v2 observation keys")

    diagnostics = []
    with coverage_path.open("w", newline="", encoding="utf-8") as stream:
        coverage = csv.writer(stream)
        coverage.writerow(("observation_id", "policy", "pattern", *coverage_fields))
        for job, *_ in JOBS:
            policies = [policy for policy, value in frozen.items() if value["job"] == job]
            variants = [frozen[policy] for policy in policies]
            patterns = [tuple(_decode_pattern(row) for row in value["patterns"]) for value in variants]
            union = tuple(dict.fromkeys(pattern for group in patterns for pattern in group))
            positions = {pattern: idx for idx, pattern in enumerate(union)}
            results = []
            for account in accounts:
                scores, detail = score_v2(sessions[account.key], union, **variants[0]["settings"])
                results.append(scores)
                diagnostics.append({"observation_id": account.key, "job": job, **detail})
            for policy, variant, group in zip(policies, variants, patterns, strict=True):
                scores = [tuple(values[positions[pattern]] for pattern in group) for values in results]
                columns = [row["name"] for row in variant["patterns"]]
                if policy == "original_contiguous_global" and any(
                    tuple("" if cell.presence is None else str(cell.presence) for cell in values) != reference[account.key]
                    for account, values in zip(accounts, scores, strict=True)
                ):
                    raise ValueError("F3 original-contiguous presence differs from the frozen v1 scores")
                summaries[job]["portfolios"][variant["selection"]]["scores"] = _score_tallies(accounts, scores)
                for metric, (unit, definition) in METRICS.items():
                    table = f"{policy}_{metric}.csv"
                    names = [f"{column}__{metric}" for column in columns]
                    feature_sets[table] = names
                    _write_csv(stage / table, ("observation_id", *names), (
                        (account.key, *(getattr(cell, metric) for cell in values))
                        for account, values in zip(accounts, scores, strict=True)
                    ))
                    all_features.update(
                        (name, row | {"column": name, "role": "predictor", "metric": metric,
                                      "unit": unit, "definition": definition,
                                      "blank_value": "Undefined or unresolved under this metric's estimability rule."})
                        for name, row in zip(names, variant["patterns"], strict=True)
                    )
                coverage.writerows(
                    (account.key, policy, column, *(getattr(cell, field) for field in coverage_fields))
                    for account, values in zip(accounts, scores, strict=True)
                    for column, cell in zip(columns, values, strict=True)
                )
    _write_table(stage / "matching_diagnostics.csv", diagnostics)
    _write_json(stage / "feature_dictionary.json", {
        "schema_version": 1, "feature_sets": feature_sets, "features": all_features,
        "identifier": {"name": "observation_id", "role": "identifier", "use_as_predictor": False},
        "diagnostic_files": ["token_coverage.csv", "matching_diagnostics.csv", "score_coverage.csv"],
        "bridge_summary_file": "financial_bridge_summary.csv",
        "bridge_summary_role": "separate descriptive finance features and diagnostics",
        "bridge_summary_columns": {
            field: {"unit": "nanoseconds" if field.endswith("_ns") else "count"}
            for field in _bridge_columns(stage / "financial_bridge_summary.csv")
        },
    })


def _bridge_columns(path):
    with path.open(newline="", encoding="utf-8") as stream:
        _, *fields = next(csv.reader(stream))
    return fields


def _write_table(path, records):
    columns = list(records[0])
    if any(set(row) != set(columns) for row in records):
        raise ValueError(f"Inconsistent F3 diagnostic schema in {path.name}")
    _write_csv(path, columns, ([row[name] for name in columns] for row in records))


def _write_metadata(stage, accounts, diagnostics, bridges):
    _write_csv(stage / "observation_index.csv", INDEX_COLUMNS, (
        [account.index[name] for name in INDEX_COLUMNS] for account in accounts
    ))
    _write_csv(stage / "split_assignments.csv", ("observation_id", "split", "size_band"),
               ((account.key, account.split, account.band) for account in accounts))
    _write_table(stage / "token_coverage.csv", [
        {"observation_id": account.key, **diagnostics[account.key]} for account in accounts
    ])
    _write_table(stage / "financial_bridge_summary.csv", [
        {"observation_id": account.key, **{key: value for key, value in bridges[account.key].items()
                                          if key != "bridge_records"}}
        for account in accounts
    ])
    _write_jsonl(stage / "financial_bridges.jsonl", (
        {"observation_id": account.key, **record}
        for account in accounts for record in bridges[account.key]["bridge_records"]
    ))


def _check_reference_coverage(baseline, diagnostics):
    reference = {row["observation_id"]: row for row in _read_csv(baseline / "coverage.csv")
                 if row["observation_id"] in diagnostics}
    if set(reference) != set(diagnostics) or any(
        int(value) != diagnostics[key].get(name)
        for key, row in reference.items()
        for name, value in row.items()
        if name != "observation_id"
    ):
        raise ValueError("F3 v2 base-token coverage differs from the frozen v1 reference")


def _check_output(out, raw_root, baseline, review):
    safe_target(out, raw_root)
    protected = (
        baseline, review, Path("data/raw"), Path("audit"), Path("reports"),
        Path("data/processed/features"), Path("data/processed/features_catch22"),
        Path("data/processed/f3_pilot"), Path("data/processed/f3_review"),
    )
    if any(out.resolve().is_relative_to(path.resolve()) for path in protected):
        raise ValueError("F3 v2 output must be outside the frozen bundle, evidence and reference features")
    if out.exists():
        raise ValueError("Refusing to overwrite an F3 v2 output")


def run_pilot(raw_root, baseline, review_path, out, validation, eda, *, profile=False):
    """Run the frozen bounded design and atomically publish into a new directory."""
    return _run_pilot(raw_root, baseline, review_path, out, validation, eda, profile, EXPECTED_SPLIT_COUNTS)


def _run_pilot(raw_root, baseline, review_path, out, validation, eda, profile, expected_split_counts):
    _check_output(out, raw_root, baseline, review_path)
    started = monotonic()
    manifest_path = baseline / "provenance.json"
    manifest_hash, review_hash = file_sha256(manifest_path), file_sha256(review_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    _frozen_files(baseline, manifest)
    accounts = _frozen_panel(raw_root, baseline, manifest, validation, eda)
    if Counter(account.split for account in accounts) != expected_split_counts:
        raise ValueError("Frozen F3 v2 experiment requires the approved account-disjoint panel")
    review = json.loads(review_path.read_text(encoding="utf-8"))["by_gap"][str(GAP)]
    discovery_accounts = [account for account in accounts if account.split == DISCOVERY]
    if profile:
        profile_keys = _profile_sample(discovery_accounts)
        discovery_accounts = [account for account in discovery_accounts if account.key in profile_keys]

    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".f3-v2-", dir=out.parent) as tmp:
        scratch = Path(tmp)
        stage = scratch / "artifacts"
        stage.mkdir()
        with EventIdentityRegistry(scratch / "identity.sqlite3") as identity:
            sessions, diagnostics, bridges = _tokenize(discovery_accounts, validation, eda, identity)
            _check_reference_coverage(baseline, diagnostics)
            vocabularies, summaries, telemetry, reference_names = _fit(
                stage, scratch, sessions, discovery_accounts, baseline, review, profile
            )
            if not profile:
                vocabulary_path = stage / "vocabulary.json"
                _write_json(vocabulary_path, vocabularies)
                frozen_hash = file_sha256(vocabulary_path)
                frozen = json.loads(vocabulary_path.read_text(encoding="utf-8"))
                application = [account for account in accounts if account.split == APPLICATION]
                app_sessions, app_diagnostics, app_bridges = _tokenize(application, validation, eda, identity)
                sessions.update(app_sessions)
                diagnostics.update(app_diagnostics)
                bridges.update(app_bridges)
                _check_reference_coverage(baseline, app_diagnostics)
                _write_metadata(stage, accounts, diagnostics, bridges)
                _write_scores(stage, accounts, sessions, frozen, baseline, reference_names, summaries)
                if file_sha256(vocabulary_path) != frozen_hash:
                    raise ValueError("Frozen vocabulary changed during application")

        used_accounts = discovery_accounts if profile else accounts
        if any(file_sha256(account.path) != account.input_hash for account in used_accounts):
            raise ValueError("An F3 v2 source history changed during execution")
        _metadata_hashes_match(raw_root, manifest)
        _frozen_files(baseline, manifest)
        if file_sha256(manifest_path) != manifest_hash or file_sha256(review_path) != review_hash:
            raise ValueError("Frozen F3 v1 reference changed during F3 v2 execution")
        summary = {
            "profile_only": profile, "gap_minutes": GAP, "accounts": len(used_accounts),
            "accounts_by_split": dict(Counter(account.split for account in used_accounts)),
            "limits_per_mining_job": {"wall_seconds": WALL_SECONDS, "peak_rss_bytes": MEMORY_BYTES},
            "v1_control": None if profile else {"candidates": len(review["candidates"]),
                                               "vocabulary_patterns": len(reference_names),
                                               "matched_presence_cells": len(accounts) * len(reference_names)},
            "jobs": summaries,
        }
        _write_json(stage / "summary.json", summary)
        artifacts = {path.name: file_sha256(path) for path in sorted(stage.iterdir())}
        source_root = Path(__file__).parents[1]
        _write_json(stage / "provenance.json", {
            "schema_version": 1, "created_at_utc": datetime.now(timezone.utc),
            "scope": "F3 v2 bounded descriptive full-history experiment", "profile_only": profile,
            "runtime_versions": {"python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__},
            "wall_seconds": monotonic() - started,
            "parent_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "limits_per_mining_job": {"wall_seconds": WALL_SECONDS, "peak_rss_bytes": MEMORY_BYTES},
            "mining_job_performance": telemetry,
            "accepted_v1_provenance_sha256": manifest_hash, "accepted_review_sha256": review_hash,
            "accepted_v1_panel_roster_sha256": manifest["panel"]["roster_sha256"],
            "profile_sample_sha256": sha256(json.dumps(sorted(a.key for a in used_accounts)).encode()).hexdigest() if profile else None,
            "stability": {"replicates": STABILITY_REPLICATES, "fraction": 0.8,
                          "quota_method": "largest remainder by package and frozen size band",
                          "identity_rank": "f3-v2-stability-v1:<replicate> SHA-256"},
            "source_code_sha256": {
                path.relative_to(source_root).as_posix(): file_sha256(path)
                for path in sorted(source_root.rglob("*.py"))
            },
            "artifacts_sha256": artifacts, "vocabulary_sha256": artifacts.get("vocabulary.json"),
        })
        _check_output(out, raw_root, baseline, review_path)
        stage.rename(out)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--baseline", type=Path, default=Path("data/processed/f3_pilot"))
    parser.add_argument("--review", type=Path, default=Path("data/processed/f3_review/vocabulary_review.json"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--validation-config", type=Path, default=Path("config/validation_v4.toml"))
    parser.add_argument("--eda-config", type=Path, default=Path("config/eda_v4.toml"))
    parser.add_argument("--profile", action="store_true", help="Profile four discovery jobs on one account per frozen stratum")
    args = parser.parse_args()
    out = args.out or Path("data/processed/f3_v2_profile" if args.profile else "data/processed/f3_v2")
    try:
        summary = run_pilot(args.raw_root, args.baseline, args.review, out,
                            ValidationConfig.load(args.validation_config), EDAConfig.load(args.eda_config),
                            profile=args.profile)
    except (ValueError, OSError, MiningLimitError) as exc:
        parser.error(str(exc))
    print(json.dumps({key: summary[key] for key in ("profile_only", "accounts", "accounts_by_split", "v1_control")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
