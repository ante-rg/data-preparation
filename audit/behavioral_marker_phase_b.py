"""Select, freeze and publish a bounded Training-only behavioral marker generation."""

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, process_time

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from audit import behavioral_marker_phase_a as phase_a
from audit import marker_phase_a_stats as stats
from audit.marker_phase_a_inputs import BASE, ROOT, authenticate, verify_files
from gambling_research.features import marker_publication as publication
from gambling_research.features.publication import _writer_lock, file_sha256


VERSION = publication.VERSION
RECEIPT = ROOT / "reports/session_foundation/behavioral_marker_phase_a_independent_verification.json"
REGRESSION = ROOT / "reports/session_foundation/behavioral_marker_phase_a_regression.txt"
PHASE_A_PINS = {
    RECEIPT: "46eddd4cba86c8ad18f319cbf2c5206c50a0286d89907c2eed8a9cf74e0aff10",
    REGRESSION: "ad6d6359ed84db02573e86f179af7bf8b73930247d79977f26f3825fa268c2a6",
    BASE / "behavioral-markers-phase-a-v1/aggregate/manifest.json":
        "4845ee5ba8057cb783a22f0f3a0524746df8e038aedf5d4e14c798a48a6d2a14",
    BASE / "behavioral-markers-phase-a-reviewed-v1/aggregate/manifest.json":
        "9a6fe2a3698c98730821d2ad8d46f432713952708f9a36657e9b6c29dd3bc75b",
}
PARTITION = "ad4476dd00129c6025da9f794d23fdc63157ae62e5401f37bbc80ece862c8bec"
EXPECTED = {"definitions": 621, "executable_definitions": 606, "candidate_rules": 6056,
            "cooccurrence_pairs": 54616, "protected_paths_verified": 922}
DISPOSITIONS = {"PRIMARY_PILOT", "SENSITIVITY", "ALIAS", "DEFERRED", "UNSUPPORTED", "REDUNDANT"}
CATALOG = {"PRIMARY_PILOT", "ALIAS"}
SOURCE_FAMILIES = {
    "F0/session-aggregates-v1": "F0",
    "F1/session-behavior-v1": "F1",
    "F1/session-behavior-game-aware-v1": "F1-GAME",
}


def phase_a_evidence():
    protected = dict(PHASE_A_PINS)
    verify_files(protected)
    receipt = publication.read_json(RECEIPT)
    for path, pin in PHASE_A_PINS.items():
        if path.name != "manifest.json":
            continue
        manifest = publication.read_json(path)
        frozen = path.parents[1] / "frozen_candidates.json"
        protected[frozen] = manifest["frozen_candidates_sha256"]
        protected.update({path.parent / name: record["sha256"] for name, record in manifest["artifacts"].items()})
        if pin == receipt["verified_aggregate_manifest_sha256"]:
            reviewed, bundle, freeze = manifest, path.parent, frozen
    verify_files(protected)
    if (any(reviewed[key] != count for key, count in EXPECTED.items())
            or protected[freeze] != receipt["verified_freeze_sha256"]
            or "508 passed" not in REGRESSION.read_text()
            or receipt["review_scope"]["artifact_preservation"]["families"] != 24):
        raise ValueError("Phase A audit and aggregate inventory differ")
    return reviewed, bundle, freeze, protected


def source_pins(modules):
    sources = phase_a.source_pins()
    paths = [Path(__file__).resolve(), Path(publication.__file__).resolve(),
             *(Path(module.__file__).resolve() for module in modules)]
    return sources | {str(path.relative_to(ROOT)): file_sha256(path) for path in paths}


def _groups(pilot):
    def count(frame, accounts):
        return int(frame.index.get_level_values("player_id").isin(accounts).sum())

    common = pilot.inputs["common"]
    return {name: {"accounts": len(accounts), "sessions": count(common["sessions"], accounts),
                   "eligible_links": count(common["adjacent_links"], accounts)}
            for name, accounts in (("discovery", pilot.discovery), ("application", pilot.application))}


