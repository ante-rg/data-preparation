"""Independent session F3 lineage, raw replay, support and matrix audit."""

import argparse
from collections import Counter, defaultdict
import csv
from fractions import Fraction
import gzip
from hashlib import sha256
import io
from itertools import combinations, product
import json
from math import ceil, isclose
from pathlib import Path
import tomllib

import numpy as np

# Previously verified independent raw parser and baseline authentication.
from audit.f0_session_oracle import (
    COMMON, COMMON_SHA, FX_SHA, LOCK_SHA, RESTRICTED, ROOT, ROSTER_SHA,
    Source, checked_bytes, policy, read_json, require, verified_table,
)
from audit.game_stake_oracle import verify_preconditions


SECOND = 10**9
HOUR = 3600 * SECOND
STATE = ("presence", "count", "frequency")
TRANSITION = ("appearance", "disappearance", "count_change", "frequency_change")
THRESHOLDS = {
    "primary": (Fraction(1), Fraction(1, 2)),
    "sensitivity": (Fraction(1, 5), Fraction(1, 4)),
}
MODIFIERS = {
    "GAME_SWITCH": "GAME", "PACE_TIE": "PACE_TIE",
    "PACE_FASTER": "PACE", "PACE_SLOWER": "PACE",
    "WIN_SIGNIFICANT": "WIN", "STAKE_INCREASE": "STAKE", "STAKE_DECREASE": "STAKE",
    "STAKE_STABLE": "STAKE",
}
LEGACY = {
    "f3_pilot": "3a0c491f25945d135fef6e24c8bdd3590c50556b4199016cca6a42dae69dca6d",
    "f3_v2": "8a0af970e90012ac4e312957fef5cf22e2f527a2d37053332e30965dd589e787",
    "f3_v2_profile": "c06d0a55846c9d7ac362b02f345c3eed242e088102ba05748a638b8b6995bced",
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def compare(observed, expected, context):
    if isinstance(expected, dict):
        require(observed.keys() == expected.keys(), context + " fields")
        for key, value in expected.items():
            compare(observed[key], value, f"{context}.{key}")
    elif isinstance(expected, float):
        require(observed is not None and isclose(observed, expected, rel_tol=1e-10, abs_tol=1e-12), context)
    else:
        require(observed == expected, context)


def quota(sizes, n):
    shares = {key: Fraction(n * size, sum(sizes.values())) for key, size in sizes.items()}
    lower = {key: int(value) for key, value in shares.items()}
    for key in sorted(shares, key=lambda key: (lower[key] - shares[key], key))[:n - sum(lower.values())]:
        lower[key] += 1
    return lower


def ranks(namespace, keys):
    return sorted(keys, key=lambda key: (sha256(f"{namespace}:{key}".encode()).digest(), key))


def independent_split(selected, accounts):
    group = {}
    ordered_strata = defaultdict(list)
    packages = Counter(accounts[key]["source_package"] for key in selected)
    seats = quota(packages, 48)
    application = set()
    for package in sorted(packages):
        members = sorted((key for key in selected if accounts[key]["source_package"] == package),
                         key=lambda key: (accounts[key]["file_size"], key))
        for index, key in enumerate(members):
            band = next(k for k in range(5) if index < (k + 1) * len(members) // 5)
            group[key] = (package, band)
            ordered_strata[package, band].append(key)
        sizes = {s: len(keys) for s, keys in ordered_strata.items() if s[0] == package}
        for stratum, count in quota(sizes, seats[package]).items():
            application.update(ranks("f3-session-discovery-application-v1", ordered_strata[stratum])[:count])
    rows = [{"player_id": key, "package": group[key][0], "size_band": group[key][1],
             "f3_partition": "application" if key in application else "discovery"} for key in selected]
    return rows, group


def finance_token(kind, amount, payout):
    if kind == "DepositWithdraw" and amount:
        return "DEPOSIT" if amount > 0 else "WITHDRAWAL"
    if kind == "UpdateBonusBalance" and amount:
        return "BONUS_CREDIT" if amount > 0 else "BONUS_DEBIT"
    if kind == "FreeRound" and payout is not None and payout > 0:
        return "FREE_SPIN_PAYOUT"
    return None


def items_for(stake, payout, game, previous_game, previous_stake, gap, previous_gap, coefficient, mode):
    observed, missing = set(), set()
    if not stake:
        missing.add("WIN")
    elif payout / stake >= 10:
        observed.add("WIN_SIGNIFICANT")
    if gap is None:
        missing.update(("PACE_TIE", "PACE"))
    elif gap == 0:
        observed.add("PACE_TIE")
    elif not previous_gap:
        missing.add("PACE")
    elif Fraction(gap, previous_gap) <= Fraction(1, 2):
        observed.add("PACE_FASTER")
    elif Fraction(gap, previous_gap) >= 2:
        observed.add("PACE_SLOWER")
    if previous_game is None:
        missing.add("GAME")
    switched = previous_game is not None and game != previous_game
    if switched:
        observed.add("GAME_SWITCH")
    if not previous_stake or (switched and coefficient is None):
        missing.add("STAKE")
    else:
        signed = stake / previous_stake - 1
        direction = "STAKE_INCREASE" if signed > 0 else "STAKE_DECREASE"
        if switched:
            amount, relative = THRESHOLDS[mode]
            if abs(signed) >= relative and abs(stake * coefficient - previous_stake * coefficient) >= amount:
                observed.add(direction)
        elif abs(signed) <= Fraction(1, 20):
            observed.add("STAKE_STABLE")
        else:
            observed.add(direction)
    return frozenset(observed), frozenset(missing)


def raw_sequences(source, sessions, blocks, coefficient):
    previous = {}
    for block in blocks:
        positions = [i for i in range(block["first_round_position"], block["last_round_position"] + 1)
                     if i in source.rounds]
        require(len(positions) == block["round_count"], "Independent raw gaming block width")
        previous.update(zip(positions[1:], positions, strict=False))
    results = {}
    for row in sessions:
        by_mode = {mode: [] for mode in THRESHOLDS}
        tally = Counter()
        start, stop = row["first_event_position"], row["last_event_position"]
        local_rounds = [i for i in range(start, stop + 1) if i in source.rounds]
        previous_round = previous_gap = segment = None
        for i in range(start, stop + 1):
            if source.continuity[i] != segment:
                previous_round = previous_gap = None
                segment = source.continuity[i]
                tally["continuity_segments"] += 1
            if i in source.rounds:
                funding, game, stake, payout = source.rounds[i]
                result = "WIN" if payout > stake else "LOSS" if payout < stake else "BREAKEVEN"
                base = f"ROUND_{result}_{funding}"
                old = source.rounds.get(previous.get(i))
                gap = None if previous_round is None else source.clock[i] - source.clock[previous_round]
                if gap is not None and gap > HOUR:
                    gap = previous_gap = None
                    tally["gaming_inactivity_boundaries"] += 1
                observed = {mode: items_for(stake, payout, game, old[1] if old else None, old[2] if old else None,
                                            gap, previous_gap, coefficient, mode) for mode in THRESHOLDS}
                previous_round, previous_gap = i, gap
                tally["eligible_rounds"] += 1
                tally["adjacent_pairs"] += int(old is not None)
                tally["game_changes"] += int(old is not None and old[1] != game)
            elif base := finance_token(source.kind[i], source.amount[i], source.payout[i]):
                observed = {mode: (frozenset(), frozenset()) for mode in THRESHOLDS}
                tally["retained_financial_events"] += 1
                if not local_rounds:
                    tally["financial_only_retained_events"] += 1
                elif i < local_rounds[0]:
                    tally["leading_financial_events"] += 1
                elif i > local_rounds[-1]:
                    tally["trailing_financial_events"] += 1
            else:
                if source.kind[i] in {"DepositWithdraw", "UpdateBonusBalance", "FreeRound"}:
                    value = source.payout[i] if source.kind[i] == "FreeRound" else source.amount[i]
                    status = "missing" if value is None else "zero" if value == 0 else "ambiguous"
                    tally[f"financial_events_{status}_amount"] += 1
                continue
            tally[f"token/{base}"] += 1
            tally["retained_events"] += 1
            for mode, (items, missing) in observed.items():
                fragments = by_mode[mode]
                if not fragments or fragments[-1][0] != segment:
                    fragments.append((segment, []))
                fragments[-1][1].append((base, source.clock[i], i + 2, items, missing))
                tally.update(f"modifier/{mode}/{item}" for item in items)
                tally.update(f"unavailable/{mode}/{item}" for item in missing)
        tally["continuity_segments_with_tokens"] = len(by_mode["primary"])
        tally["financial_only_sessions"] = int(not local_rounds)
        tally["gaming_blocks"] = sum(b["session_id"] == row["session_id"] for b in blocks)
        results[row["session_id"]] = ({mode: [tokens for _, tokens in fragments]
                                       for mode, fragments in by_mode.items()}, tally)
    return results


def job_options(name):
    mode = next(prefix for prefix in ("base", "primary", "sensitivity") if name.startswith(prefix))
    return mode, not name.endswith("contiguous")


def path_positions(fragment, bounded):
    for length in (2, 3, 4):
        for jumps in product((1, 2, 3) if bounded else (1,), repeat=length - 1):
            shape = (0,) + tuple(sum(jumps[:j]) for j in range(1, length))
            for start in range(len(fragment) - shape[-1]):
                indices = tuple(start + offset for offset in shape)
                if not bounded or all(fragment[b][1] - fragment[a][1] <= 1800 * SECOND
                                      for a, b in zip(indices, indices[1:])):
                    yield indices


def reference_scores(fragments, bounded, extended, wanted):
    """Enumerate by hop shape and aggregate disjoint start-position sets."""
    groups = defaultdict(list)
    for pattern in wanted:
        groups[pattern[0]].append(pattern)
    structural, positive, unresolved = Counter(), Counter(), Counter()
    candidates = set()
    for fragment in fragments:
        possible = defaultdict(set)
        hits = defaultdict(set)
        unknown = defaultdict(set)
        for path in path_positions(fragment, bounded):
            tokens = [fragment[index] for index in path]
            base = tuple(token[0] for token in tokens)
            start = path[0]
            possible[len(path)].add(start)
            candidates.add((base, -1, ""))
            if extended:
                candidates.update((base, index, item) for index, token in enumerate(tokens) for item in token[3])
            for pattern in groups.get(base, ()):
                _, index, item = pattern
                if index == -1 or item in tokens[index][3]:
                    hits[pattern].add(start)
                elif MODIFIERS[item] in tokens[index][4]:
                    unknown[pattern].add(start)
        for length, starts in possible.items():
            structural[length] += len(starts)
        for pattern, starts in hits.items():
            positive[pattern] += len(starts)
        for pattern, starts in unknown.items():
            unresolved[pattern] += len(starts - hits[pattern])
    result = {}
    for pattern in wanted:
        n = positive[pattern]
        u = unresolved[pattern]
        s = structural[len(pattern[0])]
        e = s - u
        result[pattern] = (1 if n else 0 if s and not u else None,
                           n if e else None, n / e if e else None, s, e, u)
    return result, candidates


def pattern_of(row):
    return (tuple(row["tokens"]), row["modifier_position"] if row["modifier_position"] is not None else -1,
            row["modifier"] or "")


def category(pattern):
    gameplay = [base.startswith("ROUND_") for base in pattern[0]]
    return "round_only" if all(gameplay) else "mixed_event" if any(gameplay) else "financial_only"


def select(masks, active, portfolio):
    floor = max(10, ceil(active.bit_count() / 20))
    counts = {pattern: (mask & active).bit_count() for pattern, mask in masks.items()}
    ranked = sorted((pattern for pattern, n in counts.items() if n >= floor), key=lambda p: (-counts[p], p))
    if not portfolio:
        return ranked[:100], ranked
    caps = {"round_only": 60, "mixed_event": 30, "financial_only": 10}
    chosen = set()
    for target, cap in caps.items():
        chosen.update([pattern for pattern in ranked if category(pattern) == target][:cap])
    chosen.update([pattern for pattern in ranked if pattern not in chosen][:100 - len(chosen)])
    return [pattern for pattern in ranked if pattern in chosen], ranked


def require_checkpoint(root, name, reference=None, stage=None):
    stage = stage or name
    folder = root / stage
    manifest = read_json(folder / "manifest.json")
    file = folder / "evidence.jsonl.gz"
    pin = manifest["payload_sha256"]
    require((reference is None or pin == reference) and digest(file) == pin
            and manifest["payload_bytes"] == file.stat().st_size, f"{name} verified checkpoint")
    return manifest, file


def verify_prior():
    processed = ROOT / "data/processed"
    total = 0
    for artifact, pinned in LEGACY.items():
        folder = processed / artifact
        manifest = read_json(folder / "provenance.json", pinned)
        for name, fingerprint in manifest["artifacts_sha256"].items():
            checked_bytes(folder / name, fingerprint)
            total += 1
        for filename, fingerprint in manifest["source_code_sha256"].items():
            if Path(filename).name in {"sequential_patterns.py", "f3_v2_tokens.py",
                                       "f3_v2_mining.py", "f3_v2_pilot.py"}:
                checked_bytes(ROOT / "src/gambling_research" / filename, fingerprint)
    stake_dir = RESTRICTED / "game-stake-v1"
    game = read_json(stake_dir / "provenance.json",
                     "6b7d0cd4333466ca45c908833332fc0b6cf68d19af7d511ee9cb085670007f26")
    for filename, fingerprint in game["artifacts_sha256"].items():
        checked_bytes(stake_dir / filename, fingerprint)
    references = {
        "f0-pilot-v1-verified": "a1f942f9327cabbab69e399023f50110ceee3cb9aff192f0de283844ba8a0e64",
        "f1-pilot-v1": "0de6e8ec7743be1889b5b318d5b7399b9e4dce04348fcc506fab0bf9d506efaf",
    }
    for folder, pin in references.items():
        active = (RESTRICTED / folder / ".current").resolve(strict=True)
        manifest = read_json(active / "provenance.json", pin)
        for filename, fingerprint in manifest["artifacts_sha256"].items():
            checked_bytes(active / filename, fingerprint)
    return total


def replay_sample(root, common, selected, accounts, locked, rates, phases):
    sample = {}
    cover = Counter()
    players = {row["player_id"]: row for row in common["players"]}
    by_player = defaultdict(list)
    by_block = defaultdict(list)
    for session in common["sessions"]:
        by_player[session["player_id"]].append(session)
    for block in common["gaming_blocks"]:
        by_block[block["player_id"]].append(block)
    for package, phase in product(("p1", "p2"), ("discovery", "application")):
        eligible = [key for key in selected if accounts[key]["source_package"] == package and phases[key] == phase
                    and players[key]["source_event_count"] <= 6000]
        key = min(eligible, key=lambda key: (
            not any(row["financial_only"] for row in by_player[key]), accounts[key]["currency"] == "EUR",
            abs(players[key]["source_event_count"] - 4000),
            sha256(f"f3-independent-sample:{key}".encode()).digest(),
        ))
        require(locked[key] == "train" and key in selected, "Training-only raw sample guard")
        item = accounts[key]
        base = (ROOT / "data/raw" / package).resolve()
        history = (base / item["relative_path"]).resolve(strict=True)
        require(history.is_relative_to(base / "csv"), "Source history sandbox")
        rows = list(csv.DictReader(io.StringIO(checked_bytes(history, item["source_sha256"]).decode("utf-8-sig"))))
        require(len(rows) == players[key]["source_event_count"] and
                all(row["player_id"] == item["provider_id"] for row in rows), "Trusted raw Training history")
        source = Source.parse(rows, *policy())
        sample[key] = raw_sequences(source, by_player[key], by_block[key], Fraction(rates[item["currency"]]))
        cover["source_events"] += len(rows)
        cover["sessions"] += len(sample[key])
        cover["eligible_rounds"] += len(source.rounds)
        cover[f"{package}.{phase}"] += 1
    for phase in ("discovery", "application"):
        wanted = {session: item for key, sessions in sample.items() if phases[key] == phase
                  for session, item in sessions.items()}
        _, file = require_checkpoint(root, f"tokens-{phase}")
        seen = set()
        with gzip.open(file, "rt", encoding="utf-8") as stream:
            for line in stream:
                key, primary, edits, diagnostics = json.loads(line)
                if key not in wanted:
                    continue
                seen.add(key)
                reference, counts = wanted[key]
                actual = {}
                actual["primary"] = [[(base, ns, position, frozenset(items), frozenset(unknown))
                                      for base, ns, position, items, unknown in segment] for segment in primary]
                actual["sensitivity"] = [tokens.copy() for tokens in actual["primary"]]
                for i, j, items, unknown in edits:
                    token = actual["sensitivity"][i][j]
                    actual["sensitivity"][i][j] = (*token[:3], frozenset(items), frozenset(unknown))
                require(actual == reference, "Independent raw session token order, items, or continuity")
                for field, value in counts.items():
                    require(diagnostics[field] == value, f"Independent token diagnostics {field}")
                cover["retained_events"] += counts["retained_events"]
                cover["token_coverage_fields"] += len(counts)
        require(seen == wanted.keys(), "Raw sample token checkpoint coverage")
    return sample, dict(cover)


def read_candidates(root, frozen, phases, by_stratum, sample):
    jobs, sampled_scores = {}, {}
    count = checks = 0
    target = int(Fraction(4, 5) * 192 + Fraction(1, 2))
    discovery = {key for key, phase in phases.items() if phase == "discovery"}
    strata = defaultdict(list)
    for key in discovery:
        strata[by_stratum[key]].append(key)
    sizes = {key: len(keys) for key, keys in strata.items()}
    # Legacy quota rounds a fixed 4/5 per stratum up to the rounded total.
    lower = {key: size * 4 // 5 for key, size in sizes.items()}
    for key in sorted(sizes, key=lambda k: (lower[k] - Fraction(sizes[k] * 4, 5), k))[:target - sum(lower.values())]:
        lower[key] += 1
    subsets = [{key for stratum, keys in strata.items()
                for key in ranks(f"f3-v2-stability-v1:{i}", keys)[:lower[stratum]]} for i in range(10)]
    for name, pin in frozen["candidate_sha256"].items():
        manifest, file = require_checkpoint(root, name, pin, stage=f"candidates-discovery-{name}")
        limits = manifest["binding"]["limits"]
        telemetry = manifest["resources"]
        require(telemetry["wall_seconds"] <= limits["wall_seconds"] == 600
                and telemetry["peak_rss_kib"] * 1024 <= limits["peak_rss_bytes"] == 2 * 1024**3,
                "Mining resource compliance")
        with gzip.open(file, "rt", encoding="utf-8") as stream:
            header = json.loads(next(stream))
            masks = {(tuple(tokens), offset, item): int(mask, 16)
                     for tokens, offset, item, mask in map(json.loads, stream)}
        eligible = int(header["eligible_mask"], 16)
        require(header["account_keys"] == sorted(discovery) and eligible < (1 << len(discovery)),
                "Discovery-only account evidence")
        require(len(masks) == manifest["observed_candidates"] and
                all(mask and mask & eligible == mask for mask in masks.values()), "Candidate support shape")
        mode, bounded = job_options(name)
        variants = [f"F3-{'A' if mode == 'base' else 'B'}{number}{'-S' if mode == 'sensitivity' else ''}"
                    for number in ((3, 4) if bounded else (1, 2))]
        wanted = set()
        for index, variant in enumerate(variants):
            vocabulary = frozen["vocabularies"][variant]
            analysis = frozen["discovery_analyses"][variant]
            patterns = [pattern_of(item) for item in vocabulary]
            selected, qualified = select(masks, eligible, index == 1)
            require(patterns == selected and len(qualified) == analysis["qualified_candidates"],
                    "Independent discovery ranking, support floor and category portfolio")
            require(dict(Counter(map(category, qualified))) == analysis["qualified_categories"], "Qualified categories")
            for row, pattern in zip(vocabulary, selected, strict=True):
                n = masks[pattern].bit_count()
                require(row["eligible_discovery_accounts"] == eligible.bit_count() and row["support_accounts"] == n
                        and row["support_fraction"] == n / eligible.bit_count()
                        and row["category"] == category(pattern), "Independent vocabulary support and definition")
            inclusion = Counter()
            similarities = []
            for i, keys in enumerate(subsets):
                active = sum(1 << j for j, key in enumerate(header["account_keys"]) if key in keys) & eligible
                subset, _ = select(masks, active, index == 1)
                selected_set, subset = set(selected), set(subset)
                union = selected_set | subset
                similarity = len(selected_set & subset) / len(union) if union else None
                require({"accounts": len(keys), "jaccard_to_full": similarity} ==
                        analysis["stability"]["replicates"][i], "Independent discovery stability replicate")
                inclusion.update(subset)
                if similarity is not None:
                    similarities.append(similarity)
            for row in analysis["stability"]["inclusion_counts"]:
                identity = pattern_of(row)
                require(row["replicates"] == inclusion[identity]
                        and row["inclusion_rate"] == inclusion[identity] / len(subsets)
                        and row["in_full_selection"] == (identity in selected), "Stability inclusion")
            if similarities:
                compare(analysis["stability"]["jaccard"], {"min": min(similarities),
                        "median": float(np.median(similarities)), "max": max(similarities)}, "Stability summary")
            wanted.update(patterns)
        all_scores = {}
        for key, sessions in sample.items():
            found = set()
            for session, (fragments, _) in sessions.items():
                all_scores[session], candidates = reference_scores(
                    fragments["sensitivity" if mode == "sensitivity" else "primary"], bounded, mode != "base", wanted)
                found.update(candidates)
            if key in discovery:
                bit = 1 << header["account_keys"].index(key)
                reference = {pattern for pattern, mask in masks.items() if mask & bit}
                require(found == reference and bool(found) == bool(eligible & bit),
                        "Independent raw candidate support membership")
                checks += len(reference) + 1
        count += len(masks)
        jobs[name] = variants
        sampled_scores.update({variant: all_scores for variant in variants})
    return sampled_scores, {"jobs": len(jobs), "candidate_mask_count": count, "raw_support_memberships": checks,
                            "stability_replicates_per_variant": len(subsets)}


def synthetic():
    from gambling_research.features.f3_session_mining import score_session
    from gambling_research.features.f3_v2_tokens import Token

    token = lambda base, pos, items=(), unknown=(), ns=0: Token(base, ns, pos, items, unknown)
    fragment = (token("ROUND_LOSS_REAL", 2), token("ROUND_LOSS_REAL", 3, unknown=("GAME",)),
                token("ROUND_LOSS_REAL", 4, items=("GAME_SWITCH",), ns=1800 * SECOND),
                token("ROUND_LOSS_REAL", 5, unknown=("PACE_TIE",), ns=1800 * SECOND + 1))
    after_barrier = (token("DEPOSIT", 7, ns=1801 * SECOND), token("WITHDRAWAL", 8, ns=1802 * SECOND))
    candidates = (
        (("ROUND_LOSS_REAL",) * 2, -1, ""),
        (("ROUND_LOSS_REAL",) * 2, 1, "GAME_SWITCH"),
        (("ROUND_LOSS_REAL",) * 2, 1, "PACE_TIE"),
        (("ROUND_LOSS_REAL", "DEPOSIT"), -1, ""),
        (("DEPOSIT", "WITHDRAWAL"), -1, ""),
        (("DEPOSIT",) * 4, -1, ""),
    )
    raw = [[(row.base, row.timestamp_ns, row.source_position, row.items, row.unknown) for row in group]
           for group in (fragment, after_barrier)]
    for bounded in (False, True):
        expected, _ = reference_scores(raw, bounded, True, candidates)
        actual, _ = score_session((fragment, after_barrier), candidates, max_skips=2 if bounded else 0,
                                  max_seconds=1800 if bounded else None, extended=True)
        for pattern, result in zip(candidates, actual, strict=True):
            observed = tuple(getattr(result, attr) for attr in (*STATE, "structural_starts",
                                                              "evaluable_starts", "unresolved_starts"))
            require(observed == expected[pattern], "Synthetic ties, alternatives, structural coverage or barriers")
    require(reference_scores(raw, True, True, candidates)[0][candidates[1]][1] == 2,
            "Synthetic two distinct starts at inclusive elapsed boundary")
    for policy_name, before, at, fx in (("primary", "2.99", "3.00", "1"),
                                        ("sensitivity", "1.24", "1.25", "0.8")):
        for current, expected in ((before, False), (at, True)):
            stake, rate = Fraction(current), Fraction(fx)
            observed, _ = items_for(stake, stake * 10, "b", "a", Fraction("2" if policy_name == "primary" else "1"),
                                    0, None, rate, policy_name)
            require({"WIN_SIGNIFICANT", "GAME_SWITCH", "PACE_TIE"} <= observed and
                    ("STAKE_INCREASE" in observed) == expected and "STAKE_STABLE" not in observed,
                    "Synthetic exact threshold and modifier independence")
    return {"patterns": len(candidates), "matching_policies": 2, "exact_threshold_fixtures": 4}


def arrays(table, vocabulary, fields):
    return {metric: np.column_stack([table[f"{row['id']}_{metric}"].to_numpy(zero_copy_only=False)
                                     for row in vocabulary]).astype(float) for metric in fields}


def equal_numeric(observed, expected, detail):
    require(np.allclose(observed, expected, rtol=1e-12, atol=1e-14, equal_nan=True), detail)


def distribution(values):
    values = np.sort(values[np.isfinite(values)], axis=None)
    out = {"n": len(values)}
    if len(values):
        out["mean"] = float(np.mean(values))
        for key, q in (("min", 0), ("p25", .25), ("median", .5), ("p75", .75), ("p95", .95), ("max", 1)):
            index = (len(values) - 1) * q
            lower = int(index)
            out[key] = float(values[lower] + (index - lower) * (values[ceil(index)] - values[lower]))
    return out


def correlation(values):
    # Center each column first, then recenter each pair on its shared rows.
    present = np.isfinite(values)
    mask = present.astype(float)
    column_count = mask.sum(axis=0)
    means = np.divide(np.nansum(values, axis=0), column_count, where=column_count > 0,
                      out=np.zeros(len(column_count)))
    deviations = np.where(present, values - means, 0)
    sample_size = mask.T @ mask
    sums = deviations.T @ mask
    sum_sq = np.square(deviations).T @ mask
    with np.errstate(divide="ignore", invalid="ignore"):
        adjustment = np.square(sums) / sample_size
        sums_of_squares = sum_sq - adjustment
        covariance = deviations.T @ deviations - sums * sums.T / sample_size
        magnitudes = np.abs(covariance / np.sqrt(sums_of_squares * sums_of_squares.T))
    retained = []
    for i, j in zip(*np.triu(sample_size >= 3, k=1).nonzero(), strict=True):
        threshold = np.finfo(float).eps * 64
        if (sums_of_squares[i, j] <= threshold * sum_sq[i, j]
                or sums_of_squares[j, i] <= threshold * sum_sq[j, i]):
            left, right = values[present[:, i] & present[:, j]][:, [i, j]].T
            if np.ptp(left) == 0 or np.ptp(right) == 0:
                continue
            retained.append(min(1, abs(float(np.corrcoef(left, right)[0, 1]))))
        else:
            retained.append(min(1, magnitudes[i, j]))
    magnitudes = np.array(retained)
    return {"absolute_pearson": distribution(magnitudes),
            "pairs_at_least_0_90": int(np.count_nonzero(magnitudes >= .90)),
            "minimum_shared_rows": 3}


def validate_analytics(analysis, vocabulary, phases, keys, data, coverage, endpoints=None, finance=None):
    checks = 0
    part_type = "states" if endpoints is None else "transitions"
    subtype = "state" if endpoints is None else "transition"
    for phase in ("all", "discovery", "application"):
        active = np.ones(len(keys), dtype=bool) if phase == "all" else np.array([phases[key] == phase for key in keys])
        report = analysis["partitions"][phase][part_type]
        clients = np.asarray(keys)[active]
        require(report["rows"] == active.sum() and report["accounts"] == len(set(clients)), "Analytical partition sizes")
        if endpoints is None:
            available = np.isfinite(data["count"][active]).any(axis=1)
            wagerless = finance[active]
            require(report["sessions_without_scoreable_patterns"] == (~available).sum()
                    and report["financial_only_sessions"] == wagerless.sum()
                    and report["financial_only_scoreable"] == (wagerless & available).sum(), "Financial-only analytics")
            for name, value in coverage.items():
                require(report[f"pattern_{name}_sum"] == value[active].sum()
                        and report[f"financial_only_pattern_{name}_sum"] == value[active][wagerless].sum(),
                        "Opportunity analytics")
        else:
            for metric, mask in endpoints.items():
                counts = np.bincount(mask[active].astype(int).ravel(), minlength=4)
                require(report["endpoint_bit_counts"][metric] == {str(i): int(n) for i, n in enumerate(counts)},
                        "Endpoint opportunity analytics")
        for metric, matrix in data.items():
            x = matrix[active]
            complete = np.isfinite(x)
            cells = report["metrics"][metric]
            columns = [col[np.isfinite(col)] for col in x.T]
            require(cells["available"] == complete.sum() and cells["null"] == (~complete).sum()
                    and cells["zero"] == (x == 0).sum()
                    and cells["all_null_columns"] == sum(not len(c) for c in columns)
                    and cells["constant_columns"] == sum(bool(len(c)) and np.max(c) == np.min(c) for c in columns),
                    "Available, null, zero and constant analytics")
            compare(cells["distribution"], distribution(x), f"{part_type}.{phase}.{metric} distribution")
            compare(cells["correlation"], correlation(x), f"{part_type}.{phase}.{metric} correlation")
            for index, row in enumerate(vocabulary):
                entry = analysis["patterns"][row["id"]][phase][subtype]
                compare(entry[metric], distribution(x[:, index]), "Per-pattern score distribution")
                if metric == "presence":
                    observed = x[:, index]
                    structural = coverage["structural_starts"][active, index] > 0
                    positives = set(clients[observed == 1])
                    unknown = set(clients[structural & np.isnan(observed)]) - positives
                    opportunities = set(clients[structural])
                    require(entry["prevalence"] == {"sessions_confirmed": int((observed == 1).sum()),
                            "sessions_evaluable": int(np.isfinite(observed).sum()),
                            "accounts_confirmed": len(positives), "accounts_with_opportunity": len(opportunities),
                            "accounts_evaluable": len(opportunities - unknown)}, "Published session/account prevalence")
                elif metric in {"appearance", "disappearance"}:
                    require(entry[f"confirmed_{metric}s"] == (x[:, index] == 1).sum(), "Confirmed change analytics")
                checks += 1
    return checks


def verify_family(root, name, pin, common_manifest, common, links, frozen, phases, sampled, frozen_pin):
    family = root / name
    directory = (family / ".current").resolve(strict=True)
    require(directory.parent == family.resolve() / ".generations", "Family generation boundary")
    manifest = read_json(directory / "provenance.json", pin["manifest_sha256"])
    require((directory / "provenance.sha256").read_text().strip() == pin["manifest_sha256"] and
            directory.name == pin["generation"] == manifest["generation_id"] and manifest["family"] == name
            and manifest["family_version"] == "session-patterns-v1", "Family identity")
    require(manifest["common_generation"] == {"id": common_manifest["generation_id"], "sha256": COMMON_SHA}
            and manifest["locked_split_sha256"] == LOCK_SHA and manifest["training_roster_sha256"] == ROSTER_SHA
            and manifest["fx_snapshot_sha256"] == FX_SHA, "Family input binding")
    require(manifest["configuration"] == pin["configuration"], "Family policy binding")
    configuration = manifest["configuration"]
    job = f"{configuration['token_policy']}-{configuration['matching']}"
    require(manifest["fitted_artifact_dependencies"]["discovery_candidate_support"] == frozen["candidate_sha256"][job]
            and manifest["fitted_artifact_dependencies"]["frozen_vocabularies"] == frozen_pin
            and manifest["fitted_artifact_dependencies"]["internal_partition"] == digest(root / "internal_split.json"),
            "Frozen artifact binding")
    for filename, pin_value in manifest["source_fingerprints"].items():
        checked_bytes(ROOT / filename, pin_value)
    for filename, fingerprint in manifest["artifacts_sha256"].items():
        checked_bytes(directory / filename, fingerprint)
    require(all((directory / filename).stat().st_size == size for filename, size in pin["artifact_bytes"].items()),
            "Artifact byte inventory")
    vocab = read_json(directory / "vocabulary.json")
    analysis = read_json(directory / "analysis.json")
    dictionary = read_json(directory / "feature_dictionary.json")
    require(vocab == frozen["vocabularies"][name], "Published vocabulary differs from freeze")
    for key, value in frozen["discovery_analyses"][name].items():
        require(analysis[key] == value, "Published discovery analytics differ from freeze")
    require(analysis["partitions"] == pin["partitions"], "Comparative evidence alignment")
    for role, index in (("states", ("session_id", common["sessions"])),
                        ("state_coverage", ("session_id", common["sessions"])),
                        ("transitions", ("transition_id", links)), ("transition_coverage", ("transition_id", links))):
        table = verified_table(directory, role, manifest)
        key, expected = index
        fields = ["player_id", key]
        require(table.select(fields).to_pylist() == [{column: row[column] for column in fields} for row in expected],
                f"{role} exact common key alignment")
        require(table.num_rows == manifest["row_counts"][role] == len(expected), "Row count")
        schema = dictionary["tables"][role]
        require(schema["primary_key"] == fields and [f["name"] for f in schema["fields"]] == table.column_names
                and all(str(column.type) == declaration["physical_type"] and column.nullable == declaration["nullable"]
                        for column, declaration in zip(table.schema, schema["fields"], strict=True)),
                f"{role} dictionary/type coverage")
        if role in {"states", "transitions"}:
            metrics = STATE if role == "states" else TRANSITION
            require(table.num_columns == len(vocab) * len(metrics) + 2, "Intrinsic feature width")
            expected_features = {f"{row['id']}_{metric}": row for row in vocab for metric in metrics}
            for field in schema["fields"][2:]:
                row = expected_features.pop(field["name"])
                require(field["role"] == "predictor" and field["pattern_id"] == row["id"]
                        and field["tokens"] == row["tokens"] and field["modifier"] == row["modifier"]
                        and field["modifier_position"] == row["modifier_position"] and field["null_rule"]
                        and field["zero_rule"], "Exact motif dictionary binding")
            require(not expected_features, "Feature membership")
        if role == "states":
            state = table
        elif role == "transitions":
            transition = table
        elif role == "state_coverage":
            coverage = table
        else:
            transition_coverage = table
    state_value = arrays(state, vocab, STATE)
    transition_value = arrays(transition, vocab, TRANSITION)
    coverage_value = arrays(coverage, vocab, ("structural_starts", "evaluable_starts", "unresolved_starts",
                                             "count_is_lower_bound"))
    ends = arrays(transition_coverage, vocab, ("presence_endpoints", "count_endpoints", "frequency_endpoints",
                                               "count_lower_bound_endpoints", "origin_unresolved_starts",
                                               "destination_unresolved_starts"))
    counts = state_value["count"]
    frequency = state_value["frequency"]
    structural, evaluable, unknown = (coverage_value[key] for key in ("structural_starts", "evaluable_starts",
                                                                    "unresolved_starts"))
    require(np.all((evaluable >= 0) & (unknown >= 0) & (structural == evaluable + unknown))
            and np.all(np.isnan(counts) == (evaluable == 0)), "Full state coverage and unavailable denominator")
    require(np.all(np.isnan(counts) | ((counts >= 0) & (counts <= evaluable))), "Occurrence counts within opportunities")
    with np.errstate(invalid="ignore", divide="ignore"):
        equal_numeric(frequency, counts / evaluable, "Full state denominator identity")
    presence = np.where(counts > 0, 1, np.where((unknown == 0) & (structural > 0), 0, np.nan))
    equal_numeric(state_value["presence"], presence, "Full state presence semantics")
    lower_bound = (unknown > 0) & np.isfinite(counts)
    equal_numeric(coverage_value["count_is_lower_bound"], lower_bound, "Full count lower-bound semantics")
    rows = {value: i for i, value in enumerate(state["session_id"].to_pylist())}
    origin = np.array([rows[link["from_session_id"]] for link in links])
    destination = np.array([rows[link["to_session_id"]] for link in links])
    equal_numeric(ends["origin_unresolved_starts"], unknown[origin], "Origin unresolved starts")
    equal_numeric(ends["destination_unresolved_starts"], unknown[destination], "Destination unresolved starts")
    equal_numeric(ends["count_lower_bound_endpoints"], lower_bound[origin].astype(int) + 2 * lower_bound[destination],
                  "Endpoint count lower-bound semantics")
    for key, values in state_value.items():
        left, right = values[origin], values[destination]
        left_available, right_available = np.isfinite(left), np.isfinite(right)
        equal_numeric(ends[f"{key}_endpoints"], left_available.astype(int) + 2 * right_available,
                      "Full endpoint masks")
        if key == "presence":
            use = left_available & right_available
            equal_numeric(transition_value["appearance"], np.where(use, (left == 0) & (right == 1), np.nan),
                          "Full appearance semantics")
            equal_numeric(transition_value["disappearance"], np.where(use, (left == 1) & (right == 0), np.nan),
                          "Full disappearance semantics")
        else:
            equal_numeric(transition_value[f"{key}_change"], right - left, "Full signed transition identity")
    for key, independently_replayed in sampled.items():
        row_index = rows[key]
        for column, motif in enumerate(vocab):
            target = independently_replayed[pattern_of(motif)]
            actual = (state_value["presence"][row_index, column], state_value["count"][row_index, column],
                      frequency[row_index, column], structural[row_index, column], evaluable[row_index, column],
                      unknown[row_index, column])
            for observed, expected in zip(actual, target, strict=True):
                require(np.isnan(observed) if expected is None else isclose(observed, expected, rel_tol=1e-12),
                        "Independent raw frozen score and coverage")
    state_coverage = {key: value for key, value in coverage_value.items() if key != "count_is_lower_bound"}
    check_count = validate_analytics(analysis, vocab, phases, state["player_id"].to_pylist(), state_value,
                                     state_coverage, finance=np.array(coverage["financial_only"].to_pylist()))
    check_count += validate_analytics(
        analysis, vocab, phases, transition["player_id"].to_pylist(), transition_value, {},
        endpoints={key.removesuffix("_endpoints"): value for key, value in ends.items() if key.endswith("_endpoints")})
    return {"published_key_rows": 2 * (state.num_rows + transition.num_rows),
            "authenticated_payloads": len(manifest["artifacts_sha256"]),
            "raw_score_and_coverage_cells": len(sampled) * len(vocab) * 6,
            "published_predictor_cells_checked": state.num_rows * len(vocab) * 3 + transition.num_rows * len(vocab) * 4,
            "per_pattern_analytical_distributions": check_count}


def verify_overlaps(reported, frozen):
    vocab = {name: set(map(pattern_of, rows)) for name, rows in frozen["vocabularies"].items()}
    by_pair = {frozenset((row["left"], row["right"])): row for row in reported}
    require(len(reported) == len(by_pair) == 66, "All pairwise vocabulary comparisons")
    for left, right in combinations(vocab, 2):
        combined, shared = len(vocab[left] | vocab[right]), len(vocab[left] & vocab[right])
        row = by_pair[frozenset((left, right))]
        require(row["intersection"] == shared and row["union"] == combined and
                row["jaccard"] == (shared / combined if combined else None), "Independent vocabulary overlaps")


def published_token_totals(root, common, phases):
    owner = {row["session_id"]: row["player_id"] for row in common["sessions"]}
    summaries = {"all": Counter()}
    outside = {}
    by_funding = defaultdict(set)
    by_funding_sessions = defaultdict(set)
    for phase in ("discovery", "application"):
        publication, file = require_checkpoint(root, f"tokens-{phase}")
        sessions = [key for key in owner if phases[owner[key]] == phase]
        phase_counts = Counter()
        actual = []
        with gzip.open(file, "rt", encoding="utf-8") as stream:
            for line in stream:
                key, primary, edits, diagnostic = json.loads(line)
                actual.append(key)
                require(len(primary) == diagnostic["continuity_segments_with_tokens"] and
                        sum(map(len, primary)) == diagnostic["retained_events"], "Token cache diagnostic width")
                bases = Counter(token[0] for fragment in primary for token in fragment)
                require(all(diagnostic[f"token/{base}"] == n for base, n in bases.items()), "Token category diagnostics")
                require(all(i >= 0 and j >= 0 and i < len(primary) and j < len(primary[i])
                            for i, j, _, _ in edits), "Sensitivity keeps frozen event positions")
                for funding in ("all", "REAL", "BONUS", "MIXED"):
                    suffix = f"/{funding}" if funding != "all" else ""
                    if diagnostic[f"game_changes{suffix}"]:
                        by_funding[funding].add(owner[key])
                        by_funding_sessions[funding].add(key)
                phase_counts.update(diagnostic)
        require(actual == sessions and publication["sessions"] == len(sessions), "Exact token cache keys by partition")
        require(publication["eligible_rounds"] == phase_counts["eligible_rounds"],
                "Total retained eligible rounds by partition")
        summaries[phase] = phase_counts
        summaries["all"].update(phase_counts)
        outside[phase] = publication["outside_envelope_finance"]
    return summaries, outside, by_funding, by_funding_sessions


def check_game_aggregate(report, total, accounts, sessions, reference):
    absolute = total["all"]
    for name, values in report.items():
        key = "all" if name == "overall" else name
        suffix = "" if name == "overall" else f"/{name}"
        scope = reference["overall_counts"] if name == "overall" else reference["funding"][name]
        result = {"adjacent_pairs": absolute[f"adjacent_pairs{suffix}"],
                  "game_changes": absolute[f"game_changes{suffix}"],
                  "affected_accounts": len(accounts[key]), "affected_sessions": len(sessions[key])}
        require(all(values[field] == n == scope[field] for field, n in result.items()), "Game reconciliation")
        if name != "overall":
            for mode in THRESHOLDS:
                for direction in ("increase", "decrease"):
                    require(values["qualifying"][mode][direction] ==
                            absolute[f"cross_game/{mode}/qualifying_{direction}{suffix}"],
                            "Game threshold aggregate")


def run(root):
    synthetic_result = synthetic()
    common, selected, accounts, locked, rates, reference, f2_artifacts = verify_preconditions()
    legacy = verify_prior()
    common_dir = (COMMON / ".current").resolve(strict=True)
    common_manifest = read_json(common_dir / "provenance.json", COMMON_SHA)
    common["session_links"] = verified_table(common_dir, "session_links", common_manifest).to_pylist()
    links = [link for link in common["session_links"] if link["structurally_eligible"]]
    rows, strata = independent_split(selected, accounts)
    partition = read_json(root / "internal_split.json")
    require(partition["rows"] == rows and partition["training_roster_sha256"] == ROSTER_SHA, "Independent internal split")
    phases = {row["player_id"]: row["f3_partition"] for row in rows}
    require(Counter(phases.values()) == {"discovery": 192, "application": 48}, "Exact discovery/application separation")
    frozen_file = root / "frozen_vocabularies.json"
    freeze = read_json(frozen_file)
    sample, replay = replay_sample(root, common, selected, accounts, locked, rates, phases)
    sampled_scores, mining = read_candidates(root, freeze, phases, strata, sample)
    profile = read_json(root / "resource_profile.json")
    for job, telemetry in profile["jobs"].items():
        require_checkpoint(root, f"candidates-profile-{job}", telemetry["payload_sha256"])
        resources = telemetry["resources"]
        require(resources["wall_seconds"] <= 600 and resources["peak_rss_kib"] * 1024 <= 2 * 1024**3,
                "Profile resource compliance")
    require_checkpoint(root, "tokens-profile", profile["tokens"]["payload_sha256"])
    summary_path = root / "comparative_analysis.json"
    if not summary_path.exists():
        return {"status": "prepublication_pass", "synthetic": synthetic_result, "raw_sample": replay,
                "discovery_mining": mining, "legacy_f3_payloads": legacy, "f2_payloads": f2_artifacts}
    analysis = read_json(summary_path)
    require(analysis["internal_split"]["sha256"] == digest(root / "internal_split.json") and
            analysis["frozen_vocabularies_sha256"] == digest(frozen_file), "Comparison fingerprint linkage")
    require(set(analysis["representations"]) == set(freeze["vocabularies"]) and len(sampled_scores) == 12,
            "All 12 independent variants published")
    verify_overlaps(analysis["all_pairwise_vocabulary_overlaps"], freeze)
    token_totals, outside_finance, switch_accounts, switch_sessions = published_token_totals(root, common, phases)
    check_game_aggregate(analysis["game_stake_reconciliation"], token_totals, switch_accounts, switch_sessions, reference)
    matrix = {}
    for name, pin in analysis["representations"].items():
        matrix[name] = verify_family(root, name, pin, common_manifest, common, links, freeze, phases,
                                     sampled_scores[name], digest(frozen_file))
        report = read_json(root / name / ".current/analysis.json")
        diagnostics = {partition: {field: count for field, count in tally.items()
                                   if pin["configuration"]["token_policy"] != "base"
                                   or not field.startswith(("modifier/", "unavailable/"))}
                       for partition, tally in token_totals.items()}
        require(report["tokenization"] == diagnostics and report["outside_envelope_finance"] == outside_finance,
                "All source token/missingness and financial edge analytics by partition")
    return {"status": "pass", "synthetic": synthetic_result, "raw_sample": replay, "discovery_mining": mining,
            "legacy_f3_payloads": legacy, "f2_payloads": f2_artifacts, "variant_checks": matrix,
            "all_variant_pair_overlaps": 66, "aggregate_token_fields_checked": len(token_totals["all"]),
            "pairwise_correlation_summaries_checked": 12 * 3 * 7,
            "comparative_analysis_sha256": digest(summary_path),
            "oracle_sha256": digest(Path(__file__).resolve()),
            "scope": "Four deterministic locked Training histories and all twelve published variant tables",
            "limitations": ["The raw replay samples discovery and application without repeating the full pilot.",
                            "AUD-01, AUD-02 and AUD-11 remain open."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=RESTRICTED / "f3-session-v1")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.root)
    content = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
    args.out.write_text(content, encoding="utf-8")
    print(result["status"])


if __name__ == "__main__":
    main()
