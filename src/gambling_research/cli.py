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
    lines += ["", "## Event types", "", "| Type | Count |", "|---|---:|"]
    lines += [f"| {k} | {v} |" for k,v in sorted(overall["event_types"].items())]
    lines += ["", "## Findings", "", "Counts refer to affected rows/transitions per rule; the same row can trigger multiple rules.", "", "| Rule | Count |", "|---|---:|"]
    lines += [f"| {k} | {v} |" for k,v in sorted(overall["findings"].items())]
    lines += ["", "## Per-file findings", ""]
    for p in report["players"]:
        lines += [f"### {p['file']}", "", f"Manifest checks: {p.get('manifest_checks', {})}. Known wallet issue pending: {p.get('known_wallet_issue_pending')}.", "",
                  f"Missing cells (including structurally inapplicable fields): {p.get('missing_values', {})}", ""]
        for item in p["findings"]:
            lines.append(f"- {item['severity']}: {item['code']} = {item['count']}; example event_order values: {', '.join(x['event_order'] for x in item['examples'])}.")
        lines.append("")
    lines += ["## Metadata checks", ""]
    lines += [f"- {x}" for x in report["metadata_issues"]] or ["No metadata mismatches detected."]
    lines += ["", f"Duplicate event IDs: {len(overall['duplicate_event_ids_across_dataset'])}; players in multiple files: {len(overall['players_in_multiple_files'])}.", "",
              "## Interpretation and limitations", "",
              "All source files are preserved. Status is absent. Player IDs are original numeric account IDs according to the provider notes; they are not anonymized identifiers. Times are UTC; history completeness is unproven. EUR and BRL remain separate.", "",
              "MIXED rounds are retained as a distinct funding category; their REAL/BONUS allocation is unavailable. FreeRound credits are recorded in win_amount, not amount. GameAction events are retained and excluded from complete-round eligibility. BalanceCorrection, GameAction:terminal and UpdateFreebetsAwarded have unresolved semantics and remain unknown warnings. Missing freebet amounts are not zero. Activity after self-exclusion is not treated as an error or a clinical diagnosis.", "",
              "Balance mismatches are heuristic diagnostics, not evidence of missing transactions. No initial wallet is inferred, and unknown-event deltas are skipped. The manifest explicitly states training_ready=false, source_admission=false and wallet_reconciliation_verified=false.", "",
              "## Proposed EDA next steps", "",
              "1. Agree on observation cutoffs and trailing 7/14/30-day windows, using only events within each window. Confirm partial-window coverage; do not infer inactivity before the observed history.",
              "2. Describe eligible ROUND activity by player, currency and REAL/BONUS funding. Report ambiguous-event exclusions alongside all summaries.",
              "3. Configure a session inactivity gap, large-win definition, loss-run rules and deposit-response horizon before calculating behavioral measures. Use chronological order and explicit tie handling.",
              "4. Plot activity, stakes and deposits over time; then inspect session trends and pre-exclusion activity descriptively. Keep future target labels separate from features.",
              "5. Prototype aggregated, loss-to-deposit and win-response features only after these definitions are reviewed. Defer predictive models, tsfresh/catch22, PrefixSpan and HMM.", "",
              "## Reproducibility", "", f"Runtime: {report['runtime']}. Configuration and source SHA-256 values are recorded in validation.json.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Validate player CSVs without changing source data")
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--out", type=Path, default=Path("reports"))
    parser.add_argument("--config", type=Path, default=Path("config/validation.toml"))
    args = parser.parse_args()
    # Reject output inside raw data, including symlink aliases.
    if args.out.resolve() == args.raw.resolve() or args.raw.resolve() in args.out.resolve().parents:
        parser.error("Report output must be outside the raw data directory")
    config = ValidationConfig.load(args.config)
    report = validate_dataset(load_dataset(args.raw), config)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, content in [("validation.json", json.dumps(report, indent=2, ensure_ascii=False) + "\n"),
                          ("validation.md", markdown(report))]:
        target = args.out / name
        if target.is_symlink():
            parser.error(f"Refusing symlink output: {target}")
        target.write_text(content, encoding="utf-8")
    print(json.dumps(report["overall"], indent=2))

if __name__ == "__main__":
    main()