def _definitions(bundle, modules):
    definitions = publication.read_json(bundle / "marker_dictionary.json")["markers"]
    cards = publication.read_json(bundle / "decision_cards.json")
    rows = publication.read_json(bundle / "threshold_registry.json")["candidates"]
    rules_by_marker = defaultdict(list)
    for rule in rows.values():
        rules_by_marker[rule["marker_id"]].append(rule)
    decisions = {}
    for module in modules:
        local = module.select(definitions, cards, rules_by_marker)
        if decisions.keys() & local.keys():
            raise ValueError("Duplicate Phase B selection ownership")
        decisions.update(local)
    if (len(rows) != EXPECTED["candidate_rules"] or set(decisions) != set(definitions)
            or any(item["disposition"] not in DISPOSITIONS or not item["reason"] for item in decisions.values())):
        raise ValueError("Phase B dispositions must cover every Phase A definition")
    return definitions, rows, decisions, cards


def _scope(definition):
    if definition["scope"] == "history":
        context = definition.get("comparison_scope")
        return f"destination_history/{context}" if context else "session_history"
    return definition["scope"]


def _catalog(definitions, rows, decisions, pilot):
    records, registry, items = {}, {}, []
    source_manifests = pilot.provenance["family_manifests"]
    for phase_a_id, parent in sorted(decisions.items()):
        for part in [parent, *parent.get("additional", ())]:
            definition = definitions[phase_a_id] | part.get("definition_updates", {})
            ident = definition["marker_id"]
            source = SOURCE_FAMILIES.get(definition["representation"], definition["representation"])
            rule = part.get("rule")
            if part["disposition"] in CATALOG:
                if rule is None or rule["threshold"] is None:
                    raise ValueError(f"Primary marker has no executable frozen rule: {ident}")
                if ident in records:
                    raise ValueError(f"Duplicate Phase B catalog entry: {ident}")
                scope = _scope(definition)
                rule_id = f"{ident}/pilot-v1"
                records[ident] = definition | {
                    "definition_version": VERSION, "approval_status": "owner_authorized_pilot_policy",
                    "phase_a_marker_id": phase_a_id, "observation_scope": scope,
                    "phase_a_rule_id": rule.get("candidate_id") if rule.get("candidate_id") in rows else None,
                    "grid": publication.grid_identity(definition["representation"], scope),
                    "disposition": part["disposition"], "selection_reason": part["reason"],
                    "rule_id": rule_id, "operator": rule["operator"], "threshold": rule["threshold"],
                    "full_training_recalibration_required": rule["class"] == "population",
                }
                old_id = rule.get("candidate_id")
                reviewed = rows.get(old_id)
                if rule["class"] == "population" and (
                    not reviewed or any(reviewed.get(key) != rule.get(key)
                                        for key in ("class", "threshold", "operator", "conditioning",
                                                    "weighting", "percentile"))
                ):
                    raise ValueError(f"Population threshold changes the frozen discovery rule: {ident}")
                stability = (reviewed or {}).get("stability")
                registry[rule_id] = {
                    "rule_id": rule_id, "version": VERSION, "type": rule["class"],
                    "threshold": rule["threshold"], "operator": rule["operator"], "units": definition["units"],
                    "calibration_status": ("pilot_discovery_frozen" if rule["class"] == "population"
                                           else "fixed_pilot_policy"),
                    "calibration_slice": rule.get("conditioning"),
                    "calibration_support": part.get("calibration_support"),
                    "weighting": rule.get("weighting"), "percentile": rule.get("percentile"),
                    "quantile_estimator": stats.ALGORITHM.get(rule.get("weighting")),
                    "ties_and_zero": (f"Threshold ties are {'included' if '=' in rule['operator'] else 'excluded'}. "
                                      "Zero is evaluated subject to the descriptor and support conditions."),
                    "partition_sha256": PARTITION,
                    "source_publication_sha256": source_manifests[source],
                    "phase_a_rule_id": old_id if old_id in rows else part.get("phase_a_rule_id"),
                    "support": definition["minimum_evidence"],
                    "joint_thresholds": definition.get("rule_thresholds"),
                    "history_checkpoint_sha256": (pilot.provenance["f1_history_sha256"]
                                                  if scope.startswith("destination_history/") else None),
                    "phase_a_threshold_ties": (reviewed or {}).get("exact_threshold_ties"),
                    "stability": stability and {key: value for key, value in stability.items() if key != "replicates"},
                    "full_training_recalibration_required": rule["class"] == "population",
                }
            if rule is not None:
                items.append((phase_a_id, definition, part))
    return records, registry, items


