"""Descriptive stake-change analysis on the authenticated session F2 Training roster."""

import argparse
from bisect import bisect_right, insort_right
from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from functools import cache
import json
from pathlib import Path
import resource
from tempfile import TemporaryDirectory
from time import monotonic, process_time

import numpy as np
import pandas as pd

from audit.common_session_pilot import EDA_PATH, FX_PATH, FX_SHA256, ROOT, VALIDATION_PATH, _load_training_view
from audit.f0_session_pilot import COMMON_ROOT, _by_account
from audit.f2_session_pilot import _binding, _inputs
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.f2_session_signals import iter_blocks
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.publication import file_sha256

F2_DERIVATION_SHA256 = "335654996f073cef0a487e18c07c9f6125a63f050901e56fb3db9a62905b7a31"
FX_ABSOLUTE = tuple(map(Decimal, (".10", ".20", ".50", "1", "2", "3", "5", "10")))
RELATIVE_PERCENT = (10, 25, 50, 100, 150, 200)
STAKE_BAND_EDGES = tuple(map(Decimal, (".20", ".50", "1", "2", "5", "10")))
FUNDINGS = ("REAL", "BONUS", "MIXED")
WINDOWS = (1, 5, 10)
FORMER_MINIMA = (10, 20, 50)
HIST_QUANTILES = (25, 50, 75, 90, 95)
PAIR_DTYPE = np.dtype([
    ("account", "i4"), ("session", "i4"), ("funding", "i1"), ("band", "i1"), ("switch", "?"),
    ("previous_native", "f8"), ("current_native", "f8"), ("previous_eur", "f8"), ("current_eur", "f8"),
    ("delta_eur", "f8"), ("relative", "f8"), ("direction", "i1"), ("absolute_level", "i1"),
    ("relative_level", "i1"), ("elapsed", "f8"), ("previous_zero", "?"), ("current_zero", "?"),
])
REFERENCE_DTYPE = np.dtype([
    ("funding", "i1"), ("count", "i4"), ("first_game", "?"), ("switch", "?"), ("account", "i4"),
    ("p25_eur", "f8"), ("median_eur", "f8"), ("p75_eur", "f8"), ("p90_eur", "f8"), ("p95_eur", "f8"),
    ("delta_eur", "f8"), ("ratio", "f8"), ("relative", "f8"), ("percentile", "f8"),
])


def _native_cents(stake):
    numerator, denominator = stake.as_integer_ratio()
    cents, remainder = divmod(100 * numerator, denominator)
    if cents < 0 or remainder:
        raise ValueError("Expected a nonnegative provider-v4 cent stake")
    return cents


def _money_helpers(rate):
    @cache
    def measure(cents):
        with localcontext(prec=80):
            eur = Decimal(cents) * rate / 100
        band = 1 + bisect_right(STAKE_BAND_EDGES, eur) if cents else 0
        return float(eur), band, bisect_right(FX_ABSOLUTE, eur)
    return measure


def _quantile_numerator(sorted_cents, percentile):
    """Linear interpolation in exact hundredths of a native cent."""
    index, fraction = divmod((len(sorted_cents) - 1) * percentile, 100)
    base = sorted_cents[index]
    return base * 100 + (fraction * (sorted_cents[index + 1] - base) if fraction else 0)


def _reference(history, current, measure):
    if len(history) < min(FORMER_MINIMA):
        return None
    quantiles = tuple(_quantile_numerator(history, q) for q in HIST_QUANTILES)
    median = quantiles[1]
    current_exact = 100 * current
    return {
        "quantiles": quantiles,
        "eur_quantiles": tuple(measure(value)[0] / 100 for value in quantiles),
        "delta_eur": measure(current_exact - median)[0] / 100,
        "ratio": current_exact / median if median else None,
        "relative": (current_exact - median) / median if median else None,
        "percentile": bisect_right(history, current) / len(history),
    }


def _pair(previous, current, earlier, later, measure, account, session, funding, switched):
    change = current - previous
    prior_eur, band, _ = measure(previous)
    current_eur = measure(current)[0]
    magnitude, _, absolute_level = measure(abs(change))
    relative = change / previous if previous else float("nan")
    relative_level = (sum(100 * abs(change) >= pct * previous for pct in RELATIVE_PERCENT)
                      if previous else -1)
    direction = (change > 0) - (change < 0)
    return (account, session, funding, band, switched, previous / 100, current / 100, prior_eur, current_eur,
            direction * magnitude, relative, direction, absolute_level, relative_level,
            (later.timestamp_ns - earlier.timestamp_ns) / 1_000_000_000, previous == 0, current == 0)


