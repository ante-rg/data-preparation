"""Run descriptive analysis and export its tables, figures and provenance."""
from datetime import date, datetime, timezone
from decimal import Decimal
import csv
import hashlib
import json
from pathlib import Path
import platform
import pandas as pd
import numpy as np
from ..config import ValidationConfig
from ..loader import Dataset, discover_files
from .config import EDAConfig
from .coverage import prepare, iter_prepared, blocking_errors
from .activity import activity_tables
from .financial import financial_tables
from .sessions import session_tables

KEYS = ["file", "player_id", "currency"]
ROUND_STATS = ["rounds", "total_wagered", "total_winnings", "net_gambling_result", "mean_stake", "min_stake", "max_stake", "std_stake_sample"]
TABLE_COLUMNS = {
    "coverage": KEYS + ["source_events", "window_events", "eligible_rounds", "first_event_utc", "last_event_utc", "observed_span_hours", "calendar_days_spanned", "event_active_days", "round_active_days", "continuity_breaks", "history_completeness"],
    "exclusions": ["file", "scope", "count", "reason"],
    "daily_activity": KEYS + ["date_utc", "events", "rounds", "deposits", "withdrawals"],
    "hourly_activity": KEYS + ["hour_utc", "rounds"],
    "round_intervals": KEYS + ["previous_event_id", "event_id", "gap_seconds"],
    "round_financials": KEYS + ["funding_source"] + ROUND_STATS,
    "transactions": KEYS + ["deposit_count", "deposit_amount", "withdrawal_count", "withdrawal_amount", "zero_transaction_count", "bonus_credit", "bonus_debit", "bonus_credit_observed", "bonus_debit_observed", "missing_bonus_amount_count", "free_round_bonus_credit", "funding_attribution"],
    "deposit_intervals": KEYS + ["previous_event_id", "event_id", "gap_seconds"],
    "sessions": KEYS + ["gap_minutes", "session_id", "start_utc", "end_utc", "duration_seconds", "rounds", "rounds_per_elapsed_minute", "funding_categories", "boundary_censoring"],
    "session_financials": KEYS + ["gap_minutes", "session_id", "funding_source"] + ROUND_STATS,
    "session_sensitivity": KEYS + ["gap_minutes", "sessions", "median_duration_seconds", "total_elapsed_seconds", "median_rounds", "singleton_sessions"],
}


