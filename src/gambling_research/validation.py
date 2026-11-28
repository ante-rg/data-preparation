from collections import Counter
from dataclasses import asdict
from decimal import Decimal
import platform
import pandas as pd
import numpy as np
from .config import ValidationConfig
from .loader import Dataset, PlayerFile
from .normalization import normalize, complete_round_mask, present_identifiers


def validate_file(source: PlayerFile, config: ValidationConfig) -> dict:
    raw = source.raw
    report = dict(file=source.source_id, sha256=source.sha256, rows=len(raw),
                  columns=source.columns, findings=[], structural_issues=source.structural_issues)
    findings = report["findings"]
    def add(code, severity, indices=None, detail=None, count=None, field=None):
        ids = list(indices) if indices is not None else []
        item = dict(code=code, severity=severity, count=len(ids) if count is None else count,
                    examples=[{"csv_record": source.record_numbers[i] if source.record_numbers else int(i) + 2,
                               "event_id": str(raw.iloc[i].get("event_id", "")),
                               "event_order": str(raw.iloc[i].get("event_order", ""))}
                              | ({field: str(raw.iloc[i][field])} if field else {})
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
    def flag(code, mask, severity="error", detail=None, field=None):
        indices = raw.index[mask].tolist()
        if indices:
            add(code, severity, indices, detail, field=field)
    player_present = present_identifiers(raw.player_id)
    event_present = present_identifiers(raw.event_id)
    round_mask = raw.event_type.eq("ROUND")
    for c, present in (("player_id", player_present), ("event_id", event_present),
                       ("game_id", ~round_mask | present_identifiers(raw.game_id))):
        flag(f"missing_{c}", ~present, field=c)
    for c in ("event_order", "timestamp", "event_type"):
        flag(f"missing_{c}", raw[c].eq(""))
    report["player_ids"] = sorted(set(raw.loc[player_present, "player_id"]))
    if len(report["player_ids"]) != 1:
        add("player_cardinality", "error", count=len(report["player_ids"]), detail="Expected exactly one nonblank player per history")
    flag("duplicate_event_id", event_present & raw.event_id.duplicated(keep=False))
    flag("duplicate_rows", raw.duplicated(keep=False))
    for c in ("timestamp", "event_order"):
        flag(f"invalid_{c}", raw[c].ne("") & typed[c].isna())
    flag("invalid_balance_after", raw.balance_after.ne("") & typed.balance_after.isna(), "diagnostic",
         field="balance_after")
    # Invalid values only block admission when the stated event uses that field
    # for an implemented analysis. The specialized bonus finding below records
    # uncomputable bonus totals without excluding otherwise valid activity.
    analyzed_money = {
        "bet_amount": round_mask,
        "win_amount": round_mask | raw.event_type.eq("FreeRound"),
        "amount": raw.event_type.isin(("DepositWithdraw", "WithdrawalReserved", "WithdrawalCancelled")),
    }
    for c, relevant in analyzed_money.items():
        invalid = raw[c].ne("") & typed[c].isna()
        flag(f"invalid_{c}", invalid & relevant, field=c)
        unused = ~relevant & ~raw.event_type.eq("UpdateBonusBalance") if c == "amount" else ~relevant
        flag(f"invalid_unused_{c}", invalid & unused, "warning", field=c)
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
    complete = complete_round_mask(typed, config.funding_sources)
    report["complete_rounds"] = int(complete.sum())
    for c in ("bet_amount", "win_amount"):
        flag(f"unexpected_{c}", ~raw.event_type.isin(("ROUND", "FreeRound", "GameAction:bet", "GameAction:win", "GameAction:fbbet", "GameAction:fbwin", "BetRefund", "WithdrawalCorrection", "TournamentFee", "TournamentPrize", "FreeBetAwarded")) & raw[c].ne(""), "warning")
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
    for event, wrong_sign in [("WithdrawalReserved", lambda a: a is not None and a > 0), ("WithdrawalCancelled", lambda a: a is not None and a < 0)]:
        if event in config.known_event_types:
            flag(f"missing_or_invalid_{event}_amount", raw.event_type.eq(event) & typed.amount.isna())
            flag(f"invalid_sign_{event}", raw.event_type.eq(event) & typed.amount.map(wrong_sign))
    valid_times = [t for t in timestamps if t is not None]
    report["time_range_utc"] = [min(valid_times).isoformat(), max(valid_times).isoformat()] if valid_times else []
    # Only adjacent, interpretable events with contiguous event_order are comparable.
    # No initial balance is inferred. Unknown events break comparison, not filled with zero.
    residuals = []
    comparable = 0
    balances = typed.balance_after.tolist()
    bets = typed.bet_amount.tolist()
    wins = typed.win_amount.tolist()
    amounts = typed.amount.tolist()
    types = typed.event_type.tolist()
    complete_values = complete.tolist()
    for i in range(1, len(typed)):
        if balances[i-1] is None or balances[i] is None or orders[i-1] is None or orders[i] != orders[i-1]+1:
            continue
        delta = None
        if types[i] == "ROUND" and complete_values[i]:
            delta = wins[i] - bets[i]
        elif types[i] == "FreeRound":
            delta = wins[i]
        elif types[i] in ("DepositWithdraw", "UpdateBonusBalance"):
            delta = amounts[i]
        if delta is None:
            continue
        comparable += 1
        if abs(balances[i] - balances[i-1] - delta) > config.balance_tolerance:
            residuals.append(i)
    report["balance_comparable_transitions"] = comparable
    if residuals:
        add("balance_transition_mismatch", "diagnostic", residuals, "Heuristic only: combined available REAL+BONUS balances, reservations and unresolved wallet issues prevent full reconciliation")
    return report


def validate_dataset(dataset: Dataset, config: ValidationConfig = ValidationConfig(), progress=None) -> dict:
    from pathlib import PurePosixPath
    manifests = dataset.manifests or ({".": dataset.manifest} if dataset.manifest else {})
    metadata_issues = list(dataset.metadata_issues)
    warnings = list(dataset.metadata_warnings)
    expected = {}
    owner_entries = {}
    for owner, manifest in manifests.items():
        for entry in manifest.get("files", []):
            local = PurePosixPath(entry["file"])
            if local.is_absolute() or ".." in local.parts:
                metadata_issues.append(f"Invalid manifest reference: {owner}/{local}")
                continue
            name = str(PurePosixPath(owner) / local)
            if name in expected:
                metadata_issues.append(f"Overlapping manifest entries: {name}")
            expected[name] = entry
            owner_entries[name] = owner
    mappings = {}
    for row in dataset.currencies:
        mappings.setdefault(row.get("file"), []).append(row)
    currencies, global_events, global_players = Counter(), Counter(), Counter()
    currency_bases = Counter()
    reports, event_types, findings, severities = [], Counter(), Counter(), Counter()
    baseline = None
    group_stats = {}
    for index, source in enumerate(dataset.files, 1):
        report = validate_file(source, config)
        name = source.source_id
        parent = str(PurePosixPath(name).parent)
        local_issues = []
        local_warnings = []
        metadata = expected.get(name, {})
        report["manifest_checks"] = {k: actual == metadata[k] for k,actual in {
            "sha256": source.sha256, "events": len(source.raw),
            "completed_rounds": report.get("event_types", {}).get("ROUND", 0),
            "bytes": source.path.stat().st_size,
            "player_id": report.get("player_ids", [None])[0] if len(report.get("player_ids", [])) == 1 else None,
            "nullable_balance_events": report.get("missing_values", {}).get("balance_after", 0),
            "negative_balance_events": sum(x["count"] for x in report["findings"] if x["code"] == "negative_balance")
        }.items() if k in metadata}
        if parent in manifests and name not in expected:
            local_issues.append(f"History absent from manifest: {name}")
        if not all(report["manifest_checks"].values()):
            local_issues.append(f"Manifest mismatch: {name}")
        if baseline is None:
            baseline = source.columns
        if source.columns != baseline:
            local_warnings.append(f"Column layout differs from first history: {name}")
        mapping = mappings.get(name, [])
        currency = mapping[0].get("currency") if len(mapping) == 1 else None
        if not mapping:
            currency = metadata.get("currency") or None
            if not currency:
                local_warnings.append("Currency unavailable; preserve UNKNOWN and do not pool monetary values")
        elif not currency or len(mapping) != 1 or (metadata.get("currency") and metadata["currency"] != currency) or mapping[0].get("player_id") not in report.get("player_ids", []):
            local_issues.append(f"Missing, ambiguous or inconsistent currency mapping: {name}")
        report["currency_basis"] = mapping[0].get("currency_basis") if len(mapping)==1 else None
        report["source_net_id"] = mapping[0].get("net_id") if len(mapping)==1 else None
        if report["source_net_id"] and parent.split("/")[-1].isdigit() and parent.split("/")[-1] != report["source_net_id"]:
            local_issues.append(f"Currency mapping net_id disagrees with history directory: {name}")
        currency_bases[report["currency_basis"] or "UNSPECIFIED"] += 1
        report["currency"] = currency
        report["currency_status"] = "known" if currency else "unknown"
        report["metadata_issues"] = local_issues
        report["metadata_warnings"] = local_warnings
        report["manifest_owner"] = owner_entries.get(name)
        report["known_wallet_issue_pending"] = metadata.get("known_wallet_issue_pending")
        currencies[currency or "UNKNOWN"] += 1
        global_players.update(report.get("player_ids", []))
        if "event_id" in source.raw and list(source.raw.columns).count("event_id") == 1:
            global_events.update(source.raw.event_id[present_identifiers(source.raw.event_id)])
        reports.append(report)
        event_types.update(report.get("event_types", {}))
        for finding in report["findings"]:
            findings[finding["code"]] += finding["count"]
            severities[finding["severity"]] += finding["count"]
        stats = group_stats.setdefault(parent, dict(files=0, events=0, completed_rounds=0))
        stats["files"] += 1
        stats["events"] += report["rows"]
        stats["completed_rounds"] += report.get("event_types", {}).get("ROUND", 0)
        if progress:
            progress(index, len(dataset.files))
    present = {r["file"] for r in reports}
    for name in sorted(set(expected) - present):
        metadata_issues.append(f"Manifest history missing: {name}")
    for name in sorted(set(mappings)-present):
        warnings.append(f"Currency mapping without discovered history: {name}")
    manifest_totals = {}
    for owner, manifest in manifests.items():
        # Manifest totals refer to explicit membership, never all descendants.
        members = [r for r in reports if r["manifest_owner"] == owner]
        actuals = dict(accounts=len(members),events=sum(r["rows"] for r in members),
                       completed_rounds=sum(r.get("event_types",{}).get("ROUND",0) for r in members))
        checks = {k: actual==manifest[k] for k,actual in actuals.items() if k in manifest}
        manifest_totals[owner] = checks
        for k, passed in checks.items():
            if not passed:
                metadata_issues.append(f"Manifest total mismatch: {owner}: {k}")
    local_issue_list = [x for r in reports for x in r["metadata_issues"]]
    overall = dict(finding_counts_by_severity=dict(severities), files=len(reports), events=sum(r["rows"] for r in reports),
                   event_types=dict(event_types), findings=dict(findings), accounts_by_currency=dict(currencies),
                   groups=group_stats, currency_basis_counts=dict(currency_bases), metadata_error_files=sum(bool(r["metadata_issues"]) for r in reports),
                   duplicate_event_ids_across_dataset={k:v for k,v in global_events.items() if v>1},
                   players_in_multiple_files={k:v for k,v in global_players.items() if v>1})
    cfg = asdict(config)
    cfg["balance_tolerance"] = str(config.balance_tolerance)
    return dict(report_version=2, scope="Validation only; no clinical interpretation or training readiness inferred",
                runtime=dict(python=platform.python_version(), pandas=pd.__version__, numpy=np.__version__),
                configuration=cfg, overall=overall, metadata_issues=metadata_issues + local_issue_list,
                global_metadata_issues=metadata_issues, metadata_warnings=warnings,
                source_manifest=dataset.manifest, source_manifests=manifests, manifest_total_checks=manifest_totals,
                source_issues=dataset.source_issues, source_readmes=dataset.source_readmes, players=reports)