def _response(cents, index, end, previous, reference, measure):
    response = {}
    previous_exact = 100 * previous
    median = reference["quantiles"][1] if reference else None
    for width in WINDOWS:
        window = None
        if index + width <= end:
            observed = sorted(cents[index:index + width])
            stake = _quantile_numerator(observed, 50)
            window = {
                "stake_eur": measure(stake)[0] / 100,
                "delta_previous_eur": measure(stake - previous_exact)[0] / 100,
                "relative_previous": (stake - previous_exact) / previous_exact if previous_exact else None,
                "delta_reference_eur": measure(stake - median)[0] / 100 if median is not None else None,
                "relative_reference": (stake - median) / median if median else None,
            }
        response[str(width)] = window
    return response


def extract_account(blocks, rate, account, session_ordinals):
    """Extract compatible pairs and past-only reference and response diagnostics."""
    measure = _money_helpers(rate)
    histories = defaultdict(list)
    seen_games = set()
    pairs, references, switches = [], [], []
    for block, rounds in blocks:
        funding = FUNDINGS.index(block["funding_source"])
        session = session_ordinals[block["session_id"]]
        cents = [_native_cents(row.stake) for row in rounds]
        run_ends = [len(rounds)] * len(rounds)
        for i in range(len(rounds) - 2, -1, -1):
            run_ends[i] = run_ends[i+1] if rounds[i].game_id == rounds[i+1].game_id else i+1
        for i, (row, current) in enumerate(zip(rounds, cents, strict=True)):
            switched = i > 0 and row.game_id != rounds[i-1].game_id
            history = histories[(row.game_id, funding)]
            first_game = row.game_id not in seen_games
            count = len(history)
            reference = _reference(history, current, measure)
            ref_values = (*reference["eur_quantiles"], reference["delta_eur"],
                          reference["ratio"], reference["relative"], reference["percentile"]) if reference else (None,) * 9
            references.append((funding, count, first_game, switched, account, *ref_values))
            if i:
                previous = cents[i-1]
                pair = _pair(previous, current, rounds[i-1], row, measure, account, session, funding, switched)
                pairs.append(pair)
                if switched:
                    principal = reference if count >= 20 else None
                    quantiles = principal["quantiles"] if principal else None
                    absolute_level, relative_level = pair[12:14]
                    large = absolute_level >= 4 and relative_level >= 3
                    switches.append({
                        "account": account, "funding": funding, "band": pair[3], "count": count,
                        "first_game": first_game, "zero_previous": not previous,
                        "pair_delta_eur": pair[9], "pair_relative": pair[10] if previous else None,
                        "reference_delta_eur": principal["delta_eur"] if principal else None,
                        "reference_relative": principal["relative"] if principal else None,
                        "reference_percentile": principal["percentile"] if principal else None,
                        "within_destination_iqr": None if not principal else quantiles[0] <= current * 100 <= quantiles[2],
                        "above_destination_p95": None if not principal else current * 100 > quantiles[4],
                        "below_destination_p25": None if not principal else current * 100 < quantiles[0],
                        "small_absolute_large_relative": bool(absolute_level < 2 and relative_level >= 3),
                        "large_absolute_relative": bool(large),
                        "large_within_destination_iqr": bool(large and principal and quantiles[0] <= current * 100 <= quantiles[2]),
                        "large_above_destination_p95": bool(large and principal and current * 100 > quantiles[4]),
                        "response": _response(cents, i, run_ends[i], previous, principal, measure),
                    })
            insort_right(history, current)
            seen_games.add(row.game_id)
    return np.array(pairs, dtype=PAIR_DTYPE), np.array(references, dtype=REFERENCE_DTYPE), switches


def _verified_f2():
    root = COMMON_ROOT / "f2-pilot-v1"
    der = root / "derivation_statistics.json"
    if file_sha256(der) != F2_DERIVATION_SHA256:
        raise ValueError("Expected independently verified F2 derivation")
    derived = json.loads(der.read_bytes())
    manifest_files = {name: root / name / ".current/provenance.json"
                      for name in derived["representations"]}
    manifest_files["cache"] = root / "cache/provenance.json"
    for name, path in manifest_files.items():
        expected = (derived["cache_manifest_sha256"] if name == "cache"
                    else derived["representations"][name]["manifest_sha256"])
        if file_sha256(path) != expected:
            raise ValueError("An accepted F2 manifest changed")
        for filename, digest in json.loads(path.read_bytes())["artifacts_sha256"].items():
            if file_sha256(path.parent / filename) != digest:
                raise ValueError("An accepted F2 payload changed")
    common = json.loads(manifest_files["cache"].read_bytes())["input_binding"]
    return common, json.loads((root / "cache/game_switching.json").read_bytes())


