from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import tomllib

ROOT = Path.cwd()
BASELINE = ROOT / "data/processed/f3_pilot"
RAW = ROOT / "data/raw"
PREFLIGHT = ROOT / "data/processed/f4_preflight/summary.json"
META = json.loads((BASELINE / "provenance.json").read_bytes())
KNOWN = set(tomllib.loads((ROOT / "config/validation_v4.toml").read_text())["known_event_types"])
BARRIERS = set(tomllib.loads((ROOT / "config/eda_v4.toml").read_text())["additional_continuity_break_types"])
FUNDS = ("REAL", "BONUS", "MIXED")
COUNTS = (
    "eligible_rounds", "source_blocks", "unsupported_currency_rounds", "unscorable_rounds",
    "warmup_rounds", "short_fragment_rounds", "short_fragments", "modeled_rounds", "sequences",
    "deposit_events", "withdrawal_events", "bonus_credit_events", "bonus_debit_events",
    "free_spin_payout_events", "deposit_withdrawal_zero_events", "bonus_zero_events",
    "free_spin_zero_events", "deposit_withdrawal_missing_events", "bonus_missing_events",
    "free_spin_missing_events",
)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
PRICE_CEILING = Decimal("1e100")


def rows(path):
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def utc_ns(value):
    text = value.replace("Z", "+00:00")
    frac = re.search(r"\.(\d+)", text)
    remainder = int(frac.group(1).ljust(9, "0")[6:9]) if frac else 0
    delta = datetime.fromisoformat(text) - EPOCH
    return (86400 * delta.days + delta.seconds) * 10**9 + delta.microseconds * 1000 + remainder


def fiscal_key(event, amount, win):
    if event == "DepositWithdraw":
        label, positive, negative, value = "deposit_withdrawal", "deposit_events", "withdrawal_events", amount
    elif event == "UpdateBonusBalance":
        label, positive, negative, value = "bonus", "bonus_credit_events", "bonus_debit_events", amount
    elif event == "FreeRound":
        label, positive, negative, value = "free_spin", "free_spin_payout_events", "free_spin_missing_events", win
    else:
        return None
    if not value:
        return label + "_missing_events"
    money = Decimal(value)
    return positive if money > 0 else negative if money < 0 else label + "_zero_events"


def history(raw_key, expected_n):
    content = (RAW / raw_key).read_bytes()
    assert sha256(content).hexdigest() == META["raw_input_sha256"][raw_key]
    blocks = {funding: [] for funding in FUNDS}
    pending = Counter()
    context = Counter()
    reset = True
    previous_order = previous_time = previous_funding = None
    length = total = 0
    positive = False

    for row in csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline="")):
        event = row["event_type"]
        order = int(row["event_order"])
        reset = (reset or (previous_order is not None and order != previous_order + 1)
                 or event in BARRIERS or event not in KNOWN or event.startswith("GameAction:"))
        previous_order = order
        if event != "ROUND":
            key = fiscal_key(event, row["amount"], row["win_amount"])
            if key:
                pending[key] += 1
            continue

        total += 1
        at = utc_ns(row["timestamp"])
        funding = row["funding_source"]
        stake, payout = Decimal(row["bet_amount"]), Decimal(row["win_amount"])
        assert funding in FUNDS and row["game_id"] and row["player_id"].strip() and row["event_id"].strip()
        assert 0 <= stake <= PRICE_CEILING and 0 <= payout <= PRICE_CEILING
        assert stake == 0 or stake >= Decimal("0.01")
        positive |= stake > 0
        if reset or funding != previous_funding or at - previous_time > 1_800_000_000_000:
            if length:
                blocks[previous_funding].append((length, context))
            length, context = 0, Counter()
        if length:
            context.update(pending)
        pending.clear()
        length += 1
        previous_time, previous_funding, reset = at, funding, False
    if length:
        blocks[previous_funding].append((length, context))
    assert total == expected_n
    return positive, blocks