def _freeze(directory, payload):
    path = directory / "selection_manifest.json"
    expected = stats.json_bytes(payload)
    if path.exists():
        if path.is_symlink() or path.read_bytes() != expected:
            raise ValueError("Existing marker selection differs from the authenticated freeze")
    else:
        with TemporaryDirectory(dir=directory) as temporary:
            scratch = Path(temporary) / path.name
            scratch.write_bytes(expected)
            scratch.replace(path)
    return file_sha256(path)


def _compact_rule(rule):
    return {key: value for key, value in rule.items()
            if key not in {"discovery", "application", "exact_threshold_ties", "stability", "reporting_reference"}}


def _selection_entry(part, review_card=None):
    result = {key: value for key, value in part.items() if key not in {"rule", "comparisons", "additional"}}
    if part.get("rule") is not None:
        result["rule"] = _compact_rule(part["rule"])
    if part.get("comparisons"):
        result["comparisons"] = [_compact_rule(rule) for rule in part["comparisons"]]
    if part.get("additional"):
        result["additional"] = [_selection_entry(item) for item in part["additional"]]
    if review_card is not None:
        result["phase_a_reference_rule_id"] = review_card["reference_candidate"]
    return result


def _verify_descriptors(items, markers, pilot, freeze):
    """Prove selected descriptors retain the authenticated Phase A discovery identity."""
    for ident in {item[0] for item in items}:
        marker = markers[ident]
        entry = freeze["markers"][ident]
        if entry["definition_sha256"] != stats.digest(marker.definition):
            raise ValueError(f"Phase A marker definition differs: {ident}")
        if marker.values is not None:
            index = marker.values.index
            selected = index.get_level_values("player_id").isin(pilot.discovery)
            if phase_a._calibration_fingerprint(stats.Sample.from_series(marker.values.loc[selected]),
                                                index[selected], marker.definition) != entry["discovery_descriptor_sha256"]:
                raise ValueError(f"Phase A discovery descriptor differs: {ident}")


def _scores(series, rule, pilot):
    sample = stats.Sample.from_series(series)
    result = np.full(len(sample.values), -1, dtype=np.int8)
    summaries = {}
    # Evaluate the same frozen rule in each known membership. No application result enters the freeze.
    for name, accounts in (("discovery", pilot.discovery), ("application", pilot.application)):
        selected = series.index.get_level_values("player_id").isin(accounts)
        result[selected] = stats.evaluate(sample.values[selected], rule)
        summaries[name] = stats.rates(result[selected], sample.players[selected])
        cutoff = rule["threshold"]
        summaries[name]["threshold_ties"] = int(np.count_nonzero(sample.values[selected] == cutoff)) if cutoff is not None else None
    return result, summaries