def reconcile(pairs, expected):
    def counts(rows):
        switches = rows[rows["switch"]]
        return {"adjacent_pairs": len(rows), "game_changes": len(switches),
                "affected_sessions": len(np.unique(switches["session"])),
                "affected_accounts": len(np.unique(switches["account"]))}

    def check(actual, reference):
        if any(reference[key] != value for key, value in actual.items()):
            raise ValueError("Game-stake reconstruction differs from verified F2")

    result = {"overall": counts(pairs), "funding": {}}
    check(result["overall"], expected["overall_counts"])
    for i, funding in enumerate(FUNDINGS):
        selected = pairs[pairs["funding"] == i]
        current = counts(selected)
        ref = expected["funding"][funding]
        check(current, ref)
        groups = {}
        for switch, group in enumerate(("same_game", "game_change")):
            rows = selected[selected["switch"] == switch]
            changed = int(np.count_nonzero(rows["direction"]))
            actual = {"pairs": len(rows), "stake_changes": changed,
                      "zero_denominator_exclusions": int(np.count_nonzero(rows["previous_zero"]))}
            check(actual, ref["adjacent_pair_groups"][group])
            groups[group] = actual | {"stake_change_fraction": changed / len(rows) if len(rows) else None}
        result["funding"][funding] = current | {"adjacent_pair_groups": groups}
    return result


def _distribution(values):
    values = np.array([v for v in values if v is not None], dtype=np.float64)
    values = values[np.isfinite(values)]
    quantiles = np.percentile(values, (25, 50, 75, 90, 95, 99)).tolist() if len(values) else [None] * 6
    return {"n": len(values)} | dict(zip(("p25", "p50", "p75", "p90", "p95", "p99"), quantiles, strict=True))


def summarize_references(references, switches):
    metrics = ("stake_eur", "delta_previous_eur", "relative_previous", "delta_reference_eur", "relative_reference")
    output = {}
    for category, funding in enumerate(FUNDINGS):
        all_rows = references[references["funding"] == category]
        selected = [row for row in switches if row["funding"] == category]
        funding_report = {}
        for scope, rows in (("all_rounds", all_rows), ("switches", all_rows[all_rows["switch"]])):
            counts = rows["count"]
            funding_report[scope] = {
                "rounds": len(rows), "first_game_any_funding": int(rows["first_game"].sum()),
                "no_previous_same_funding_game_stake": int((counts == 0).sum()),
                "insufficient_positive_prior_count_at_20": int(((counts > 0) & (counts < 20)).sum()),
                "history_count": _distribution(counts),
                "by_minimum": {str(n): {
                    "available": int((counts >= n).sum()),
                    "accounts_with_reference": len(np.unique(rows["account"][counts >= n])),
                    "positive_median": int(((counts >= n) & (rows["median_eur"] > 0)).sum()),
                    "distributions": {field: _distribution(rows[field][counts >= n]) for field in
                                      ("median_eur", "p25_eur", "p75_eur", "p90_eur", "p95_eur",
                                       "delta_eur", "ratio", "relative", "percentile")},
                } for n in FORMER_MINIMA},
            }
        by_band = {}
        groups = [("all", selected), *((str(b), [r for r in selected if r["band"] == b]) for b in range(8))]
        for band, rows in groups:
            past = [r for r in rows if r["count"] >= 20]
            windows = {}
            for width in map(str, WINDOWS):
                complete = [r["response"][width] for r in rows if r["response"][width] is not None]
                matched = [r["response"][width] for r in past if r["response"][width] is not None]
                windows[width] = {
                    "complete": len(complete), "incomplete": len(rows) - len(complete),
                    "with_frozen_reference": len(matched),
                    "distributions": {name: _distribution((r[name] for r in complete)) for name in metrics},
                    "same_switches_first_round_comparison": {
                        name: _distribution((r["response"]["1"][name] for r in rows if r["response"][width] is not None))
                        for name in metrics
                    },
                }
            by_band[band] = {
                "switches": len(rows), "with_reference": len(past), "windows": windows,
                "interpretation_cases": {key: sum(r[key] for r in rows) for key in (
                    "first_game", "small_absolute_large_relative", "large_absolute_relative",
                    "large_within_destination_iqr", "large_above_destination_p95")},
                "joint_switch_reference_position": {
                    direction: {
                        location: sum(test(r["pair_delta_eur"]) and pick(r) for r in past)
                        for location, pick in (
                            ("below_iqr", lambda r: r["below_destination_p25"]),
                            ("within_iqr", lambda r: r["within_destination_iqr"]),
                            ("above_p95", lambda r: r["above_destination_p95"]),
                            ("other", lambda r: (not r["within_destination_iqr"] and not r["above_destination_p95"]
                                                 and not r["below_destination_p25"])),
                        )
                    } for direction, test in (("increase", lambda x: x > 0), ("decrease", lambda x: x < 0),
                                                ("same", lambda x: x == 0))
                },
                "joint_pair_reference_deviations": {
                    f"{direction}_{reference_direction}": sum(
                        a(r["pair_delta_eur"]) and b(r["reference_delta_eur"]) for r in past
                    ) for direction, a in (("up", lambda x: x > 0), ("down", lambda x: x < 0), ("same", lambda x: x == 0))
                    for reference_direction, b in (("above", lambda x: x > 0), ("below", lambda x: x < 0),
                                                   ("equal", lambda x: x == 0))
                },
            }
        output[funding] = funding_report | {"switch_analysis": by_band}
    return output


