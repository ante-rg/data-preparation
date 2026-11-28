import argparse
import json
from pathlib import Path
from .config import ValidationConfig
from .loader import load_dataset
from .validation import validate_dataset


def markdown(report: dict) -> str:
    overall = report["overall"]
    lines = ["# Initial data validation", "", report["scope"], "",
             f"Histories: {overall['files']}; events: {overall['events']:,}. No monetary amounts are combined across currencies.", "",
             "## File comparison", "", "| File | Currency | Events | ROUND | Complete ROUND | UTC range |",
             "|---|---|---:|---:|---:|---|"]
    for p in report["players"]:
        lines.append(f"| {p['file']} | {p.get('currency')} | {p['rows']} | {p.get('event_types', {}).get('ROUND', 0)} | {p.get('complete_rounds', 0)} | {' to '.join(p.get('time_range_utc', []))} |")
    lines += ["", "## Source directories", "", "| Directory | Files | Events | ROUND |", "|---|---:|---:|---:|"]
    lines += [f"| {name} | {stats['files']} | {stats['events']} | {stats['completed_rounds']} |" for name, stats in report["overall"].get("groups", {}).items()]
    lines += ["", "## Event types", "", "| Type | Count |", "|---|---:|"]
    lines += [f"| {k} | {v} |" for k,v in sorted(overall["event_types"].items())]
    lines += ["", "## Findings", "", "Counts refer to affected rows/transitions per rule; the same row can trigger multiple rules.", "", "| Rule | Count |", "|---|---:|"]
    lines += [f"| {k} | {v} |" for k,v in sorted(overall["findings"].items())]
    lines += ["", "## Per-file findings", ""]
    for p in report["players"]:
        lines += [f"### {p['file']}", "", f"Manifest checks: {p.get('manifest_checks', {})}. Known wallet issue pending: {p.get('known_wallet_issue_pending')}.", "",
                  f"Missing cells (including structurally inapplicable fields): {p.get('missing_values', {})}", "",
                  f"Currency basis: {p.get('currency_basis')}; source net_id: {p.get('source_net_id')}. Metadata issues: {p.get('metadata_issues', [])}; warnings: {p.get('metadata_warnings', [])}", ""]
        for item in p["findings"]:
            lines.append(f"- {item['severity']}: {item['code']} = {item['count']}; example event_order values: {', '.join(x['event_order'] for x in item['examples'])}.")
        lines.append("")
    lines += ["## Metadata checks", ""]
    lines += ([f"- {x}" for x in report["metadata_issues"]] or ["No metadata mismatches detected."])
    lines += ["", "Metadata warnings:", ""] + [f"- {x}" for x in report.get("metadata_warnings", [])]
    lines += ["", f"Duplicate event IDs: {len(overall['duplicate_event_ids_across_dataset'])}; players in multiple files: {len(overall['players_in_multiple_files'])}.", "",
              "## Interpretation and limitations", "",
              "All source files are preserved. Paths are relative to the selected raw root. IDs are treated as supplied; provider documentation is retained separately. Timestamps have explicit zones and are parsed as UTC. Currency is taken only from explicit metadata; UNKNOWN is never a currency-conversion assumption. Folder names are source grouping labels, not inferred project or currency semantics.", "",
              "MIXED rounds are retained as a distinct funding category; their REAL/BONUS allocation is unavailable. FreeRound credits are recorded in win_amount, not amount. GameAction events are retained and excluded from complete-round eligibility. The selected validation profile recognizes documented event names without inferring complete financial accounting. Source corrections and computed reconciliation records are not player deposits or withdrawals. Missing freebet amounts are not zero. Activity after self-exclusion is not treated as an error or a clinical diagnosis.", "",
              "Balance mismatches are heuristic diagnostics, not evidence of missing transactions. No initial wallet is inferred, and unknown-event deltas are skipped. Provider readiness/completeness declarations are recorded per supplied manifest. Missing manifests do not establish readiness or complete histories.", "",
              "## Proposed EDA next steps", "",
              "1. Agree on observation cutoffs and trailing 7/14/30-day windows, using only events within each window. Confirm partial-window coverage; do not infer inactivity before the observed history.",
              "2. Describe eligible ROUND activity by player, currency and REAL/BONUS funding. Report ambiguous-event exclusions alongside all summaries.",
              "3. Configure a session inactivity gap, large-win definition, loss-run rules and deposit-response horizon before calculating behavioral measures. Use chronological order and explicit tie handling.",
              "4. Plot activity, stakes and deposits over time; then inspect session trends and pre-exclusion activity descriptively. Keep future target labels separate from features.",
              "5. Prototype aggregated, loss-to-deposit and win-response features only after these definitions are reviewed. Defer predictive models, tsfresh/catch22, PrefixSpan and HMM.", "",
              "## Reproducibility", "", f"Runtime: {report['runtime']}. Configuration and source SHA-256 values are recorded in validation.json.", ""]
    if report.get("source_readmes"):
        lines += ["", "## Supplied source documentation", "", "These are provider statements, not independently verified guarantees. Currency-basis counts: " + str(overall.get("currency_basis_counts", {})), ""]
        for path,content in report["source_readmes"].items():
            lines += [f"### {path}", "", *["> " + line for line in content.splitlines()], ""]
    return "\n".join(lines)