def _evaluate(items, markers, rows, pilot, modules):
    values, evidence, details, sensitivities = {}, {}, {}, {}
    reconciliations = Counter()
    for original, definition, part in items:
        marker = replace(markers[original], definition=definition)
        ident = definition["marker_id"]
        owner = modules[0 if definition["family"] in {"F0", "F1"} else 1]
        for number, rule in enumerate([part["rule"], *part.get("comparisons", ())]):
            adapted = owner.adapt(original, marker, pilot, rule)
            if adapted.values is None:
                raise ValueError(f"Selected rule has no source descriptor: {ident}")
            keys = publication.observation_keys(pilot, _scope(definition))
            if not publication.key_table(adapted.values.index).equals(keys):
                raise ValueError(f"Marker descriptor differs from the declared observation grid: {ident}")
            scores, summary = _scores(adapted.values, rule, pilot)
            reference = rows.get(rule.get("candidate_id"))
            primary = number == 0 and part["disposition"] in CATALOG
            comparable = part.get("phase_a_counts_comparable", True)
            if reference and comparable:
                for name, group in summary.items():
                    if any(value != reference[name][metric] for metric, value in group.items()
                           if metric not in {"threshold_ties", "equal_account_positive_prevalence"}):
                        raise ValueError(f"Phase A counts differ for {ident} {rule['candidate_id']} {name}")
                    if group["threshold_ties"] != reference["exact_threshold_ties"][name]:
                        raise ValueError(f"Phase A threshold ties differ for {ident} {rule['candidate_id']} {name}")
                reconciliation = "exact_counts_and_ties"
            elif reference:
                reconciliation = "changed_evaluability"
            else:
                reconciliation = "new_pilot_fixed_combination"
            if primary:
                reconciliations[reconciliation] += 1
                values[ident] = scores
                evidence[ident] = adapted.supporting
                details[ident] = {"counts": summary, "phase_a_reconciliation": reconciliation}
            else:
                key = f"{ident}/{number}"
                sensitivities[key] = {"marker_id": ident, "rule": _compact_rule(rule),
                                      "counts": summary, "phase_a_reconciliation": reconciliation}
    return values, evidence, details, sensitivities, reconciliations


def _value_digest(keys, values):
    return publication.alias_values_sha256(keys, publication.score_array(values))


def _bind_storage(records, registry, values, pilot):
    equivalences = defaultdict(list)
    inventory = Counter()
    for ident, record in records.items():
        rule = registry[record["rule_id"]]
        keys = publication.observation_keys(pilot, record["observation_scope"])
        if record["family"] == "F3":
            binding = publication.f3_binding(pilot, record)
            actual = publication._resolve_f3(binding, record, pilot)
            if not actual.equals(publication.score_array(values[ident])):
                raise ValueError(f"F3 column is not equivalent to the marker rule: {ident}")
            target = record.get("equivalent_in_pilot_to")
            if target:
                if not np.array_equal(values[ident], values[target]):
                    raise ValueError(f"F3 pilot alias is unequal: {ident}")
                binding = {"kind": "f3_pilot_alias", "target_marker_id": target,
                           "source": binding, "values_sha256": _value_digest(keys, values[ident])}
        else:
            binding = {"kind": "physical", "column": ident}
            concept = record["concept_id"]
            if concept in {"LOSS_STREAK", "LONG_LOSS_STREAK"} and rule["threshold"] == 10:
                equivalences[("loss_threshold_alias", record["grid"], record["funding"],
                              record["minimum_evidence"])].append(ident)
            if concept in {"STATE_OCCUPANCY_INCREASE", "STATE_OCCUPANCY_DECREASE"}:
                pairing = ((record["frozen_model_state"] == 1) == (rule["operator"] == ">="))
                equivalences[("occupancy_alias", record["grid"], record["funding"],
                              record["minimum_evidence"], record["frozen_model_sha256"], pairing)].append(ident)
        record["storage"] = binding

    comparisons = []
    for group, candidates in equivalences.items():
        if len(candidates) == 1:
            continue
        if len(candidates) != 2:
            raise ValueError(f"Ambiguous equivalence group: {group}")
        target, alias = sorted(candidates)
        identical = np.array_equal(values[target], values[alias])
        comparisons.append({"base": target, "candidate": alias, "kind": group[0], "identical": identical,
                            "differing_values": int(np.count_nonzero(values[target] != values[alias]))})
        if identical:
            keys = publication.observation_keys(pilot, records[alias]["observation_scope"])
            records[alias]["storage"] = {"kind": group[0], "target_marker_id": target,
                                         "values_sha256": _value_digest(keys, values[alias])}
    for record in records.values():
        inventory[record["storage"]["kind"]] += 1
    return dict(inventory), comparisons


