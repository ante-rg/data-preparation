from collections import Counter
from dataclasses import asdict
from decimal import Decimal
import platform
import pandas as pd
import numpy as np
from .config import ValidationConfig
from .loader import Dataset, PlayerFile
from .normalization import normalize, MONEY_COLUMNS


def validate_file(source: PlayerFile, config: ValidationConfig) -> dict:
    raw = source.raw
    report = dict(file=source.path.name, sha256=source.sha256, rows=len(raw),
                  columns=source.columns, findings=[], structural_issues=source.structural_issues)
    findings = report["findings"]
    def add(code, severity, indices=None, detail=None, count=None):
        ids = list(indices) if indices is not None else []
        item = dict(code=code, severity=severity, count=len(ids) if count is None else count,
                    examples=[{"csv_record": source.record_numbers[i] if source.record_numbers else int(i) + 2,
                               "event_id": str(raw.iloc[i].get("event_id", "")),
                               "event_order": str(raw.iloc[i].get("event_order", ""))}
                              for i in ids[:config.example_limit]])
        if detail:
            item["detail"] = detail
        findings.append(item)
    missing = sorted(set(config.required_columns) - set(source.columns))
    report["missing_columns"] = missing
    report["extra_columns"] = sorted(set(source.columns) - set(config.required_columns))
    if missing:
        add("missing_columns", "error", detail=missing, count=len(missing))
    if source.structural_issues:
        add("malformed_structure", "error", detail=source.structural_issues, count=len(source.structural_issues))
    if len(source.columns) != len(set(source.columns)):
        return report
    report["missing_values"] = {c: int(raw[c].eq("").sum()) for c in raw.columns}
    if not len(raw):
        add("empty_history", "error", count=1)
    if missing:
        return report
    typed = normalize(raw)
    def flag(code, mask, severity="error", detail=None):
        indices = raw.index[mask].tolist()
        if indices:
            add(code, severity, indices, detail)
    for c in ("player_id", "event_id", "event_order", "timestamp", "event_type"):
        flag(f"missing_{c}", raw[c].eq(""))
    report["player_ids"] = sorted(set(raw.player_id) - {""})
    if len(report["player_ids"]) != 1:
        add("player_cardinality", "error", count=len(report["player_ids"]), detail="Expected exactly one nonblank player per history")
    flag("duplicate_event_id", raw.event_id.ne("") & raw.event_id.duplicated(keep=False))
    flag("duplicate_rows", raw.duplicated(keep=False))
    for c in (*MONEY_COLUMNS, "timestamp", "event_order"):
        flag(f"invalid_{c}", raw[c].ne("") & typed[c].isna())
    timestamps = typed.timestamp.tolist()
    orders = typed.event_order.tolist()
    flag("timestamp_reversal", [a is not None and b is not None and b < a for a,b in zip([None]+timestamps[:-1],timestamps)])
    flag("event_order_not_increasing", [a is not None and b is not None and b <= a for a,b in zip([None]+orders[:-1],orders)])
    flag("event_order_gap", [a is not None and b is not None and b > a+1 for a,b in zip([None]+orders[:-1],orders)], "warning")
    if orders and orders[0] is not None and orders[0] != config.expected_order_start:
        add("event_order_start", "warning", [0], "Partial histories may have a different start")
    flag("duplicate_event_order", raw.event_order.ne("") & typed.event_order.notna() & typed.event_order.duplicated(keep=False))
    for c in ("bet_amount", "win_amount"):
        flag(f"negative_{c}", typed[c].map(lambda v: v is not None and v < 0))
    flag("negative_balance", typed.balance_after.map(lambda v: v is not None and v < 0), "diagnostic")
    report["event_types"] = {str(k): int(v) for k,v in raw.event_type.value_counts().items()}
    report["funding_sources"] = {str(k): int(v) for k,v in raw.funding_source.value_counts().items()}
    flag("unknown_event_type", ~raw.event_type.isin(config.known_event_types), "warning", "Preserved; semantics require provider clarification")
    round_mask = raw.event_type.eq("ROUND")
    complete = round_mask & typed.bet_amount.notna() & typed.win_amount.notna() & typed.bet_amount.map(lambda v: v is not None and v >= 0) & typed.win_amount.map(lambda v: v is not None and v >= 0) & raw.game_id.ne("") & raw.funding_source.isin(config.funding_sources)
    report["complete_rounds"] = int(complete.sum())
    for c in ("bet_amount", "win_amount"):
        flag(f"unexpected_{c}", ~raw.event_type.isin(("ROUND", "FreeRound", "GameAction:bet", "GameAction:win")) & raw[c].ne(""), "warning")
    flag("unexpected_round_amount", round_mask & raw.amount.ne(""), "warning", "ROUND uses bet_amount and win_amount; amount semantics are unconfirmed")
    flag("incomplete_or_invalid_round", round_mask & ~complete)
    flag("mixed_funding_unsplit", round_mask & raw.funding_source.eq("MIXED"), "warning", "Valid round; retain MIXED separately because REAL/BONUS allocations are unavailable")
    flag("unknown_funding_source", raw.funding_source.ne("") & ~raw.funding_source.isin(config.funding_sources), "warning")
    flag("ambiguous_game_action", raw.event_type.str.startswith("GameAction:"), "warning", "Do not group into logical rounds or include in round-based calculations")
    for event, fields in {"DepositWithdraw": ["amount"], "UpdateBonusBalance": ["amount"], "FreeRound": ["win_amount"]}.items():
        for c in fields:
            flag(f"missing_or_invalid_{event}_{c}", raw.event_type.eq(event) & typed[c].isna())
    flag("zero_deposit_withdraw", raw.event_type.eq("DepositWithdraw") & typed.amount.map(lambda v: v == 0), "warning")
    flag("negative_free_round_credit", raw.event_type.eq("FreeRound") & typed.win_amount.map(lambda v: v is not None and v < 0))
    flag("missing_balance", raw.balance_after.eq(""), "diagnostic")
    valid_times = [t for t in timestamps if t is not None]
    report["time_range_utc"] = [min(valid_times).isoformat(), max(valid_times).isoformat()] if valid_times else []
    # Only adjacent, interpretable events with contiguous event_order are comparable.
    # No initial balance is inferred. Unknown events break comparison, not filled with zero.
    residuals = []
    comparable = 0
    for i in range(1, len(typed)):
        prev, row = typed.iloc[i-1], typed.iloc[i]
        if prev.balance_after is None or row.balance_after is None or orders[i-1] is None or orders[i] != orders[i-1]+1:
            continue
        delta = None
        if row.event_type == "ROUND" and complete.iloc[i]:
            delta = row.win_amount - row.bet_amount
        elif row.event_type == "FreeRound":
            delta = row.win_amount
        elif row.event_type in ("DepositWithdraw", "UpdateBonusBalance"):
            delta = row.amount
        if delta is None:
            continue
        comparable += 1
        if abs(row.balance_after - prev.balance_after - delta) > config.balance_tolerance:
            residuals.append(i)
    report["balance_comparable_transitions"] = comparable
    if residuals:
        add("balance_transition_mismatch", "diagnostic", residuals, "Heuristic only: combined available REAL+BONUS balances, reservations and unresolved wallet issues prevent full reconciliation")
    return report