def serialize(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(type(value).__name__)


def safe_target(path: Path, raw: Path) -> Path:
    """Reject symlink outputs and paths resolving inside raw, before any writes."""
    if any(p.is_symlink() for p in [path, *path.parents]):
        raise ValueError(f"Refusing symlink output: {path}")
    if path.resolve().is_relative_to(raw.resolve()):
        raise ValueError("Report output must be outside the raw data directory")
    return path


def snapshot(raw: Path) -> dict[str, str]:
    def digest(path):
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    return {p.relative_to(raw).as_posix(): digest(p) for p in discover_files(raw)}


def build_tables(dataset: Dataset, validation: dict, config: EDAConfig, validation_config: ValidationConfig):
    views, coverage, exclusions = prepare(dataset, validation, config, validation_config)
    tables = {name: [] for name in TABLE_COLUMNS}
    tables["coverage"] = coverage
    tables["exclusions"] = exclusions
    for view in views:
        daily, hourly, intervals = activity_tables(view)
        rounds, transactions, deposits = financial_tables(view)
        sessions, session_financials, sensitivity = session_tables(view, config)
        for name, rows in [("daily_activity",daily), ("hourly_activity",hourly), ("round_intervals",intervals),
            ("round_financials",rounds), ("transactions",transactions), ("deposit_intervals",deposits),
            ("sessions",sessions), ("session_financials",session_financials), ("session_sensitivity",sensitivity)]:
            tables[name].extend(rows)
    return views, tables


def select_plot_files(validation: dict, limit: int) -> list[str]:
    """Round-robin source directories; largest eligible histories first in each."""
    from collections import defaultdict, deque
    groups = defaultdict(list)
    repeated = validation["overall"]["players_in_multiple_files"]
    if validation.get("global_metadata_issues", validation["metadata_issues"]):
        return []
    for report in validation["players"]:
        if report.get("metadata_issues") or blocking_errors(report):
            continue
        if any(p in repeated for p in report.get("player_ids", [])):
            continue
        # Duplicated event IDs are checked again by iter_prepared before plotting.
        groups[str(Path(report["file"]).parent)].append(report)
    queues = {key: deque(sorted(rows, key=lambda r: (-r.get("complete_rounds",0), r["file"]))) for key,rows in groups.items()}
    selected = []
    while len(selected) < limit and any(queues.values()):
        for key in sorted(queues):
            if queues[key] and len(selected) < limit:
                selected.append(queues[key].popleft()["file"])
    return sorted(selected)


def write_eda(dataset: Dataset, validation: dict, config: EDAConfig, validation_config: ValidationConfig,
              out: Path, raw: Path, input_hashes: dict[str,str]) -> dict:
    from contextlib import ExitStack
    from types import SimpleNamespace
    from .plots import overview, player_timeline, cohort_overview
    import matplotlib
    selected = select_plot_files(validation, config.max_player_plots)
    names = {name: f"player_{i:03d}.png" for i,name in enumerate(selected,1)}
    targets = ([out / "summary.md", out / "provenance.json"]
               + [out / "tables" / f"{name}.csv" for name in TABLE_COLUMNS]
               + [out / "figures" / name for name in ["overview.png", *names.values()]])
    for target in targets:
        safe_target(target, raw)
    if snapshot(raw) != input_hashes:
        raise ValueError("Raw inputs changed during analysis; rerun to obtain a consistent snapshot")
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
    # Only compact summaries remain in memory. Large interval/session tables stream
    # to CSV one history at a time, as do raw and normalized events.
    retained = {"coverage", "exclusions", "round_financials", "transactions", "session_sensitivity"}
    tables = {name: [] for name in TABLE_COLUMNS}
    plotted = []
    with ExitStack() as stack:
        writers = {}
        for name, columns in TABLE_COLUMNS.items():
            handle = stack.enter_context((out / "tables" / f"{name}.csv").open("w", newline="", encoding="utf-8"))
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writers[name] = writer
        def write(name, rows):
            for row in rows:
                writers[name].writerow({k: serialize(v) if isinstance(v, (datetime,date,Decimal)) else v for k,v in row.items()})
            if name in retained:
                tables[name].extend(rows)
        for index, (view, coverage, excluded) in enumerate(iter_prepared(dataset, validation, config, validation_config),1):
            write("exclusions", excluded)
            if view is not None:
                write("coverage", [coverage])
                daily, hourly, intervals = activity_tables(view)
                for name, rows in [("daily_activity",daily),("hourly_activity",hourly),("round_intervals",intervals)]:
                    write(name, rows)
                rounds, transactions, deposits = financial_tables(view)
                for name, rows in [("round_financials",rounds),("transactions",transactions),("deposit_intervals",deposits)]:
                    write(name, rows)
                sessions, session_financials, sensitivity = session_tables(view, config)
                for name, rows in [("sessions",sessions),("session_financials",session_financials),("session_sensitivity",sensitivity)]:
                    write(name, rows)
                if view.file in names:
                    player_timeline(view, daily, out / "figures" / names[view.file])
                    plotted.append(SimpleNamespace(file=view.file, player_id=view.player_id, currency=view.currency))
            if len(dataset.files)>50 and (index%100==0 or index==len(dataset.files)):
                print(f"EDA: {index}/{len(dataset.files)} histories visited", flush=True)
    if snapshot(raw) != input_hashes:
        raise ValueError("Raw inputs changed during analysis; rerun")
    if len(tables["coverage"]) > 40:
        cohort_overview(tables["coverage"], tables["session_sensitivity"], out / "figures" / "overview.png")
    else:
        overview_views = [SimpleNamespace(file=r["file"], player_id=r["player_id"],
            events=pd.DataFrame({"timestamp":[r["first_event_utc"],r["last_event_utc"]]} if r["first_event_utc"] else {"timestamp":[]})) for r in tables["coverage"]]
        overview(overview_views, tables["session_sensitivity"], out / "figures" / "overview.png")
    fingerprint = hashlib.sha256(json.dumps(input_hashes, sort_keys=True).encode()).hexdigest()
    figure_names = ["overview.png"] + [names[p.file] for p in plotted]
    # A file blocked by a cross-history duplicate is not part of the plot artifacts.
    artifact_targets = [t for t in targets if t.parent.name != "figures" or t.name in figure_names]
    provenance = dict(report_version=2, created_at_utc=datetime.now(timezone.utc).isoformat(),
        scope="Descriptive EDA only; no predictive features, models or clinical interpretation",
        raw_input_sha256=input_hashes, input_fingerprint=fingerprint,
        validation_policy="Fresh validation on the same source snapshot on every invocation; no cached reports consumed",
        validation_configuration=validation["configuration"], eda_configuration=config.to_dict(),
        analysis_source_sha256={str(p.relative_to(Path(__file__).parents[1])): hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in sorted(Path(__file__).parents[1].rglob("*.py"))},
        runtime=dict(python=platform.python_version(), pandas=pd.__version__, numpy=np.__version__, matplotlib=matplotlib.__version__),
        analyzed_histories=len(tables["coverage"]), source_histories=len(dataset.files),
        eligible_rounds=sum(r["eligible_rounds"] for r in tables["coverage"]),
        incomplete_bonus_histories=sum(r["missing_bonus_amount_count"]>0 for r in tables["transactions"]),
        unknown_currency_histories=sum(r["currency"]=="UNKNOWN" for r in tables["coverage"]),
        plot_selection="Directory-stratified, largest complete-round histories first within each directory; figures are descriptive examples, not a representative sample",
        plotted_histories=[p.file for p in plotted],
        validation_metadata_issues=validation["metadata_issues"],
        validation_findings=validation["overall"]["findings"],
        source_limitations={owner:{k:manifest.get(k) for k in ("training_ready", "source_admission", "full_history_proven", "wallet_reconciliation_verified")} for owner,manifest in validation.get("source_manifests",{}).items()},
        artifacts=[str(t.relative_to(out)) for t in artifact_targets])
    (out / "provenance.json").write_text(json.dumps(provenance, indent=2, default=serialize)+"\n", encoding="utf-8")
    (out / "summary.md").write_text(summary(provenance, tables, plotted, figure_names, config), encoding="utf-8")
    return provenance


def summary(provenance, tables, views, figure_names, config) -> str:
    lines = ["# Descriptive EDA", "", f"Analyzed **{provenance['analyzed_histories']} of {provenance['source_histories']} histories**, containing **{provenance['eligible_rounds']:,} eligible rounds**.", "",
        "UTC timestamps; currencies are preserved when known and otherwise explicitly UNKNOWN; REAL, BONUS and MIXED stay separate. No balance-derived behavior, risk scores or predictive models.", "",
        f"Observation start: {config.observation_start or 'first available event'} (inclusive). End: {config.observation_end or 'last available event (included)'}. An explicit end is exclusive. History completeness is unverified; observed endpoints do not establish continuous coverage.", "",
        "![Coverage and session sensitivity](figures/overview.png)", "", "## Coverage", "",
        "| Player | Currency | Events in scope | Eligible rounds | Round-active UTC days | Calendar days spanned |",
        "|---|---|---:|---:|---:|---:|"]
    highlights = [f"- {provenance.get('unknown_currency_histories',0)} analyzed histories have UNKNOWN currency; monetary summaries are per account only.",
                  f"- {provenance.get('incomplete_bonus_histories',0)} histories have missing bonus-adjustment amounts; full bonus-credit/debit totals are unavailable."]
    if provenance["eligible_rounds"]:
        largest = max(tables["coverage"], key=lambda r: r["eligible_rounds"])
        highlights.append(f"- Player {largest['player_id']} contributes {largest['eligible_rounds']:,} rounds ({100*largest['eligible_rounds']/provenance['eligible_rounds']:.1f}% of eligible rounds). Pooled event summaries would disproportionately reflect this history.")
        active = [r["round_active_days"] for r in tables["coverage"] if r["eligible_rounds"]]
        highlights.append(f"- Histories with rounds have {min(active)}–{max(active)} recorded round-active UTC days; calendar spans should not be treated as equally observed exposure.")
    if tables["session_sensitivity"]:
        totals = [f"{gap:g} minutes: {sum(r['sessions'] for r in tables['session_sensitivity'] if r['gap_minutes'] == gap)}" for gap in config.session_gap_minutes]
        highlights.append("- Total sessions by inactivity threshold: " + "; ".join(totals) + ". These are sensitivity results, not a selected optimal threshold.")
    if highlights:
        insertion = lines.index("## Coverage")
        lines[insertion:insertion] = ["## Initial observations", "", *highlights, ""]
    for r in tables["coverage"][:config.report_row_limit]:
        lines.append(f"| {r['player_id']} | {r['currency']} | {r['window_events']} | {r['eligible_rounds']} | {r['round_active_days']} | {r['calendar_days_spanned']} |")
    lines += ["", "## Round financial summaries", "", "Net result = winnings minus wagers for eligible ROUND events; excludes free-round credits and standalone GameAction events. No cross-currency or cross-funding monetary total is produced.", "",
        "| Player | Currency | Funding | Rounds | Wagered | Winnings | Net result | Mean stake |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|"]
    def money(value):
        return f"{value:.2f}" if value is not None else "—"
    for r in tables["round_financials"][:config.report_row_limit]:
        lines.append(f"| {r['player_id']} | {r['currency']} | {r['funding_source']} | {r['rounds']} | {money(r['total_wagered'])} | {money(r['total_winnings'])} | {money(r['net_gambling_result'])} | {money(r['mean_stake'])} |")
    lines += ["", "## Deposits and withdrawals", "", "Withdrawals are positive magnitudes in this table. Financial flows are not assigned to funding sources from blank fields. Bonus adjustments and free-round bonus credits are separate in transactions.csv. Missing bonus amounts leave full bonus-credit/debit totals blank; observed known-amount subtotals and missing counts are exported explicitly.", "",
        "| Player | Currency | Deposits | Deposit amount | Withdrawals | Withdrawal amount |", "|---|---|---:|---:|---:|---:|"]
    for r in tables["transactions"][:config.report_row_limit]:
        lines.append(f"| {r['player_id']} | {r['currency']} | {r['deposit_count']} | {money(r['deposit_amount'])} | {r['withdrawal_count']} | {money(r['withdrawal_amount'])} |")
    lines += ["", "## Session sensitivity", "", "A new session starts when the eligible-round gap is strictly greater than the configured threshold, or continuity is broken by an unknown/GameAction event or missing event_order span. Financial events do not extend a round session. Equal timestamps retain source order. Durations include pauses and are not continuous play time. Observation and continuity boundaries may truncate sessions.", "",
        "| Player | Gap (minutes) | Sessions | Median duration (minutes) | Singleton sessions |", "|---|---:|---:|---:|---:|"]
    for r in tables["session_sensitivity"][:config.report_row_limit]:
        duration = r["median_duration_seconds"]
        lines.append(f"| {r['player_id']} | {r['gap_minutes']:g} | {r['sessions']} | {duration/60:.2f} | {r['singleton_sessions']} |" if duration is not None else f"| {r['player_id']} | {r['gap_minutes']:g} | 0 | — | 0 |")
    lines += ["", "## Exclusions and validation context", "",
        "Structural, chronological and required-round validation errors exclude the affected history. Missing UpdateBonusBalance amounts instead make full bonus totals unavailable while preserving independent ROUND analyses. Global metadata inconsistencies block all histories; file-specific metadata errors block only their affected histories. Missing manifests or currencies are warnings. UNKNOWN monetary values remain per account without pooled totals. Duplicate IDs across files and players split across files block affected histories. Known balance diagnostics and unresolved event warnings do not block otherwise valid histories. Counts below overlap scopes and must not be added together.", ""]
    for row in tables["exclusions"][:config.report_row_limit]:
        lines.append(f"- {row['file']}: {row['reason']} — {row['count']} rows; scope: {row['scope']}.")
    if not tables["exclusions"]:
        lines.append("No event or history exclusions.")
    lines += ["", f"Validation findings: `{provenance['validation_findings']}`. See [validation report](../validation.md) for examples and known wallet limitations.", "",
        "## Individual timelines", "", f"Showing {len(views)} directory-stratified examples, selecting largest-round histories within each folder (limit {config.max_player_plots}). All eligible histories remain in the CSV tables. These plots are not a representative sample. Markdown table sections show at most {config.report_row_limit} rows; linked CSV tables are complete.", "", "Daily bars include only dates with recorded events. Blank dates have unverified coverage. UTC hours are not local clock time. Dotted vertical lines mark self-exclusion, which is not a clinical diagnosis.", ""]
    for view, name in zip(views,figure_names[1:]):
        lines += [f"### {view.file} — Player {view.player_id} ({view.currency})", "", f"![Player {view.player_id} timeline](figures/{name})", ""]
    lines += ["## Tables and definitions", "", "CSV tables retain exact decimal monetary values. Sample stake standard deviation uses n−1 and is blank for fewer than two rounds. Empty statistics and zero-duration session rates are blank, not zero. round_intervals.csv omits pairs crossing continuity barriers; deposit_intervals.csv records observed deposit gaps even across unverified spans. No empty calendar bins are filled. Hourly counts describe recorded eligible rounds by UTC clock hour, not exposure-adjusted rates.", "",
        f"The primary session gap is {config.primary_session_gap_minutes:g} minutes; every configured gap is exported for comparison. Session IDs are local to player and gap; join using file, player_id, currency, gap_minutes and session_id. Financial session summaries retain funding categories.", ""]
    lines += [f"- [{name}.csv](tables/{name}.csv)" for name in tables]
    lines += ["", "## Next research decisions", "", "Review temporal coverage and session sensitivity before choosing a session default or sampling frequency. Confirm GameAction, BalanceCorrection and freebet semantics, and MIXED allocations with the provider. Then define configurable loss runs, significant wins and response horizons before behavioral-response EDA. Trailing 7/14/30-day features, sequential mining, automated time-series features, HMM fitting and predictive models remain deferred.", "",
        "## Reproducibility", "", "[Provenance](provenance.json) records source and supporting-file hashes, both configurations, runtime versions, exclusions context and the generated artifact list. Validation is recomputed on the current input snapshot; old validation reports are not trusted. Reports with skipped histories are partial descriptive outputs, not a readiness approval.", ""]
    return "\n".join(lines)