def partition(records, validation_accounts):
    positive = Counter(entry["currency"] for entry in records if entry["positive"])
    supported = {currency for currency, count in positive.items() if currency and currency.upper() != "UNKNOWN" and count >= 5}
    entire = Counter(dict.fromkeys(COUNTS, 0))
    currencies = defaultdict(Counter)
    funding_counts = {funding: Counter(dict.fromkeys(COUNTS, 0)) for funding in FUNDS}
    n_scoreable = 0
    for entry in records:
        currency = entry["currency"]
        counts = Counter(dict.fromkeys(COUNTS, 0))
        for funding, blocks in entry["blocks"].items():
            for length, annotations in blocks:
                local = Counter(eligible_rounds=length, source_blocks=1)
                if currency not in supported:
                    local["unsupported_currency_rounds"] += length
                else:
                    local["warmup_rounds"] += 1
                    if length < 6:
                        local["short_fragments"] += 1
                        local["short_fragment_rounds"] += length - 1
                    else:
                        local["sequences"] += 1
                        local["modeled_rounds"] += length - 1
                        local.update(annotations)
                funding_counts[funding].update(local)
                counts.update(local)
        currencies[currency].update(counts)
        currencies[currency]["accounts"] += 1
        currencies[currency]["accounts_with_modeled_rounds"] += bool(counts["modeled_rounds"])
        n_scoreable += bool(counts["modeled_rounds"])
        entire.update(counts)
    stats = dict(
        supported_currencies=sorted(supported),
        exceeds_fit_limit=entire["modeled_rounds"] > 200000,
        accounts=len(records),
        accounts_with_modeled_rounds=n_scoreable,
        totals=dict(entire),
        by_currency={name: dict(counts) for name, counts in currencies.items()},
        by_funding={name: dict(counts) for name, counts in funding_counts.items()},
    )
    if validation_accounts is not None:
        stats["validation_accounts"] = validation_accounts
    return stats


def main():
    preflight_content = PREFLIGHT.read_bytes()
    saved = json.loads(preflight_content)
    assert saved["frozen_v1_manifest_sha256"] == sha256((BASELINE / "provenance.json").read_bytes()).hexdigest()
    for name in ("observation_index.csv", "split_assignments.csv"):
        assert sha256((BASELINE / name).read_bytes()).hexdigest() == META["artifacts_sha256"][name]
    split = {row["observation_id"]: row["split"] for row in rows(BASELINE / "split_assignments.csv")}
    currency_paths = {
        (package, row["player_id"]): f"{package}/{row['file']}"
        for package in ("p1", "p2") for row in rows(RAW / package / "account_currency.csv")
    }
    evidence = []
    strata = defaultdict(list)
    for row in rows(BASELINE / "observation_index.csv"):
        key = row["observation_id"]
        if float(row["session_gap_minutes"]) != 30 or split[key] != "discovery":
            continue
        package, player = row["source_package"], row["player_id"]
        raw_key = currency_paths[package, player]
        strata[package, META["panel"]["size_bytes_band_by_selected_input"][raw_key]].append(key)
        positive, blocks = history(raw_key, int(row["observed_round_count"]))
        evidence.append(dict(key=key, currency=row["currency"], positive=positive, blocks=blocks))
    assert len(evidence) == 192 and len(strata) == 10
    membership = [[], [], []]
    for _, group in sorted(strata.items()):
        ordered = sorted(group, key=lambda key: (sha256(f"f4-discovery-fold-v1:{key}".encode()).digest(), key))
        for key in ordered:
            marker = sum(map(len, membership)) % 3
            membership[marker].append(key)
    assert set(map(len, membership)) == {64}
    assert saved["fold_membership_sha256"] == sha256(json.dumps(membership, separators=(",", ":")).encode()).hexdigest()

    computed = []
    for fold_number, member in enumerate(membership, start=1):
        population = [entry for entry in evidence if entry["key"] not in set(member)]
        aggregate = partition(population, len(member)) | {"fold": fold_number}
        assert aggregate == saved["folds"][fold_number - 1], fold_number
        computed.append(aggregate["totals"]["modeled_rounds"])
    final = partition(evidence, None)
    assert final == saved["final_discovery"]
    print(json.dumps({
        "oracle": "independent v4 csv reader, timestamp/funding/continuity blocks and exact aggregate reconstruction",
        "preflight_sha256": sha256(preflight_content).hexdigest(),
        "discovery_histories_sha256_verified": len(evidence),
        "application_histories_read": 0,
        "matched_fold_fit_emissions": computed,
        "matched_final_fit_emissions": final["totals"]["modeled_rounds"],
        "final_scoreable_accounts": final["accounts_with_modeled_rounds"],
        "matched_funding_modeled_rounds": {
            key: stats["modeled_rounds"] for key, stats in final["by_funding"].items()
        },
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