def run(output):
    from audit.game_stake_summary import summarize_pairs

    started, cpu = monotonic(), process_time()
    if output.exists() or output.is_symlink() or not output.resolve().is_relative_to(ROOT / "data/processed"):
        raise ValueError("Choose a new restricted destination under data/processed")
    binding, f2 = _verified_f2()
    with pd.option_context("mode.string_storage", "python"):
        identity, locked, common, accounts = _inputs()
        if _binding(locked, common, accounts) != binding:
            raise ValueError("The live Training binding differs from the verified F2 cache")
        fx = FixedFXSnapshot.load(FX_PATH)
        if fx.fingerprint != FX_SHA256:
            raise ValueError("The frozen FX snapshot differs")
        sessions, blocks = (_by_account(common.tables[name]) for name in ("sessions", "gaming_blocks"))
        ordinals = {session: idx for idx, session in enumerate(common.tables["sessions"]["session_id"].to_pylist())}
        validation, eda = ValidationConfig.load(VALIDATION_PATH), EDAConfig.load(EDA_PATH)
        pair_batches, reference_batches, switches = [], [], []
        events = rounds = 0
        for ordinal, account in enumerate(accounts):
            view, item, _ = _load_training_view(locked, account, identity, validation, eda)
            pairs, references, responses = extract_account(
                iter_blocks(view, sessions[account], blocks[account]), fx.rates[item.currency], ordinal, ordinals
            )
            events += len(view.events)
            rounds += len(view.rounds)
            pair_batches.append(pairs)
            reference_batches.append(references)
            switches.extend(responses)
    pairs, references = np.concatenate(pair_batches), np.concatenate(reference_batches)
    del pair_batches, reference_batches
    if (len(accounts), events, rounds, len(references)) != (240, 697402, 693343, 693343):
        raise ValueError("Training history totals differ from the verified common pilot")
    reconciliation = reconcile(pairs, f2)
    extracted = monotonic() - started
    pair_report = summarize_pairs(pairs)
    payloads = {
        "comparison.json": pair_report,
        "reference_and_persistence.json": {
            "methods": {
                "reference_quantiles": "Linear interpolation of prior native stakes for the player, game and funding.",
                "percentile_position": "Fraction of prior stakes at or below the current stake.",
                "small_absolute_large_relative": "Below EUR 0.20 and at least 50% relative magnitude.",
                "large_absolute_relative": "At least EUR 1 and at least 50% relative magnitude.",
                "large_within_destination_iqr": "Large on both axes and inside the prior P25–P75 inclusive.",
                "large_above_destination_p95": "Large on both axes and strictly above the prior P95.",
                "response": "Complete uninterrupted destination-game windows; reference frozen at switch.",
            },
            "fundings": summarize_references(references, switches),
        },
        "reconciliation.json": reconciliation,
    }
    with TemporaryDirectory(prefix=".game-stake-", dir=output.parent) as tmp:
        stage = Path(tmp) / "generation"
        stage.mkdir(mode=0o700)
        for name, result in payloads.items():
            (stage / name).write_text(json.dumps(result, allow_nan=False, separators=(",", ":")) + "\n")
        files = [Path(__file__), Path(__file__).with_name("game_stake_summary.py"), FX_PATH, EDA_PATH, VALIDATION_PATH]
        files += [ROOT / name for name in ("audit/common_session_pilot.py", "audit/f2_session_pilot.py",
                                           "src/gambling_research/features/f2_session_signals.py")]
        manifest = {
            "version": "game-aware-stake-change-v1", "input_binding": binding,
            "f2_derivation_sha256": F2_DERIVATION_SHA256, "fx_sha256": fx.fingerprint,
            "source_fingerprints": {str(path.resolve().relative_to(ROOT)): file_sha256(path) for path in files},
            "accounts": len(accounts), "source_events": events, "eligible_rounds": rounds,
            "artifacts_sha256": {name: file_sha256(stage / name) for name in payloads},
            "resources": {"wall_seconds": monotonic() - started, "extraction_seconds": extracted,
                          "cpu_seconds": process_time() - cpu, "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},
        }
        (stage / "provenance.json").write_text(json.dumps(manifest, indent=2) + "\n")
        stage.rename(output)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.out), indent=2))


if __name__ == "__main__":
    main()