def validate_dataset(dataset: Dataset, config: ValidationConfig = ValidationConfig()) -> dict:
    reports = [validate_file(f, config) for f in dataset.files]
    metadata_issues = list(dataset.metadata_issues)
    expected = {x["file"]: x for x in dataset.manifest.get("files", [])}
    for name in sorted(set(expected) - {f.path.name for f in dataset.files}):
        metadata_issues.append(f"Manifest history missing: {name}")
    currencies = {}
    global_events = Counter()
    global_players = Counter()
    baseline = dataset.files[0].columns if dataset.files else []
    for source, report in zip(dataset.files, reports):
        metadata = expected.get(source.path.name, {})
        report["manifest_checks"] = {k: actual == metadata[k] for k,actual in {
            "sha256": source.sha256, "events": len(source.raw),
            "completed_rounds": report.get("event_types", {}).get("ROUND", 0),
            "bytes": source.path.stat().st_size,
            "player_id": report.get("player_ids", [None])[0] if len(report.get("player_ids", [])) == 1 else None,
            "nullable_balance_events": report.get("missing_values", {}).get("balance_after", 0),
            "negative_balance_events": sum(x["count"] for x in report["findings"] if x["code"] == "negative_balance")
        }.items() if k in metadata}
        if expected and not metadata:
            metadata_issues.append(f"History absent from manifest: {source.path.name}")
        if not all(report["manifest_checks"].values()):
            metadata_issues.append(f"Manifest mismatch: {source.path.name}")
        if source.columns != baseline:
            metadata_issues.append(f"Column layout differs: {source.path.name}")
        mappings = [x for x in dataset.currencies if x.get("file") == source.path.name]
        currency = mappings[0].get("currency") if len(mappings) == 1 else None
        if not currency or (metadata.get("currency") and metadata["currency"] != currency) or (mappings and mappings[0].get("player_id") not in report.get("player_ids", [])):
            metadata_issues.append(f"Missing, ambiguous or inconsistent currency mapping: {source.path.name}")
        report["currency"] = currency
        report["known_wallet_issue_pending"] = metadata.get("known_wallet_issue_pending")
        if currency:
            currencies[currency] = currencies.get(currency, 0) + 1
        global_players.update(report.get("player_ids", []))
        if "event_id" in source.raw:
            global_events.update(x for x in source.raw.event_id if x)
    event_types = Counter()
    findings = Counter()
    for r in reports:
        event_types.update(r.get("event_types", {}))
        findings.update({x["code"]: x["count"] for x in r["findings"]})
    severities = Counter()
    for r in reports:
        for finding in r["findings"]:
            severities[finding["severity"]] += finding["count"]
    overall = dict(finding_counts_by_severity=dict(severities), files=len(reports), events=sum(r["rows"] for r in reports),
                   event_types=dict(event_types), findings=dict(findings), accounts_by_currency=currencies,
                   duplicate_event_ids_across_dataset={k:v for k,v in global_events.items() if v>1},
                   players_in_multiple_files={k:v for k,v in global_players.items() if v>1})
    for key, actual in [("accounts",len(reports)), ("events",overall["events"]), ("completed_rounds",event_types["ROUND"])]:
        if key in dataset.manifest and dataset.manifest[key] != actual:
            metadata_issues.append(f"Manifest total mismatch: {key}")
    cfg = asdict(config)
    cfg["balance_tolerance"] = str(config.balance_tolerance)
    return dict(report_version=1, scope="Validation only; no clinical interpretation or training readiness inferred",
                runtime=dict(python=platform.python_version(), pandas=pd.__version__, numpy=np.__version__),
                configuration=cfg, overall=overall, metadata_issues=metadata_issues,
                source_manifest=dataset.manifest, source_issues=dataset.source_issues, players=reports)