def _coverage(values, supporting, index, phase_counts):
    reason_labels, flags = [], []
    for label, series in supporting.get("null_reasons", {}).items():
        if not publication.key_table(series.index).equals(index):
            raise ValueError(f"Misaligned marker diagnostic: {label}")
        reason_labels.append(label)
        flags.append(series.fillna(False).to_numpy(dtype=bool))
    support = {}
    for label, series in supporting.get("support_evidence", {}).items():
        if not publication.key_table(series.index).equals(index):
            raise ValueError(f"Misaligned marker evidence: {label}")
        support[label] = series.tolist()
    rows = []
    for row, value in enumerate(values):
        reasons = [name for name, flag in zip(reason_labels, flags, strict=True) if flag[row] and value == -1]
        if value == -1 and not reasons:
            reasons = ["unclassified_unavailable"]
        phase_counts.update(reasons)
        diagnostic = [(name, str(data[row])) for name, data in support.items() if pd.notna(data[row])]
        status = "unresolved" if value == -1 else "present" if value == 1 else "evaluated_absence"
        rows.append({"evaluability": status, "null_reasons": reasons, "evidence": diagnostic})
    return pa.array(rows, type=publication.STATUS)


def _write_tables(stage, records, values, evidence, details, pilot):
    groups = defaultdict(list)
    for ident, record in records.items():
        groups[record["grid"]].append(ident)

    layouts = {}
    for number, (grid, names) in enumerate(sorted(groups.items()), 1):
        record = records[names[0]]
        scope, representation = record["observation_scope"], record["representation"]
        keys = publication.observation_keys(pilot, scope)
        state = coverage = keys
        for ident in names:
            scores = values[ident]
            if records[ident]["storage"]["kind"] == "physical":
                state = state.append_column(ident, publication.score_array(scores))
            reasons = Counter()
            coverage = coverage.append_column(ident, _coverage(scores, evidence[ident], keys, reasons))
            details[ident]["diagnostic_null_reasons"] = dict(reasons)
        stem = f"grid-{number:02d}"
        state_name = f"{stem}-values.parquet" if len(state.column_names) > len(keys.column_names) else None
        coverage_name = f"{stem}-coverage.parquet"
        if state_name:
            pq.write_table(state, stage / state_name, compression="zstd")
        pq.write_table(coverage, stage / coverage_name, compression="zstd")
        layouts[grid] = {"representation": representation, "scope": scope, "keys": keys.column_names,
                         "observations": len(keys), "markers": names, "values_path": state_name,
                         "coverage_path": coverage_name}
    return layouts


def _comparisons(records, values, pilot):
    groups = defaultdict(list)
    for ident, record in records.items():
        if record["disposition"] == "PRIMARY_PILOT":
            groups[record["observation_scope"]].append(ident)
    overlap, counts = [], Counter()
    for scope, names in sorted(groups.items()):
        keys = publication.observation_keys(pilot, scope)
        accounts = np.asarray(keys["player_id"].to_pylist())
        for partition, roster in (("discovery", pilot.discovery), ("application", pilot.application)):
            inside = np.isin(accounts, list(roster))
            subset = {ident: values[ident][inside] for ident in names}
            for a, b in combinations(names, 2):
                metrics = stats.pair_metrics(subset[a], subset[b])
                counts[partition] += 1
                if (metrics["jointly_evaluable"] and (
                    metrics["positive_jaccard"] is not None and metrics["positive_jaccard"] >= 0.80
                    or metrics["identical_on_common_support"] and metrics["left_positive"]
                )):
                    overlap.append({"left": a, "right": b, "partition": partition, "scope": scope,
                                    "identical_including_nulls": bool(np.array_equal(subset[a], subset[b])),
                                    **metrics})
    return {"compared_pairs": dict(counts), "reported_pairs": overlap,
            "reporting_rule": "Jaccard at least 0.80 or equal positive scores on jointly evaluable keys."}