def main():
    from .eda.config import EDAConfig
    from .eda.report import safe_target, snapshot
    parser = argparse.ArgumentParser(description="Validate and explore chronological player histories")
    parser.add_argument("command", nargs="?", choices=("validate", "eda", "all", "behavioral"), default="validate")
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--out", type=Path, default=Path("reports"), help="Report root; EDA outputs go in its eda/ directory")
    parser.add_argument("--config", "--validation-config", dest="config", type=Path, default=Path("config/validation.toml"))
    parser.add_argument("--eda-config", type=Path, default=Path("config/eda.toml"))
    parser.add_argument("--behavioral-config",type=Path,default=Path("config/behavioral.toml"))
    args = parser.parse_args()
    try:
        for target in (args.out, args.out / "validation.json", args.out / "validation.md"):
            safe_target(target, args.raw)
        if args.command in ("eda", "all", "behavioral"):
            eda_config = EDAConfig.load(args.eda_config)
            if args.command!="behavioral":
                safe_target(args.out / "eda", args.raw)
                # Reject existing symlink descendants before creating any reports.
                if (args.out / "eda").exists():
                    for path in (args.out / "eda").rglob("*"):
                        safe_target(path, args.raw)
        if args.command=="behavioral":
            from .behavioral.config import BehavioralConfig
            behavioral_config=BehavioralConfig.load(args.behavioral_config)
            safe_target(args.out/"behavioral",args.raw)
            if (args.out/"behavioral").exists():
                for path in (args.out/"behavioral").rglob("*"):safe_target(path,args.raw)
        config = ValidationConfig.load(args.config)
        hashes = snapshot(args.raw)
        dataset = load_dataset(args.raw)
        def progress(done, total):
            if total > 50 and (done % 100 == 0 or done == total):
                print(f"Validation: {done}/{total} histories", flush=True)
        report = validate_dataset(dataset, config, progress=progress)
        if snapshot(args.raw) != hashes or any(hashes.get(p["file"]) != p["sha256"] for p in report["players"]):
            raise ValueError("Raw inputs changed during validation; rerun")
        args.out.mkdir(parents=True, exist_ok=True)
        for name, content in [("validation.json", json.dumps(report, indent=2, ensure_ascii=False) + "\n"),
                              ("validation.md", markdown(report))]:
            (args.out / name).write_text(content, encoding="utf-8")
        console = dict(report["overall"])
        for key in ("duplicate_event_ids_across_dataset", "players_in_multiple_files"):
            console[key] = len(console[key])
        print(json.dumps(console, indent=2))
        if args.command in ("eda", "all"):
            from .eda.report import write_eda
            result = write_eda(dataset, report, eda_config, config, args.out / "eda", args.raw, hashes)
            print(f"EDA: {result['analyzed_histories']}/{result['source_histories']} histories, "
                  f"{result['eligible_rounds']} eligible rounds. Report: {args.out / 'eda' / 'summary.md'}")
        if args.command=="behavioral":
            from .behavioral.report import write_behavioral
            result=write_behavioral(dataset,report,eda_config,behavioral_config,args.out/"behavioral",args.raw,hashes)
            print(f"Behavioral EDA complete: {result['analyzed_histories']} histories, report: {args.out/'behavioral'/'summary.md'}")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

if __name__ == "__main__":
    main()
