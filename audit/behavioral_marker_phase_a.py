"""Run the bounded descriptive marker study using only accepted Training publications."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from importlib.metadata import version
from itertools import combinations
import json
import os
from pathlib import Path
import resource
import sys
from tempfile import TemporaryDirectory
from time import monotonic, process_time

import numpy as np
import pandas as pd

from audit import marker_phase_a_stats as stats
from audit.marker_phase_a_inputs import BASE, ROOT, authenticate, verify_files
from gambling_research.features.publication import _writer_lock, file_sha256


VERSION = "behavioral-markers-phase-a-v1"
SCOPES = {"state": ("player_id", "session_id"), "transition": ("player_id", "transition_id")}
DEFINITION_FIELDS = {
    "marker_id", "concept_id", "family", "representation", "scope", "funding", "source", "formula",
    "direction", "units", "opportunity", "minimum_evidence", "positive_rule", "negative_rule",
    "null_conditions", "historical_dependency", "availability", "limitations", "disposition", "owner_decision",
}
RUNTIME_PACKAGES = ("numpy", "pandas", "pyarrow", "pycatch22", "hmmlearn", "scipy", "scikit-learn")
AUXILIARY = ("null_reasons", "support_evidence")


@dataclass
class Marker:
    definition: dict
    values: pd.Series | None
    supporting: dict


def source_pins():
    paths = [Path(__file__).resolve(), ROOT / "src/gambling_research/runtime.py"]
    paths.extend(ROOT / "audit" / name for name in (
        "marker_phase_a_stats.py", "marker_phase_a_inputs.py", "marker_candidates_f01.py",
        "marker_candidates_f234.py",
    ))
    return {str(path.relative_to(ROOT)): file_sha256(path) for path in paths}


def _exclusive_pair_identity(definition):
    concept = definition["concept_id"]
    ident = definition["marker_id"]
    if definition["direction"] in {"upper", "lower"} and any(token in concept for token in ("INCREASE", "DECREASE")):
        group = ident.replace("INCREASE", "CHANGE").replace("DECREASE", "CHANGE")
        return group, definition["direction"]
    if concept in {"MOTIF_APPEARANCE", "MOTIF_DISAPPEARANCE"}:
        return ident.replace(concept, "MOTIF_CHANGE"), concept
    if concept in {"SESSION_DURATION_INCREASE", "SESSION_DURATION_DECREASE"} and ".hybrid" in ident:
        return ident.replace(concept, "SESSION_DURATION_CHANGE"), concept
    return None, None


def definitions(pilot):
    from audit import marker_candidates_f01, marker_candidates_f234

    markers = {}
    expected = {"state": pilot.inputs["common"]["sessions"].index,
                "transition": pilot.inputs["common"]["adjacent_links"].index}
    for module in (marker_candidates_f01, marker_candidates_f234):
        for record, values in module.build(pilot.inputs):
            ident = record["marker_id"]
            if ident in markers or DEFINITION_FIELDS - record.keys() or record["scope"] not in (*SCOPES, "history"):
                raise ValueError(f"Invalid or duplicate marker definition: {ident}")
            if record["family"] not in {"F0", "F1", "F2", "F3", "F4"} or (
                record["direction"] not in {"upper", "lower", "binary"}
            ):
                raise ValueError(f"Invalid family or direction for {ident}")
            keys = tuple(record.get("key_columns") or SCOPES.get(record["scope"], ("player_id", "session_id")))
            supporting = {name: record.get(name, {}) for name in AUXILIARY}
            if values is not None:
                if (values.index.names != list(keys) or not values.index.is_unique
                        or set(values.index.get_level_values("player_id")) - (pilot.discovery | pilot.application)):
                    raise ValueError(f"Misaligned or out-of-population evidence: {ident}")
                if record["scope"] in expected and not values.index.equals(expected[record["scope"]]):
                    raise ValueError(f"Evidence differs from the ordered common keys: {ident}")
                finite = stats.Sample.from_series(values).conditioning("all").values
                if record["direction"] == "binary" and not np.isin(finite, [0, 1]).all():
                    raise ValueError(f"Invalid three-valued marker: {ident}")
                for group in supporting.values():
                    if any(not series.index.equals(values.index) for series in group.values()):
                        raise ValueError(f"Misaligned supplemental evidence: {ident}")
            clean = {name: value for name, value in record.items() if name not in AUXILIARY}
            group, polarity = _exclusive_pair_identity(clean)
            clean.update(definition_version=VERSION, approval_status="proposed", key_columns=keys,
                         exclusive_group=group, exclusive_polarity=polarity,
                         threshold_classes=sorted(
                             {rule["class"] for rule in record.get("fixed", ())}
                             | ({"population"} if record.get("calibrate") else set())
                             | ({"fixed"} if record["direction"] == "binary"
                                and values is not None and not record.get("fixed") else set())
                         ))
            markers[ident] = Marker(clean, values, supporting)
    return dict(sorted(markers.items()))


def _profile(start, cpu):
    return {
        "wall_seconds": round(monotonic() - start, 3), "cpu_seconds": round(process_time() - cpu, 3),
        "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "python": sys.version.split()[0], "packages": {package: version(package) for package in RUNTIME_PACKAGES},
    }


def _write(path, result):
    path.write_bytes(stats.json_bytes(result))


def _load(path):
    return json.loads(path.read_bytes())


def _relative_output(path):
    path = path.expanduser().resolve()
    if path.parent != BASE:
        raise ValueError("Phase A output must be within ignored session_common storage")
    return path


def _partition_marker(marker, accounts):
    series = marker.values
    if series is None:
        return None
    if accounts is None:
        return stats.Sample.from_series(series)
    return stats.Sample.from_series(series.loc[series.index.get_level_values("player_id").isin(accounts)])


def _calibration_fingerprint(sample, index, definition):
    result = sha256(stats.json_bytes(definition))
    for value, key in zip(sample.values, index, strict=True):
        index_fields = [field.item() if isinstance(field, np.generic) else field for field in key]
        result.update(json.dumps(index_fields, separators=(",", ":")).encode())
        result.update(b" ")
        result.update(float(value).hex().encode() if np.isfinite(value) else b"null")
        result.update(b"\n")
    return result.hexdigest()


def freeze(markers, pilot, sources):
    definitions = {}
    distributions = {}
    for ident, marker in markers.items():
        definition = marker.definition
        sample = _partition_marker(marker, pilot.discovery)
        if sample is None:
            definitions[ident] = {"definition_sha256": stats.digest(definition), "candidates": [],
                                  "status": "unsupported_or_deferred"}
            continue
        observed = stats.distributions(sample)
        index = marker.values.index
        discovery_keys = index[index.get_level_values("player_id").isin(pilot.discovery)]
        definitions[ident] = {
            "definition_sha256": stats.digest(definition),
            "discovery_descriptor_sha256": _calibration_fingerprint(sample, discovery_keys, definition),
            "evaluability_sha256": stats.digest({name: definition[name] for name in (
                "opportunity", "minimum_evidence", "positive_rule", "negative_rule", "null_conditions")}),
            "candidates": stats.candidate_rules(definition, observed), "status": "proposed",
        }
        distributions[ident] = observed
    frozen = {"version": VERSION, "sources_sha256": sources, "discovery_identity": pilot.provenance,
              "calibration_method": stats.ALGORITHM, "markers": definitions}
    return frozen, distributions


def _persist_frozen(output, value):
    """Publish the discovery-only freeze before opening application scoring."""
    frozen_path = output / "frozen_candidates.json"
    payload = stats.json_bytes(value)
    if frozen_path.exists():
        if frozen_path.read_bytes() != payload:
            raise ValueError("Existing freeze differs from the current discovery definitions and inputs")
    else:
        with TemporaryDirectory(dir=output) as temporary:
            staged = Path(temporary) / frozen_path.name
            staged.write_bytes(payload)
            staged.replace(frozen_path)
    return _load(frozen_path), file_sha256(frozen_path)


def _summarize_support(marker, accounts):
    selector = marker.values.index.get_level_values("player_id").isin(accounts)
    null = ~np.isfinite(marker.values.to_numpy(dtype=float, na_value=np.nan)[selector])
    checks = marker.supporting["null_reasons"]
    registered = np.zeros(len(null), dtype=bool)
    reasons = {}
    for reason, series in checks.items():
        reason_mask = series.loc[selector].fillna(False).to_numpy(dtype=bool) & null
        reasons[reason] = int(np.count_nonzero(reason_mask))
        registered |= reason_mask
    reasons["unclassified_unavailable"] = int(np.count_nonzero(null & ~registered))
    support = {}
    for label, series in marker.supporting["support_evidence"].items():
        subset = series.loc[selector]
        if pd.api.types.is_bool_dtype(subset) or not pd.api.types.is_numeric_dtype(subset):
            support[label] = {"counts": {str(category): int(count) for category, count
                                         in subset.value_counts(dropna=True).items()},
                              "null": int(subset.isna().sum())}
        else:
            support[label] = stats.distributions(stats.Sample.from_series(subset))
    return {"diagnostic_null_reasons_overlap": reasons, "support": support}


def _representative(rules):
    """Pick a fixed reporting reference or the strict equal-account P90/P10 for pair summaries."""
    fixed = [rule for rule in rules if rule["class"] != "population"]
    if fixed:
        return fixed[0]
    candidates = [rule for rule in rules if (
        rule["weighting"] == "account" and rule["percentile"] in {10, 90}
        and rule["operator"] in {">", "<"} and rule["threshold"] is not None
    )]
    return candidates[0] if candidates else None


def score(markers, pilot, frozen, distributions):
    coverage, thresholds, representatives = {}, {}, {}
    for ident, marker in markers.items():
        approved_freeze = frozen["markers"][ident]
        if approved_freeze["definition_sha256"] != stats.digest(marker.definition):
            raise ValueError(f"Frozen evaluability definition differs: {ident}")
        rules = approved_freeze["candidates"]
        if marker.values is None:
            continue
        discovery = _partition_marker(marker, pilot.discovery)
        application = _partition_marker(marker, pilot.application)
        discovery_distribution = distributions[ident]
        coverage[ident] = {
            "discovery": discovery_distribution | _summarize_support(marker, pilot.discovery),
            "application": stats.distributions(application) | _summarize_support(marker, pilot.application),
        }
        replicates = []
        if marker.definition.get("calibrate"):
            conditioning = marker.definition.get("conditioning", "all")
            for subsample in pilot.subsamples:
                subset = discovery.accounts(subsample)
                fit = subset.conditioning(conditioning)
                replicates.append((subset, {"observations": len(fit.values), "accounts": len(set(fit.players)),
                                            "quantiles": stats.quantiles(fit)}))
        reference = _representative(rules)
        if reference is not None:
            representatives[ident] = reference
        for rule in rules:
            threshold = rule["threshold"]
            identifier = rule["candidate_id"]
            thresholds[identifier] = {
                **rule, "marker_id": ident, "units": marker.definition["units"], "approval_status": "proposed",
                "discovery": stats.threshold_rates(discovery, rule),
                "application": stats.threshold_rates(application, rule),
                "exact_threshold_ties": {
                    "discovery": int(np.count_nonzero(discovery.values == threshold)),
                    "application": int(np.count_nonzero(application.values == threshold)),
                } if threshold is not None else {"discovery": None, "application": None},
                "stability": stats.stability(discovery, replicates, rule, discovery_distribution)
                if rule["class"] == "population" else None,
                "reporting_reference": rule == reference,
            }
    return coverage, thresholds, representatives


def _pair_readiness(first, second, scores_first, scores_second):
    paired = stats.pair_metrics(scores_first, scores_second)
    if paired["jointly_evaluable"] and np.array_equal(scores_first, scores_second):
        paired["same_values_and_availability_on_aligned_scope"] = True
    else:
        paired["same_values_and_availability_on_aligned_scope"] = False
    exclusive = first.get("exclusive_group") and first["exclusive_group"] == second.get("exclusive_group")
    paired["declared_mutually_exclusive"] = bool(
        exclusive and first["exclusive_polarity"] != second["exclusive_polarity"])
    paired["known_equivalent_on_pilot"] = (
        first.get("equivalent_in_pilot_to") == second["marker_id"]
        or second.get("equivalent_in_pilot_to") == first["marker_id"]
    )
    if paired["declared_mutually_exclusive"] and paired["both_positive"]:
        raise ValueError("A mutually exclusive directional pair was simultaneously positive")
    return paired


def cooccurrence(markers, representatives, pilot):
    sets = defaultdict(list)
    for ident, rule in representatives.items():
        marker = markers[ident]
        index = marker.values.index
        if len(index):
            scores = stats.evaluate(marker.values.to_numpy(dtype=float, na_value=np.nan), rule)
            scope = marker.definition["scope"]
            comparison_scope = marker.definition.get("comparison_scope", scope)
            sets[(scope, comparison_scope, tuple(index.names))].append((marker, rule, scores))
    for (scope, comparison_scope, keys), group in sorted(sets.items()):
        # Identical ordered common indices are the normal path. Historical opportunity keys may form disjoint panels.
        for (left, left_rule, left_scores), (right, right_rule, right_scores) in combinations(group, 2):
            left_index = left.values.index
            right_index = right.values.index
            if left_index.equals(right_index):
                joint_index = left_index
                left_values, right_values = left_scores, right_scores
            else:
                joint_index = left_index.intersection(right_index, sort=False)
                if not len(joint_index):
                    continue
                left_values = left_scores[left_index.get_indexer(joint_index)]
                right_values = right_scores[right_index.get_indexer(joint_index)]
            players = joint_index.get_level_values("player_id")
            report = {
                "scope": scope, "comparison_scope": comparison_scope, "key_columns": keys,
                "left": left_rule["candidate_id"], "right": right_rule["candidate_id"],
                "within_family": left.definition["family"] == right.definition["family"],
            }
            for partition, account_set in (("discovery", pilot.discovery), ("application", pilot.application)):
                selected = players.isin(account_set)
                report[partition] = _pair_readiness(left.definition, right.definition,
                                                    left_values[selected], right_values[selected])
            yield report


def write_cooccurrence(path, rows):
    notable = []
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n")
            count += 1
            discovery = row["discovery"]
            application = row["application"]
            if discovery["both_positive"] and (discovery["positive_jaccard"] or 0) >= 0.8:
                notable.append({
                    "scope": row["scope"], "left": row["left"], "right": row["right"],
                    "discovery_jaccard": discovery["positive_jaccard"],
                    "discovery_jointly_evaluable": discovery["jointly_evaluable"],
                    "discovery_both_positive": discovery["both_positive"],
                    "discovery_same_values_and_availability": discovery["same_values_and_availability_on_aligned_scope"],
                    "application_jaccard": application["positive_jaccard"],
                    "application_jointly_evaluable": application["jointly_evaluable"],
                    "application_both_positive": application["both_positive"],
                })
    return count, notable


def _decision_cards(markers, registry, coverage, overlaps):
    by_marker = defaultdict(list)
    for candidate in registry.values():
        by_marker[candidate["marker_id"]].append(candidate)
    related = defaultdict(list)
    for pair in overlaps:
        left, right = (pair[key].rsplit("/", 1)[0] for key in ("left", "right"))
        related[left].append(pair)
        related[right].append(pair)
    report = {}
    for ident, marker in markers.items():
        candidates = by_marker[ident]
        discovered = coverage.get(ident, {}).get("discovery", {}).get("structure")
        disposition = marker.definition["disposition"]
        rationale = "Definition-level review."
        if discovered and discovered["contributing_accounts"] < stats.MIN_CALIBRATION_ACCOUNTS:
            disposition = "Insufficient support" if discovered["all_null"] else "Defer pending larger Training calibration"
            rationale = ("No finite discovery descriptor." if discovered["all_null"] else
                         "Fewer than ten accounts supply a finite discovery descriptor.")
        elif discovered and marker.definition.get("calibrate") and all(
            row["stability"]["flags"] for row in candidates if row["class"] == "population"
        ):
            if not any(row["class"] != "population" for row in candidates):
                disposition = "Defer pending larger Training calibration"
            rationale = "Every discovery-calibrated option triggers at least one exploratory stability screen."
        report[ident] = {
            "definition": marker.definition, "candidate_ids": [row["candidate_id"] for row in candidates],
            "proposed_disposition": disposition, "disposition_evidence": rationale,
            "reference_candidate": next((row for row in candidates if row["reporting_reference"]), None),
            "availability_counts": {partition: observed["structure"]
                                    for partition, observed in coverage.get(ident, {}).items()},
            "high_overlap_candidate_pairs": related[ident],
        }
    return report


def _check_stage(directory, sources):
    manifest = _load(directory / "manifest.json")
    if manifest["sources_sha256"] != sources:
        raise ValueError("Completed analysis reflects different source files")
    for name, metadata in manifest["artifacts"].items():
        if file_sha256(directory / name) != metadata["sha256"]:
            raise ValueError(f"Completed aggregate artifact changed: {name}")
    return manifest


def run(path, profile_only=False):
    start, cpu = monotonic(), process_time()
    path = _relative_output(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.stat().st_mode & 0o077:
        raise ValueError("Phase A output directory must be owner-only")
    destination = path / "aggregate"
    allowed = {".publication.lock", "frozen_candidates.json", "aggregate"}
    if {entry.name for entry in path.iterdir()} - allowed:
        raise ValueError("Choose a dedicated Phase A output directory")
    with _writer_lock(path):
        if {entry.name for entry in path.iterdir()} - allowed:
            raise ValueError("Choose a dedicated Phase A output directory")
        pilot = authenticate()
        if profile_only:
            return {"version": VERSION, "population": pilot.provenance["population"],
                    "authenticated_families": len(pilot.provenance["family_manifests"]),
                    "resources": _profile(start, cpu)}
        sources = source_pins()
        if destination.exists():
            manifest = _check_stage(destination, sources)
            if (manifest["input_provenance"] != pilot.provenance
                    or file_sha256(path / "frozen_candidates.json") != manifest["frozen_candidates_sha256"]):
                raise ValueError("Completed Phase A bundle references different inputs or freeze")
            return manifest

        markers = definitions(pilot)
        frozen, distributions = freeze(markers, pilot, sources)
        frozen, freeze_sha256 = _persist_frozen(path, frozen)
        coverage, registry, representatives = score(markers, pilot, frozen, distributions)
        with TemporaryDirectory(dir=path) as temporary:
            stage = Path(temporary) / destination.name
            stage.mkdir(mode=0o700)
            _write(stage / "marker_dictionary.json", {
                "version": VERSION, "semantics": {"1": "confirmed present", "0": "evaluated absent",
                                                 "NULL": "unavailable, inapplicable or unresolved"},
                "markers": {ident: marker.definition for ident, marker in markers.items()},
            })
            _write(stage / "threshold_registry.json", {
                "version": VERSION, "input_provenance": pilot.provenance, "sources_sha256": sources,
                "frozen_candidates_sha256": freeze_sha256, "calibration_method": stats.ALGORITHM,
                "definition_calibration_sha256": {
                    ident: entry.get("discovery_descriptor_sha256") for ident, entry in frozen["markers"].items()
                },
                "candidates": registry,
            })
            _write(stage / "coverage_distributions.json", coverage)
            pair_count, overlaps = write_cooccurrence(stage / "cooccurrence.jsonl",
                                                      cooccurrence(markers, representatives, pilot))
            decisions = _decision_cards(markers, registry, coverage, overlaps)
            _write(stage / "decision_cards.json", decisions)
            _write(stage / "redundancy_screen.json", overlaps)
            verify_files(pilot.protected)
            if source_pins() != sources:
                raise ValueError("Phase A source changed during the analysis")
            manifest = {
                "version": VERSION, "input_provenance": pilot.provenance, "sources_sha256": sources,
                "frozen_candidates_sha256": freeze_sha256, "protected_paths_verified": len(pilot.protected),
                "definitions": len(markers), "executable_definitions": len(coverage),
                "candidate_rules": len(registry), "cooccurrence_pairs": pair_count, "high_overlap_pairs": len(overlaps),
                "definition_counts": dict(Counter(card["proposed_disposition"] for card in decisions.values())),
                "resources": _profile(start, cpu),
                "artifacts": {file.name: {"sha256": file_sha256(file), "bytes": file.stat().st_size}
                              for file in sorted(stage.iterdir())},
            }
            if manifest["resources"]["peak_rss_kib"] > 2 * 1024**2 or manifest["resources"]["wall_seconds"] > 600:
                raise ValueError("Phase A exceeded the exploratory resource budget")
            _write(stage / "manifest.json", manifest)
            stage.replace(destination)
            return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profile", action="store_true", help="Authenticate the accepted publications and report resources.")
    args = parser.parse_args()
    result = run(args.out, args.profile)
    print(stats.json_bytes({name: value for name, value in result.items()
                            if name not in {"input_provenance", "sources_sha256"}}).decode(), end="")


if __name__ == "__main__":
    main()