def _write_catalog(path, records, details, registry):
    lines = ["# Phase B pilot marker catalog", "",
             "Counts are positive / negative / unresolved, with evaluable accounts in parentheses.", "",
             "| Logical marker | Rule | Minimum evidence | Discovery | Application | Storage |",
             "| --- | --- | --- | ---: | ---: | --- |"]
    for ident, record in records.items():
        rule = registry[record["rule_id"]]
        counts = details[ident]["counts"]
        figures = [f"{summary['positive']} / {summary['negative']} / {summary['unresolved']} ({summary['evaluable_accounts']})"
                   for summary in counts.values()]
        axes = rule["joint_thresholds"]
        cutoff = (" AND ".join(f"{axis['operator']} {axis['value']} {axis['units']}" for axis in axes)
                  if axes else f"{rule['operator']} {rule['threshold']} {rule['units']}")
        lines.append(f"| {ident} | {cutoff} | {record['minimum_evidence']} | "
                     f"{' | '.join(figures)} | {record['storage']['kind']} |")
    path.write_text("\n".join(lines) + "\n")


def _write_json(path, data):
    path.write_bytes(stats.json_bytes(data))


def run(out, *, mode="publish"):
    from audit import marker_phase_b_f01, marker_phase_b_f234

    start, cpu = monotonic(), process_time()
    modules = (marker_phase_b_f01, marker_phase_b_f234)
    directory = Path(out).expanduser().resolve()
    if directory.parent != BASE or directory.name.startswith("behavioral-markers-phase-a"):
        raise ValueError("Phase B requires a dedicated restricted session_common destination")
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.stat().st_mode & 0o077:
        raise ValueError("Phase B destination must be owner-only")

    with _writer_lock(directory):
        if {entry.name for entry in directory.iterdir()} - {"bundle", ".publication.lock", "selection_manifest.json"}:
            raise ValueError("Choose a dedicated Phase B destination")
        reviewed, phase_a_bundle, phase_a_freeze, a_protected = phase_a_evidence()
        definitions, rows, decisions, cards = _definitions(phase_a_bundle, modules)
        pilot = authenticate()
        if (pilot.provenance != reviewed["input_provenance"] or len(pilot.protected) != EXPECTED["protected_paths_verified"]
                or pilot.provenance["partition_sha256"] != PARTITION):
            raise ValueError("Phase B requires the independently verified Phase A Training pilot")
        groups = _groups(pilot)
        if groups != {"discovery": {"accounts": 192, "sessions": 1733, "eligible_links": 1510},
                      "application": {"accounts": 48, "sessions": 350, "eligible_links": 297}}:
            raise ValueError("Phase B discovery and application counts differ")
        sources = source_pins(modules)
        if reviewed["sources_sha256"] != phase_a.source_pins():
            raise ValueError("Phase A source code differs from the authenticated analysis")
        records, registry, items = _catalog(definitions, rows, decisions, pilot)
        selection = {
            "version": VERSION, "partition_sha256": PARTITION, "groups": groups,
            "phase_a_receipt_sha256": PHASE_A_PINS[RECEIPT],
            "phase_a_freeze_sha256": a_protected[phase_a_freeze],
            "phase_a_definitions": {ident: _selection_entry(part, cards[ident]) for ident, part in sorted(decisions.items())},
            "logical_catalog": {ident: {key: value for key, value in record.items() if key != "fixed"}
                                for ident, record in records.items()},
        }
        selection_sha = _freeze(directory, selection)
        protected = pilot.protected | a_protected
        if mode != "publish":
            verify_files(protected)
            return {"version": VERSION, "stage": "selection_frozen", "selection_sha256": selection_sha,
                    "logical_catalog": len(records), "authenticated_families": len(pilot.provenance["family_manifests"]),
                    "protected_paths_verified": len(protected), "resources": phase_a._profile(start, cpu)}
        destination = directory / "bundle"
        if destination.exists():
            bundle = publication._read_generation(destination, pilot)
            if (bundle.manifest["sources_sha256"] != sources
                    or bundle.manifest["artifacts_sha256"]["selection_manifest.json"] != selection_sha):
                raise ValueError("Completed Phase B bundle belongs to a different snapshot")
            verify_files(protected)
            return bundle.manifest

        markers = phase_a.definitions(pilot)
        _verify_descriptors(items, markers, pilot, publication.read_json(phase_a_freeze))
        values, evidence, details, sensitivities, reconciliations = _evaluate(items, markers, rows, pilot, modules)
        storage_counts, equivalences = _bind_storage(records, registry, values, pilot)
        result = Counter(part["disposition"] for part in decisions.values())
        additions = Counter(item["disposition"] for part in decisions.values() for item in part.get("additional", ()))
        catalog_counts = Counter((row["family"], row["representation"], row["observation_scope"], row["funding"])
                                 for row in records.values() if row["disposition"] == "PRIMARY_PILOT")
        comparisons = _comparisons(records, values, pilot)

        with TemporaryDirectory(prefix=".phase-b-", dir=directory) as temporary:
            stage = Path(temporary) / "bundle"
            stage.mkdir(mode=0o700)
            layouts = _write_tables(stage, records, values, evidence, details, pilot)
            _write_json(stage / "marker_dictionary.json", {"version": VERSION, "markers": records, "grids": layouts})
            _write_json(stage / "threshold_registry.json",
                        {"version": VERSION, "selection_sha256": selection_sha, "rules": registry})
            _write_json(stage / "comparative_readiness.json", {
                "version": VERSION, "groups": groups, "storage": storage_counts,
                "phase_a_definition_dispositions": dict(result), "added_rule_dispositions": dict(additions),
                "phase_a_reconciliation": dict(reconciliations), "primary_counts": [
                    dict(family=family, representation=rep, scope=scope, funding=funding, markers=count)
                    for (family, rep, scope, funding), count in sorted(catalog_counts.items())],
                "coverage": details, "sensitivity": sensitivities, "equivalence": equivalences, "overlap": comparisons,
            })
            _write_catalog(stage / "primary_catalog.md", records, details, registry)
            (stage / "selection_manifest.json").write_bytes((directory / "selection_manifest.json").read_bytes())
            manifest = {
                "version": VERSION, "input_provenance": pilot.provenance, "sources_sha256": sources,
                "protected_paths_verified": len(protected), "logical_markers": len(records), "grids": len(layouts),
                "storage": storage_counts, "resources": phase_a._profile(start, cpu),
                "artifacts_sha256": {path.name: file_sha256(path) for path in sorted(stage.iterdir())},
            }
            _write_json(stage / "manifest.json", manifest)
            (stage / "manifest.sha256").write_text(file_sha256(stage / "manifest.json") + "\n")
            publication._read_generation(stage, pilot)
            verify_files(protected)
            if source_pins(modules) != sources:
                raise ValueError("Phase B source changed during publication")
            if (phase_a._profile(start, cpu)["peak_rss_kib"] > 2 * 1024**2
                    or monotonic() - start > 600):
                raise ValueError("Phase B exceeded the bounded resource budget")
            stage.replace(destination)
        return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mode", choices=("select", "profile", "publish"), default="publish")
    args = parser.parse_args()
    result = run(args.out, mode=args.mode)
    print(stats.json_bytes({key: value for key, value in result.items()
                            if key not in {"input_provenance", "sources_sha256", "artifacts_sha256"}}).decode(), end="")


if __name__ == "__main__":
    main()
