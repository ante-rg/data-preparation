"""Independent replay for the four bounded session F4 variants."""

import argparse
import ast
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import itertools
import json
from math import asinh, exp, expm1, isclose, isfinite, log, log1p, pi, sinh, sqrt
from pathlib import Path
from statistics import mean, median, stdev

import numpy as np

from audit.f0_session_oracle import COMMON, COMMON_SHA, FX_SHA, LOCK_SHA, RESTRICTED, ROOT, ROSTER_SHA
from audit.f0_session_oracle import checked_bytes, read_json, require, verified_table
from audit.f3_session_oracle import independent_split, verify_prior
from audit.game_stake_oracle import raw_blocks, verify_preconditions


SEEDS = [47, 103, 211, 389, 701]
F3_SPLIT_SHA = "ad4476dd00129c6025da9f794d23fdc63157ae62e5401f37bbc80ece862c8bec"
LEGACY_F4_SHA = "8f6405babcedd5b586aec2d36a4d5c6507fda4ac0f4a45ea3227e276417be190"
VARIANTS = {"F4-A1": ("A", "native"), "F4-A2": ("A", "eur"),
            "F4-B1": ("B", "native"), "F4-B2": ("B", "eur")}
FUNDING = ("REAL", "BONUS", "MIXED")
FAMILIES = ("hmm", "gmm")
METRICS = ("eligible_rounds", "source_blocks", "compatible_pairs", "game_switches", "game_boundaries",
           "policy_fragments", "valid_fragments", "missing_emission_boundaries", "unsupported_currency_rounds",
           "unusable_fx_rounds", "unscorable_rounds", "warmup_rounds", "short_fragment_rounds",
           "short_fragments", "modeled_rounds", "sequences")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def canonical(data):
    return (json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def identity_hash(data):
    return sha256(canonical(data)).hexdigest()


def close(actual, expected, label):
    if expected is None:
        require(actual is None, label)
    else:
        require(actual is not None and isclose(actual, expected, rel_tol=2e-8, abs_tol=2e-9), label)


def frozen_params(model, kind):
    require(model["kind"] == kind, "Model family identity")
    means, var, weights = map(np.asarray, (model["means"], model["variances"], model["initial"]))
    require(means.shape == var.shape == (len(weights), 3) and np.isfinite(means).all()
            and np.isfinite(var).all() and (var >= 1e-6).all(), "Diagonal floor and finite parameters")
    require((weights >= 0).all() and abs(weights.sum() - 1) < 1e-12, "Initial/mixture normalization")
    require(list(zip(map(tuple, means), map(tuple, var))) ==
            sorted(zip(map(tuple, means), map(tuple, var))), "Canonical state ordering")
    if kind == "hmm":
        transition = np.array(model["transition"])
        require(transition.shape == (len(weights), len(weights)) and (transition >= 0).all()
                and np.allclose(transition.sum(axis=1), 1, atol=1e-12, rtol=0), "HMM transition normalization")
    else:
        require(model["transition"] is None, "GMM independent mixture")
    return len(weights)


def infer(params, values):
    """Direct log-domain forward, backward and max-product recursion."""
    k = len(params["initial"])
    means = np.array(params["means"])
    variance = np.array(params["variances"])
    z = values[:, None, :] - means
    density = -0.5 * np.sum(z*z / variance + np.log(variance * (2 * pi)), axis=2)
    with np.errstate(divide="ignore"):
        weights = np.log(params["initial"])
        transition = None if params["transition"] is None else np.log(params["transition"])
    if transition is None:
        joint = density + weights
        scores = np.logaddexp.reduce(joint, axis=1)
        posterior = np.exp(joint - scores[:, None])
        return scores, posterior, np.argmax(joint, axis=1)
    n = len(values)
    forward = np.empty((n, k))
    backward = np.zeros((n, k))
    backtrace = np.zeros((n, k), int)
    forward[0] = best = density[0] + weights
    for t in range(1, n):
        forward[t] = density[t] + np.logaddexp.reduce(forward[t-1, :, None] + transition, axis=0)
        candidates = best[:, None] + transition
        backtrace[t] = k - 1 - np.argmax(candidates[::-1], axis=0)
        best = density[t] + candidates.max(axis=0)
    for t in range(n-2, -1, -1):
        backward[t] = np.logaddexp.reduce(transition + density[t+1] + backward[t+1], axis=1)
    prefix = np.logaddexp.reduce(forward, axis=1)
    smooth = np.exp(forward + backward - prefix[-1])
    decoded = np.zeros(n, int)
    decoded[-1] = np.argmax(best)
    for t in range(n-2, -1, -1):
        decoded[t] = backtrace[t+1, decoded[t+1]]
    return np.diff(prefix, prepend=0.), smooth, decoded


def fragment_identity(key, session, block, funding, positions):
    return [key, session, block, funding, positions[0], positions[-1], len(positions),
            sha256(np.asarray(positions, dtype="<i8")).hexdigest()]


def independent_sampling(available, limit=200_000):
    """Select source sequences in hashed account passes using published identity tuples."""
    def rank(category, identity):
        return sha256(json.dumps(["f4-fit-whole-sequence-v1", category, identity],
                                 separators=(",", ":")).encode()).digest()

    pending = defaultdict(list)
    for index, identity in enumerate(available):
        player, _, _, funding, first, last, *_ = identity
        token = [player, funding, first, last]
        pending[player].append((rank("sequence", token), token, index))
    ordered_accounts = sorted(pending, key=lambda account: (rank("account", account), account))
    for player in ordered_accounts:
        pending[player].sort(reverse=True)
    retained = set()
    while ordered_accounts and limit:
        remaining = []
        for player in ordered_accounts:
            choices = pending[player]
            while choices and available[choices[-1][2]][6] > limit:
                choices.pop()
            if choices:
                _, _, index = choices.pop()
                retained.add(index)
                limit -= available[index][6]
            if choices:
                remaining.append(player)
        ordered_accounts = remaining
    return [identity for index, identity in enumerate(available) if index in retained]


def independent_folds(rows):
    strata = defaultdict(list)
    for row in rows:
        if row["f3_partition"] == "discovery":
            strata[row["package"], row["size_band"]].append(row["player_id"])
    groups = [[], [], []]
    for index, account in enumerate(itertools.chain.from_iterable(
        sorted(keys, key=lambda key: (sha256(f"f4-discovery-fold-v1:{key}".encode()).digest(), key))
        for _, keys in sorted(strata.items())
    )):
        groups[index % 3].append(account)
    return groups


def synthetic():
    from gambling_research.features import f4_models
    from gambling_research.features.f4_data import ANNOTATION_FIELDS, Batch, _empty_counts
    from gambling_research.features.f4_session_analysis import compare_conditionals, predictive_log_increments
    from gambling_research.features.f4_session_data import (
        SessionAccount, SessionBlock, SessionSequence, build_batch, fit_references,
    )
    from gambling_research.features.f4_session_fit import prepare_fit

    model = {"kind": "hmm", "initial": [.73, .27], "transition": [[.87, .13], [.30, .70]],
             "means": [[0., 0., 0.], [1.3, -0.6, 0.4]], "variances": [[1., .8, .9], [.6, .9, .75]]}
    gmm = model | {"kind": "gmm", "transition": None}
    data = np.array([(0., 0., 0.), (1., -.4, .2), (1.4, -.7, .4), (0., .1, 0.), (.2, 0., .15),
                     (.35, -.1, 0.), (1.3, -.6, .5)])
    compare = []
    for params in (model, gmm):
        expectation = []
        for fragment in (data[:4], data[4:]):
            density = lambda value, s: exp(-sum((x - u)**2 / v for x, u, v in
                zip(value, params["means"][s], params["variances"][s], strict=True))/2) / sqrt(
                    (2*pi)**3 * np.prod(params["variances"][s]))
            mass = []
            for states in itertools.product(range(2), repeat=len(fragment)):
                likelihood = params["initial"][states[0]] * density(fragment[0], states[0])
                for t in range(1, len(fragment)):
                    probability = params["initial"][states[t]] if params["transition"] is None else (
                        params["transition"][states[t-1]][states[t]])
                    likelihood *= probability * density(fragment[t], states[t])
                mass.append((states, likelihood))
            z = sum(weight for _, weight in mass)
            posterior = [[sum(weight for states, weight in mass if states[t] == s) / z for s in range(2)]
                         for t in range(len(fragment))]
            decoded = max(mass, key=lambda pair: pair[1])[0]
            expectation.append((log(z), posterior, decoded))
            scores, smooth, path = infer(params, fragment)
            close(float(scores.sum()), log(z), "Independent dynamic program vs path enumeration")
            np.testing.assert_allclose(smooth, posterior, rtol=1e-12, atol=1e-12)
            require(path.tolist() == list(decoded), "Independent decode vs path enumeration")
        instance = f4_models.FrozenModel.from_dict(params)
        out = f4_models.score_model(instance, data, (4, 3))
        np.testing.assert_allclose(out.sequence_log_likelihoods, [row[0] for row in expectation], atol=1e-10)
        np.testing.assert_allclose(out.posterior, np.vstack([row[1] for row in expectation]), atol=1e-10)
        require(out.states.tolist() == [s for row in expectation for s in row[2]], "Production decode")
        batch = Batch(tuple(SessionSequence("sample", "REAL", x, np.arange(len(x)), np.arange(len(x)),
                                            np.arange(len(x)), np.empty((len(x), 0)), "session", "block")
                            for x in (data[:4], data[4:])), {})
        actual = predictive_log_increments(instance, batch)
        expected = np.concatenate([infer(params, x)[0] for x in (data[:4], data[4:])])
        np.testing.assert_allclose(actual, expected, atol=1e-10)
        compare.append(len(data))
    from types import SimpleNamespace
    fits = [SimpleNamespace(key=f"fit-{i}", currency="USD" if i < 5 else "PLN",
                            positive_stake_median=Decimal(i + 1), eur_positive_stake_median=Decimal(i + 1)/2)
            for i in range(9)]
    holdout = SimpleNamespace(key="not-fit", currency="PLN", positive_stake_median=Decimal(10**8),
                              eur_positive_stake_median=Decimal(10**8))
    require(fit_references(fits, "native") == {"USD": Decimal(3)}
            and fit_references(fits, "eur") == {"EUR": Decimal("2.5")}
            and fit_references(fits + [holdout], "native") == {"USD": Decimal(3), "PLN": Decimal(8)}
            and fit_references(fits + [holdout], "eur") == {"EUR": Decimal("2.75")},
            "Fit-only currency support and independent pooled reference")

    def sequence(values, records):
        positions = np.array(records)
        return SessionSequence("fit-0", "REAL", np.asarray(values), positions, positions, positions,
                               np.zeros((len(positions), len(ANNOTATION_FIELDS)), dtype=int), "session", "block")

    calibration = np.array([[0, 4, 7], [1, 4, 5], [2, 4, 3], [3, 4, 1], [4, 4, -1],
                            [5, 4, -3], [6, 4, -5], [7, 4, -7], [8, 4, -9]], dtype=float)
    by_funding = {key: _empty_counts() for key in FUNDING}
    by_funding["REAL"].update(eligible_rounds=10, source_blocks=1, warmup_rounds=1, modeled_rounds=9, sequences=1)
    fit_batch = Batch((sequence(calibration, range(9)),),
                      {"fit-0": {"currency": "USD", "by_funding": by_funding, **by_funding["REAL"]}})
    prepared = prepare_fit(fit_batch, fits[:1], {"USD": Decimal(3)}, policy="A", monetary="native")
    # With nine rows, quartiles select sorted indices 2, 4 and 6 exactly.
    np.testing.assert_array_equal(prepared.scaler.center, [4, 4, -1])
    np.testing.assert_array_equal(prepared.scaler.scale, [4, 1, 8])
    np.testing.assert_array_equal(prepared.scaler.zero_iqr, [False, True, False])
    np.testing.assert_array_equal(prepared.train.X, (calibration - [4, 4, -1]) / [4, 1, 8])

    instance = tuple(f4_models.FrozenModel.from_dict(params) for params in (model, gmm))
    a = Batch((sequence(data, range(7)),), {})
    b = Batch((sequence(data[:4], range(4)), sequence(data[5:], range(5, 7))), {})
    selected = [0, 1, 2, 3, 5, 6]
    expected_a = (infer(model, data)[0] - infer(gmm, data)[0])[selected]
    expected_b = np.concatenate([infer(model, values)[0] - infer(gmm, values)[0]
                                 for values in (data[:4], data[5:])])
    matched = compare_conditionals((a, *instance), (b, *instance), left_label="A", right_label="B")
    require(matched["modeled_rounds"] == 6 and matched["accounts"] == 1,
            "Exact source identities matched across models with distinct resets")
    close(matched["account_mean_gains"]["A"], float(expected_a.mean()), "Preserve A's authentic prior history")
    close(matched["account_mean_gains"]["B"], float(expected_b.mean()), "Preserve B's real reset before last fragment")

    records = np.arange(23)
    seconds = records.copy()
    seconds[5] = seconds[4]
    stakes = [Decimal(2)] * 23
    stakes[3] = Decimal(0)
    net = [Decimal(-1)] * 23
    net[3], net[9], net[11] = Decimal(0), None, Decimal("1e900")
    block = SessionBlock("session", "block", "REAL", records, records + 2, seconds * 10**9,
                         np.diff(seconds, prepend=0), (7, 14), np.zeros((23, len(ANNOTATION_FIELDS)), int),
                         tuple(stakes), tuple(net), tuple(stakes), tuple(net), ("converted",) * 23)
    account = SessionAccount("u", "EUR", ("p1", 0), 23, 23, Decimal(2), Decimal(2), "converted",
                             ("session",), (block,))
    for policy, runs, warmup, short in (
        ("A", [list(range(1, 9)), list(range(13, 23))], 3, 0),
        ("B", [list(range(1, 7)), list(range(15, 23))], 5, 2),
    ):
        batch, cover = build_batch([account], {"EUR": Decimal(2)}, policy=policy, monetary="native")
        require([frag.round_positions.tolist() for frag in batch.sequences] == runs,
                "Independently calculated return-to-game fragments and missing resets")
        diag = cover["session"]
        require((diag["warmup_rounds"], diag["short_fragment_rounds"], diag["unscorable_rounds"]) == (warmup, short, 2),
                "Warm-up, short and invalid emissions reconcile separately")
        np.testing.assert_array_equal(batch.sequences[0].X[2, :2], [0, 0])
        require(batch.sequences[0].X[4, 2] == 0, "Timestamp tie is observed zero elapsed time")
    return {"enumerated_fragments": 4, "scored_round_cases": sum(compare), "fit_only_reference_checks": 4,
            "robust_scaled_cells": calibration.size, "matched_source_round_cases": len(selected),
            "synthetic_segmented_topologies": 2}


def pick_sample(common, selected, accounts, phases):
    players = {row["player_id"]: row for row in common["players"]}
    selected_samples = []
    for package, phase in itertools.product(("p1", "p2"), ("discovery", "application")):
        candidates = [key for key in selected if accounts[key]["source_package"] == package and phases[key] == phase
                      and 1_000 <= players[key]["source_event_count"] <= 6_000]
        selected_samples.append(min(candidates, key=lambda key: (
            accounts[key]["currency"] == "EUR", sha256(f"f4-session-audit-sample:{key}".encode()).digest()
        )))
    return selected_samples


def independent_emissions(key, currency, blocks, sessions, rates, references, policy, monetary):
    available, qualities = defaultdict(list), {s["session_id"]: Counter(dict.fromkeys(METRICS, 0)) for s in sessions}
    rate = Fraction(1) if monetary == "native" else Fraction(rates[currency]) if currency in rates else None
    reference = references.get(currency if monetary == "native" else "EUR")
    source_positions = defaultdict(list)
    features = Counter()
    for block, rounds in blocks:
        session_id = block["session_id"]
        source_positions[session_id].extend((position, ns) for position, _, ns, *_ in rounds)
        counts = qualities[session_id]
        counts["eligible_rounds"] += len(rounds)
        counts["source_blocks"] += 1
        counts["compatible_pairs"] += len(rounds) - 1
        switches = [index for index in range(1, len(rounds)) if rounds[index][3] != rounds[index-1][3]]
        starts = [0, *(switches if policy == "B" else [])]
        counts["game_switches"] += len(switches)
        counts["game_boundaries"] += len(starts) - 1
        counts["policy_fragments"] += len(starts)
        if rate is None:
            counts["unusable_fx_rounds"] += len(rounds)
            continue
        if reference is None:
            counts["unsupported_currency_rounds"] += len(rounds)
            continue
        scale = rate / Fraction(reference)
        for start, stop in itertools.pairwise([*starts, len(rounds)]):
            counts["warmup_rounds"] += 1
            counts["valid_fragments"] += 1
            n = stop - start - 1
            if n < 5:
                counts["short_fragments"] += 1
                counts["short_fragment_rounds"] += n
                continue
            counts["modeled_rounds"] += n
            counts["sequences"] += 1
            emissions, positions, times = [], [], []
            for offset in range(start + 1, stop):
                position, _, ns, _, stake, payout = rounds[offset]
                gap = ns - rounds[offset-1][2]
                emissions.append([log1p(float(scale * stake)), asinh(float(scale * (payout - stake))),
                                  log1p(gap / 1e9)])
                positions.append(position + 2)
                times.append(ns)
                features["timestamp_ties"] += gap == 0
                features["zero_stakes"] += stake == 0
                features["net_losses"] += payout < stake
                features["zero_net_results"] += payout == stake
                features["net_wins"] += payout > stake
            sid = fragment_identity(key, session_id, block["block_id"], block["funding_source"], positions)
            available[session_id].append((sid, np.asarray(emissions), positions, times))
    return available, qualities, source_positions, features


def inspect_production_sample(common, selected, accounts, locked, rates, phases, preflight):
    """Compare exact raw reconstruction against the adapter on bounded sample histories."""
    from gambling_research.config import ValidationConfig
    from gambling_research.eda.config import EDAConfig
    from gambling_research.features.extraction import prepare_history
    from gambling_research.features.f4_session_data import prepare_account, build_batch
    from gambling_research.features.fixed_fx import FixedFXSnapshot
    from gambling_research.loader import load_file

    fx = FixedFXSnapshot.load(ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml")
    validation = ValidationConfig.load(ROOT / "config/validation_v4.toml")
    eda = EDAConfig.load(ROOT / "config/eda_v4.toml")
    sample, per_variant = {}, {}
    replay = Counter()
    blocks_by_key, sessions_by_key = defaultdict(list), defaultdict(list)
    for block in common["gaming_blocks"]:
        blocks_by_key[block["player_id"]].append(block)
    for session in common["sessions"]:
        sessions_by_key[session["player_id"]].append(session)
    for key in pick_sample(common, selected, accounts, phases):
        info = accounts[key]
        blocks, count = raw_blocks(common, info, key, locked)
        replay["accounts"] += 1
        replay["source_events"] += count
        replay["eligible_rounds"] += sum(len(rounds) for _, rounds in blocks)
        replay["source_blocks"] += len(blocks)
        replay["sessions"] += len(sessions_by_key[key])
        source = load_file(ROOT / "data/raw" / info["source_package"] / info["relative_path"])
        view = prepare_history(source, info["provider_id"], info["currency"], validation, eda)
        adapter = prepare_account(view, key, ("audit", 0), sessions_by_key[key], blocks_by_key[key], fx)
        sample[key] = (info["currency"], blocks, sessions_by_key[key])
        stake_values = [row[4] for _, rounds in blocks for row in rounds if row[4] > 0]
        if stake_values:
            require(Fraction(adapter.positive_stake_median) == median(stake_values)
                    and Fraction(adapter.eur_positive_stake_median) == median(stake_values) * Fraction(rates[info["currency"]]),
                    "Exact per-account positive stake medians in both monetary policies")
        for variant, (policy, monetary) in VARIANTS.items():
            result = per_variant.setdefault(variant, {"sessions": {}, "counts": Counter()})
            record = preflight["partitions"]["final"][f"{policy}-natural-{monetary}"]
            refs = {currency: Decimal(value) for currency, value in record["supported_references"].items()}
            independent, diagnostics, positions, cases = independent_emissions(
                key, info["currency"], blocks, sessions_by_key[key], rates, refs, policy, monetary,
            )
            batch, cover = build_batch([adapter], refs, policy=policy, monetary=monetary)
            actual = defaultdict(list)
            for sequence in batch.sequences:
                identity = fragment_identity(key, sequence.session_id, sequence.block_id, sequence.funding,
                                             sequence.source_positions)
                actual[sequence.session_id].append((identity, sequence.X, sequence.source_positions, sequence.time_ns))
            require(actual.keys() == independent.keys() and cover.keys() == diagnostics.keys(),
                    "Independent sessions/emission availability")
            for sid, rows in independent.items():
                require(len(actual[sid]) == len(rows), "Independent modeled fragment count")
                for (ai, av, ap, at), (xi, xv, xp, xt) in zip(actual[sid], rows, strict=True):
                    # canonical identity contains Python integer positions for JSON below
                    require(ai == xi and ap.tolist() == xp and at.tolist() == xt, "Modeled source identity and order")
                    np.testing.assert_allclose(av, xv, rtol=1e-14, atol=1e-14)
                    result["counts"]["emission_cells"] += xv.size
            for sid, row in diagnostics.items():
                for field, value in row.items():
                    require(cover[sid][field] == value, f"Independent source diagnostic {field}")
            result["counts"].update(cases)
            result["sessions"].update({sid: (rows, diagnostics[sid], positions[sid]) for sid, rows in independent.items()})
            for sid in diagnostics.keys() - independent.keys():
                result["sessions"][sid] = ([], diagnostics[sid], positions[sid])
    return sample, per_variant, dict(replay)


def check_bounds(data, reference, common, phases, variant):
    policy, _ = VARIANTS[variant]
    links = common["session_links"]
    sessions = {row["session_id"]: row for row in common["sessions"]}
    by_account = defaultdict(list)
    for session_id, record in data["sessions"].items():
        by_account[sessions[session_id]["player_id"]].append(record)
    require(sessions.keys() == data["sessions"].keys() and phases.keys() == data["accounts"].keys(),
            "Full structural report keys")
    for account, rows in by_account.items():
        summary = data["accounts"][account]
        for funding in FUNDING:
            for field in METRICS:
                require(summary["by_funding"][funding][field] == sum(row["by_funding"][funding][field] for row in rows),
                        f"Account/funding structure aggregation {field}")
        for field in METRICS:
            require(summary[field] == sum(row[field] for row in rows), f"Account structure aggregation {field}")
    for session_id, row in data["sessions"].items():
        common_row = sessions[session_id]
        require(row["eligible_rounds"] == common_row["eligible_round_count"] and
                row["source_blocks"] == common_row["gaming_block_count"], "Common structural counts")
        require(row["eligible_rounds"] == sum(row[x] for x in (
            "modeled_rounds", "unscorable_rounds", "unusable_fx_rounds", "unsupported_currency_rounds",
            "short_fragment_rounds", "warmup_rounds")), "Mutually exclusive round exclusions")
        require(row["compatible_pairs"] == row["eligible_rounds"] - row["source_blocks"] and
                row["game_boundaries"] == (row["game_switches"] if policy == "B" else 0) and
                row["policy_fragments"] == row["source_blocks"] + row["game_boundaries"],
                "Identical common topology and additional game resets")
    for scope, record in data["structural"].items():
        keys = {key for key, phase in phases.items() if scope in (phase, "all")}
        scored = {sid for sid, row in data["sessions"].items() if row["modeled_rounds"]}
        session_ids = {sid for sid in sessions if sessions[sid]["player_id"] in keys}
        scoped_links = [row for row in links if row["player_id"] in keys]
        require((record["sessions"], record["scoreable_sessions"], record["adjacent_links"], record["scoreable_links"]) == (
            len(session_ids), len(scored & session_ids), len(scoped_links),
            sum({r["from_session_id"], r["to_session_id"]} <= scored for r in scoped_links)),
            "Exact structural session/eligible-link diagnostics")
        for field in METRICS:
            require(record["totals"][field] == sum(data["sessions"][sid][field] for sid in session_ids),
                    f"Full reported structure {field}")
        require(record["accounts"] == len(keys) and record["accounts_with_modeled_rounds"] ==
                sum(data["accounts"][key]["modeled_rounds"] > 0 for key in keys), "Full account scoreability")
        for funding in FUNDING:
            group = [data["accounts"][key]["by_funding"][funding] for key in keys]
            for metric, value in record["by_funding"][funding].items():
                require(value == sum(row[metric] for row in group), "Full funding structural summary")
        for currency, observed in record["by_currency"].items():
            group = [data["accounts"][key] for key in keys if data["accounts"][key]["currency"] == currency]
            require(observed["accounts"] == len(group) and observed["accounts_with_modeled_rounds"] ==
                    sum(row["modeled_rounds"] > 0 for row in group), "Currency account scoreability")
            for field in observed.keys() - {"accounts", "accounts_with_modeled_rounds"}:
                require(observed[field] == sum(row[field] for row in group), "Full currency structural summary")
    report = data["structural"]["all"]["totals"]
    require(report["compatible_pairs"] == reference["overall_counts"]["adjacent_pairs"]
            and report["game_switches"] == reference["overall_counts"]["game_changes"],
            "Common topology reconciliation to accepted prior experiments")


def verify_selected_comparisons(application, frozen):
    for pair, result in application["selected_model_matched_comparisons"].items():
        left, right = labels = pair.split(":")
        for scope, record in result.items():
            if any(label not in frozen for label in labels):
                require(record == {"reason": "one_or_both_variants_inconclusive"}, "Inconclusive selected model comparison")
                continue
            structure = {label: application["variants"][label]["structural"][scope] for label in labels}
            totals = {name: row["totals"] for name, row in structure.items()}
            require(record["state_counts"] == {label: frozen[label]["selected_states"] for label in labels}
                    and record["natural_round_counts"] == {label: totals[label]["modeled_rounds"] for label in labels},
                    "Selected common source comparison reports frozen counts and natural coverage")
            narrower = (right if VARIANTS[left][0] != VARIANTS[right][0] else left)
            require(not any(row["unusable_fx_rounds"] or row["unscorable_rounds"] for row in totals.values()),
                    "Subset derivation requires convertible and valid shared round emissions")
            require(record["modeled_rounds"] == totals[narrower]["modeled_rounds"] and
                    record["accounts"] == structure[narrower]["accounts_with_modeled_rounds"],
                    "Matched selected-model comparison covers the entire modeled source subset")
            gains = record["account_mean_gains"]
            close(record["paired_account_mean_gain_difference_right_minus_left"],
                  gains[right] - gains[left], "Matched selected-model paired account difference")


def read_checkpoint(path, binding=None):
    value = read_json(path)
    payload = value["payload"]
    require(value["payload_sha256"] == identity_hash(payload), "Immutable candidate payload digest")
    if binding is not None:
        require(value["binding_sha256"] == identity_hash(binding), "Exact candidate fitting context")
    return payload


def verify_sample_fit(evidence, fit_accounts, sampled, rates):
    available, retained = (evidence[name] for name in ("available_sequence_identities", "sample_identities"))
    require(evidence["available_sequence_identities_sha256"] == identity_hash(available)
            and evidence["sample_identities_sha256"] == identity_hash(retained), "Complete source identity digests")
    require(len({tuple(row) for row in available}) == len(available), "Available sequence identity uniqueness")
    require(all(row[0] in fit_accounts and row[3] in FUNDING and row[6] >= 5 and row[5] >= row[4]
                for row in available), "Every whole sequence is an eligible fitting-account fragment")
    require(independent_sampling(available) == retained, "Deterministic account-stratified whole-fragment replay")
    sampling = evidence["sampling"]
    require(sum(row[6] for row in retained) <= 200_000 and
            sum(row[6] for row in retained) == sampling["totals"]["retained_rounds"] and
            sum(row[6] for row in available) == sampling["totals"]["available_rounds"]
            and len(retained) == sampling["totals"]["retained_sequences"]
            and len(available) == sampling["totals"]["available_sequences"], "Bounded whole-sequence counts")
    for dimension, index in (("by_observation", 0), ("by_funding", 3), ("by_sequence_length", 6)):
        available_rounds, retained_rounds = Counter(), Counter()
        available_count, retained_count = Counter(), Counter()
        for row in available:
            available_rounds[str(row[index])] += row[6]
            available_count[str(row[index])] += 1
        for row in retained:
            retained_rounds[str(row[index])] += row[6]
            retained_count[str(row[index])] += 1
        for key, row in sampling[dimension].items():
            require((row["available_rounds"], row["retained_rounds"], row["available_sequences"],
                     row["retained_sequences"]) ==
                    (available_rounds[key], retained_rounds[key], available_count[key], retained_count[key]),
                    "Sampling accounting by declared strata")
    namespace = "f4-fit-whole-sequence-v1"
    ids = sorted([key, funding, first, last] for key, _, _, funding, first, last, *_ in retained)
    sha = sha256(json.dumps([namespace, ids], separators=(",", ":")).encode()).hexdigest()
    require(sampling["selection_sha256"] == sha, "Legacy sample selection fingerprint")
    transform = evidence["transform"]
    require(len(transform["center"]) == len(transform["scale"]) == 3
            and all(isfinite(val) for val in transform["center"] + transform["scale"])
            and all(val > 0 for val in transform["scale"])
            and all(not zero or val == 1 for zero, val in zip(transform["zero_iqr"], transform["scale"], strict=True)),
            "Finite three-dimensional robust fit transform, zero-IQR fallback")
    references = {key: Decimal(value) for key, value in transform["currency_scales"].items()}
    support = evidence["reference_support"]
    if support is not None:
        require(set(references) == {key for key, count in support.items() if count >= 5}, "Fitting-account support threshold")
    raw_checked = 0
    for key in fit_accounts & sampled.keys():
        currency, blocks, sessions = sampled[key]
        by_session, _, _, _ = independent_emissions(
            key, currency, blocks, sessions, rates, references, evidence["sequence_policy"], evidence["monetary_policy"],
        )
        lookup = {tuple(row[0]) for data in by_session.values() for row in data}
        identities = {tuple(row) for row in available if row[0] == key}
        require(identities <= lookup, "Raw audit subset independently supports whole fitting-sequence identities")
        if support is not None:
            require(identities == lookup, "Natural eligible sequences exhaust sampled fitting accounts")
        raw_checked += len(identities)
    return len(available), len(retained), raw_checked


def verify_starts(starts, kind, k, n):
    expected = SEEDS[:1] if k == 1 else SEEDS
    require([row["seed"] for row in starts] == expected, "Complete fixed-seed schedule")
    usable = []
    for row in starts:
        trace = row["train_log_likelihood_trace"]
        reason, iterations = row["reason"], row["iterations"]
        require(0 <= iterations <= 150, "EM iteration cap")
        require(row["backend"] == ("hmmlearn 0.3.3 kernels" if kind == "hmm" and k > 1 else "numpy"),
                "Pinned HMM kernels and independent mixture backend")
        if trace and all(x is not None for x in trace):
            gains = [(b - a) / n for a, b in itertools.pairwise(trace)]
            latest = gains[-3:]
            stable = k > 1 and len(latest) == 3 and all(-1e-9 <= x <= 1e-5 for x in latest)
            lower = k > 1 and bool(gains) and gains[-1] < -1e-9
            if reason not in {"invalid_parameters", "nonfinite_likelihood"}:
                expected_reason = ("closed_form" if k == 1 else "likelihood_decrease" if lower else
                                   "converged" if stable else "iteration_limit")
                require(reason == expected_reason and len(trace) == iterations + 1, "Independent convergence disposition")
            require(row["usable"] == (reason in {"closed_form", "converged"}), "Complete usable start gate")
        if row["usable"]:
            usable.append(row)
            free = 6*k + (k - 1) + (k*(k-1) if kind == "hmm" else 0)
            close(row["train_bic"], log(n) * free - 2*trace[-1], "Independent candidate train BIC")
            close(row["train_log_likelihood"], trace[-1], "Fitted objective")
    return min(usable, default=None, key=lambda row: (-row["train_log_likelihood"], row["seed"])), len(usable)


def score_summary(accounts, reported):
    n = sum(row["modeled_rounds"] for row in accounts.values())
    sums = sum(row["log_likelihood"] for row in accounts.values())
    means = [row["log_likelihood_per_round"] for row in accounts.values()]
    require(reported["accounts"] == len(accounts) and reported["modeled_rounds"] == n,
            "Held-fold account and modeled-round score counts")
    close(reported["pooled_log_likelihood"], sums if n else None, "Held-fold pooled objective")
    close(reported["pooled_log_likelihood_per_round"], sums / n if n else None, "Held-fold round-weighted likelihood")
    close(reported["account_macro_log_likelihood_per_round"], mean(means) if means else None,
          "Held-fold account-equal likelihood")
    close(reported["account_macro_standard_error"], stdev(means) / sqrt(len(means)) if len(means) > 1 else None,
          "Held-fold account standard error")


def verify_candidate(report, scores, kind, k, n):
    winner, usable = verify_starts(report["starts"], kind, k, n)
    required = 1 if k == 1 else 3
    reasons = []
    if usable < required:
        reasons.append("insufficient_converged_starts")
    if winner is not None:
        require(report["winner_seed"] == winner["seed"], "Highest usable objective with seed tie-break")
        require(frozen_params(report["winner_parameters"], kind) == k, "Comparable state count")
        orders = [row["agreement"] for row in report["pairwise_decoded_agreement"]]
        require(len(orders) == usable*(usable-1)//2 and all(0 <= value <= 1 for value in orders),
                "All aligned start-pair decoded stabilities")
        close(report["median_decoded_agreement"], median(orders) if orders else None, "Median within-fold stability")
        if k > 1 and (not orders or median(orders) < .80):
            reasons.append("insufficient_aligned_decoded_agreement")
        support = report["winner_support"]
        close(sum(support["posterior_mass"]), 1., "Posterior mass totals")
        if min(support["posterior_mass"]) < .01:
            reasons.append("insufficient_validation_posterior_mass")
        if min(support["contributing_accounts"]) < 10:
            reasons.append("insufficient_validation_account_support")
        score_summary(scores, report["validation"])
    else:
        require(not scores, "No scored winner without a usable start")
    require(set(report["reasons"]) == set(reasons) and report["stable"] == (not reasons), "Independent fold gates")
    return usable


def raw_winner_scores(sampled, validation, rates, fit, name, report, reported_scores, matched):
    """Replay fixed winner likelihoods on sampled validation accounts only."""
    if "winner_parameters" not in report:
        return 0
    out = 0
    transform = fit["transform"]
    references = {key: Decimal(value) for key, value in transform["currency_scales"].items()}
    for key in set(validation) & sampled.keys():
        currency, blocks, sessions = sampled[key]
        fragments, _, _, _ = independent_emissions(
            key, currency, blocks, sessions, rates, references, fit["sequence_policy"], fit["monetary_policy"],
        )
        rows = [frag for session in fragments.values() for frag in session]
        if matched is not None:
            other = {ref: Decimal(val) for ref, val in matched["transform"]["currency_scales"].items()}
            by_session = independent_emissions(key, currency, blocks, sessions, rates,
                other, fit["sequence_policy"], matched["monetary_policy"])[0]
            shared = {tuple(frag[0]) for session in by_session.values() for frag in session}
            rows = [row for row in rows if tuple(row[0]) in shared]
        expected_rounds = sum(row[0][6] for row in rows)
        require((key in reported_scores) == bool(expected_rounds), "Complete sampled held-fold score inclusion")
        if not expected_rounds:
            continue
        actual = reported_scores[key]
        require(actual["modeled_rounds"] == expected_rounds, "Scoring retains all held-fold sample fragments")
        value = sum(float(infer(report["winner_parameters"], (emissions - transform["center"])
                                  / transform["scale"])[0].sum()) for _, emissions, *_ in rows)
        close(actual["log_likelihood"], value, f"Independent sampled {name} held-fold likelihood")
        out += 1
    return out


def mean_gain(hmm, gmm, recorded):
    if not hmm or hmm.keys() != gmm.keys():
        require(recorded is None, "Temporal gain is unavailable without paired coverage")
        return
    values = [row["log_likelihood_per_round"] - gmm[key]["log_likelihood_per_round"] for key, row in hmm.items()]
    gain = mean(values)
    se = stdev(values) / sqrt(len(values))
    require(recorded["accounts"] == len(values) and recorded["passes"] == (gain - se > 0),
            "Paired sample and exact temporal gate")
    close(recorded["mean_paired_gain_per_round"], gain, "Paired gain")
    close(recorded["paired_standard_error"], se, "Paired gain standard error")
    close(recorded["gain_minus_one_se"], gain - se, "Paired gain lower bound")


def verify_selection(report, fold_rows):
    candidates, selection = report["candidates"], report["selection"]
    scores = {}
    for name, candidate in candidates.items():
        winners = [fold["account_scores"][name] for fold in fold_rows]
        scores[name] = {key: val for fold in winners for key, val in fold.items()}
        require(sum(len(fold) for fold in winners) == len(scores[name]), "Grouped validation account uniqueness")
        require(candidate["stable"] == all(fold["candidates"][name]["stable"] for fold in fold_rows),
                "Stable candidate passes every grouped fold")
        score_summary(scores[name], candidate["validation"])
    for k in range(1, 5):
        mean_gain(scores[f"hmm_{k}"], scores[f"gmm_{k}"], candidates[f"hmm_{k}"]["matched_gmm_gain"])
    stable = [k for k in range(1, 5) if candidates[f"hmm_{k}"]["stable"]]
    state, best, one_se = None, None, None
    if not stable:
        reason = "no_stable_hmm"
    else:
        values = {k: candidates[f"hmm_{k}"]["validation"]["account_macro_log_likelihood_per_round"] for k in stable}
        best = min(stable, key=lambda k: (-values[k], k))
        cutoff = values[best] - candidates[f"hmm_{best}"]["validation"]["account_macro_standard_error"]
        close(selection["one_se_cutoff"], cutoff, "Independent one-SE cutoff")
        one_se = min(k for k in stable if values[k] >= cutoff)
        if one_se == 1:
            reason = "one_state_within_one_se"
        elif not candidates[f"gmm_{one_se}"]["stable"]:
            reason = "matched_gmm_not_stable"
        elif not candidates[f"hmm_{one_se}"]["matched_gmm_gain"]["passes"]:
            reason = "no_positive_paired_gain_after_one_se"
        else:
            reason = "stable_temporal_gain"
            state = one_se
    require((selection["selected_states"], selection["best_stable_states"], selection["one_se_choice"], selection["reason"])
            == (state, best, one_se, reason), "Exact approved discovery selection")


def verify_folds(root, preflight, folds, sampled, rates, partial):
    result = {scope: defaultdict(list) for scope in ("natural", "matched")}
    statistics = Counter()
    discovery = set(itertools.chain.from_iterable(folds))
    for index, valid in enumerate(folds, 1):
        name = f"fold_{index}"
        fit_accounts = discovery - set(valid)
        inputs = {}
        for scope, variant in itertools.product(result, VARIANTS):
            path = root / f"fit-{variant}-{scope}" / name / "inputs.json"
            if path.exists():
                item = read_checkpoint(path)
                require(read_checkpoint(path, identity_hash(item)) == item, "Fitting context binding")
                inputs[scope, variant] = item
        for (scope, variant), item in inputs.items():
            policy, monetary = VARIANTS[variant]
            path = root / f"fit-{variant}-{scope}" / name
            fit = item["fit"]
            expected = preflight["partitions"][name][f"{policy}-{scope}-{monetary}"]
            require(item["run"]["matching"] == expected["matching"] and
                    set(item["validation"]["accounts"]) == set(valid) and
                    set(fit["sampling"]["by_observation"]) == fit_accounts and
                    fit["sampling"] == expected["retention"] and
                    fit["supported_references"] == expected["supported_references"] and
                    fit["reference_support"] == expected["reference_account_support"],
                    "Discovery isolation and no-fit preflight parity")
            available, retained, raw_checked = verify_sample_fit(fit, fit_accounts, sampled, rates)
            statistics.update(available_identities=available, retained_identities=retained,
                              raw_available_identities=raw_checked, fitting_partitions=1)
            other = None
            if scope == "matched":
                matching = item["run"]["matching"]
                reference = matching["reference_evidence"]
                require(set(reference["accounts"]) <= fit_accounts and
                        reference["accounts_sha256"] == identity_hash(reference["accounts"])
                        and reference["reference_support"][monetary] == fit["reference_support"],
                        "Matched monetary references fit only on authorized shared accounts")
                require(matching["fit"]["sequence_identities_sha256"] == fit["available_sequence_identities_sha256"]
                        and matching["validation"]["sequence_identities_sha256"] ==
                        item["validation"]["sequence_identities_sha256"], "Exact matched whole data selection")
                counterpart = f"F4-{policy}{2 if monetary == 'native' else 1}"
                pair = inputs.get((scope, counterpart))
                if pair is None and partial:
                    continue
                other = pair["fit"]
                require(fit["sample_identities_sha256"] == other["sample_identities_sha256"] and
                        fit["available_sequence_identities_sha256"] == other["available_sequence_identities_sha256"] and
                        item["validation"]["sequence_identities_sha256"] == pair["validation"]["sequence_identities_sha256"],
                        "Matched monetary fits share exact available and retained sources with identical held fold")
                require(fit["standardized_emissions_sha256"] != other["standardized_emissions_sha256"],
                        "Independently fitted monetary transforms have distinct float data")
            completed_path = path / "completed.json"
            if not completed_path.exists() and partial:
                continue
            completed = read_checkpoint(completed_path, identity_hash(item))
            require(completed["fit"] == fit and completed["validation"] == item["validation"], "Completed fold inputs agree")
            n = sum(row[6] for row in fit["sample_identities"])
            for kind, k in itertools.product(FAMILIES, range(1, 5)):
                candidate = f"{kind}_{k}"
                payload = read_checkpoint(path / f"{candidate}.json", (identity_hash(item), candidate))
                report, scores = completed["candidates"][candidate], completed["account_scores"][candidate]
                require(payload["report"] == report and payload["scores"] == scores
                        and payload["cpu_seconds"] == completed["candidate_cpu_seconds"][candidate]
                        and set(scores) <= set(valid), "Candidate checkpoint completeness and held-fold account isolation")
                statistics["usable_starts"] += verify_candidate(report, scores, kind, k, n)
                statistics["fixed_starts"] += len(report["starts"])
                statistics["candidates"] += 1
                statistics["independent_winner_account_scores"] += raw_winner_scores(
                    sampled, valid, rates, fit, candidate, report, scores, other,
                )
            for key in completed["account_scores"]["hmm_1"]:
                close(completed["account_scores"]["hmm_1"][key]["log_likelihood"],
                      completed["account_scores"]["gmm_1"][key]["log_likelihood"], "Exact one-component comparator")
            result[scope][variant].append(completed)
    return result, dict(statistics)


def expected_matched_gain(folds, k):
    result = {}
    for fold in folds:
        a, b = (fold["account_scores"][f"{kind}_{k}"] for kind in FAMILIES)
        for key in a.keys() & b.keys():
            n = a[key]["modeled_rounds"]
            require(n == b[key]["modeled_rounds"], "Within-space matching has identical scoring rows")
            result[key] = (n, (a[key]["log_likelihood"] - b[key]["log_likelihood"]) / n)
    return result


def matched_discovery(report, results):
    for policy in ("A", "B"):
        for k in range(1, 5):
            variants = (f"F4-{policy}1", f"F4-{policy}2")
            left, right = [expected_matched_gain(results["matched"][variant], k) for variant in variants]
            record = report["matched_currency_gains_by_common_state_count"][f"policy_{policy}"][str(k)]
            common = left.keys() & right.keys()
            require(record["accounts"] == len(common) and record["modeled_rounds"] == sum(left[key][0] for key in common)
                    and all(left[key][0] == right[key][0] for key in common), "Matched-money held-fold gain coverage")
            if not common:
                continue
            for monetary, evidence in (("native", left), ("eur", right)):
                close(record["account_mean_gains"][monetary], mean(evidence[key][1] for key in common),
                      "Matched-money account gain")
                close(record["pooled_gains"][monetary], sum(evidence[key][0] * evidence[key][1] for key in common)
                      / record["modeled_rounds"], "Matched-money round-weighted gain")
            differences = [right[key][1] - left[key][1] for key in common]
            close(record["paired_account_mean_gain_difference_right_minus_left"], mean(differences),
                  "Matched-money paired difference between within-space gains")
            close(record["paired_difference_standard_error"], stdev(differences)/sqrt(len(differences)),
                  "Matched-money paired gain standard error")
    for i, (fold_name, comparisons) in enumerate(sorted(report["matched_segmentation_gains_by_fold_and_common_state_count"].items())):
        require(len(comparisons) == 2, "Both monetary variants have matched segmentation comparisons")
        for label, by_k in comparisons.items():
            require(set(by_k) == {"1", "2", "3", "4"}, "Matched segmentation at every common candidate count")
            left, right = label.split(":")
            n = {variant: results["natural"][variant][i]["validation"]["coverage"]["totals"]["modeled_rounds"]
                 for variant in (left, right)}
            require(results["natural"][left][i]["fit"]["supported_references"] ==
                    results["natural"][right][i]["fit"]["supported_references"],
                    "Same monetary references for both natural segmentation policies")
            a, b = (results["natural"][variant][i]["account_scores"] for variant in (left, right))
            for k, record in by_k.items():
                if "reason" in record:
                    require(not all(part[f"{kind}_{k}"] for part in (a, b) for kind in FAMILIES),
                            "No matched segmentation score without both usable comparators")
                    continue
                require(record["natural_round_counts"] == n and record["state_counts"] == {left: int(k), right: int(k)}
                        and record["modeled_rounds"] == n[right] and record["accounts"] == len(b["hmm_1"]),
                        f"Matched source coverage and genuine fold inference for {fold_name}")


def verify_final(root, discovery, comparison, freeze, sampled, rates, preflight):
    result, statistics = {}, Counter()
    for variant, status in freeze["variants"].items():
        selection = comparison["natural"][variant]["selection"]
        require(status["selection"] == selection, "Frozen result uses the natural discovery-only selection")
        k = selection["selected_states"]
        path = root / f"fit-{variant}-natural/final"
        if k is None:
            require(status["status"] == "inconclusive" and status["reason"] == selection["reason"] and not path.exists(),
                    "Inconclusive selection does not refit or invent frozen features")
            continue
        checked_bytes(path / "completed.json", status["refit_evidence_sha256"])
        inputs = read_checkpoint(path / "inputs.json")
        require(read_checkpoint(path / "inputs.json", identity_hash(inputs)) == inputs, "Final-refit input binding")
        require(inputs["states"] == k and inputs["run"]["discovery_comparison_sha256"] ==
                digest(root / "discovery_comparison.json") and set(inputs["fit"]["sampling"]["by_observation"]) == discovery,
                "Final refit is discovery-only with frozen selection")
        evidence = read_checkpoint(path / "completed.json", identity_hash(inputs))
        require(inputs["fit"] == evidence["fit"], "Final sample provenance")
        fit = evidence["fit"]
        policy, monetary = VARIANTS[variant]
        expected = preflight["partitions"]["final"][f"{policy}-natural-{monetary}"]
        require(fit["sampling"] == expected["retention"] and fit["supported_references"] == expected["supported_references"],
                "Final discovery preflight agrees")
        available, retained, raw = verify_sample_fit(fit, discovery, sampled, rates)
        statistics.update(available_identities=available, retained_identities=retained, raw_available_identities=raw)
        n = sum(row[6] for row in fit["sample_identities"])
        reasons = {}
        for kind, record in evidence["models"].items():
            require(record == read_checkpoint(path / f"{kind}.json", (identity_hash(inputs), kind)),
                    "Final candidate checkpoint authentication")
            winner, usable = verify_starts(record["starts"], kind, k, n)
            failures = set()
            if usable < 3:
                failures.add("insufficient_converged_starts")
            if usable:
                require(record["winner_seed"] == winner["seed"] and frozen_params(record["winner"], kind) == k,
                        "Highest converged final objective and canonical states")
                support = record["fitting_support"]
                close(sum(support["posterior_mass"]), 1, "Final-refit support posterior total")
                if min(support["posterior_mass"]) < .01:
                    failures.add("insufficient_final_posterior_mass")
                if min(support["contributing_accounts"]) < 10:
                    failures.add("insufficient_final_account_support")
            require(failures == set(record["reasons"]), "Final state support and convergence gates")
            reasons[kind] = failures
            statistics["fixed_starts"] += len(record["starts"])
        if any(reasons.values()):
            require(status["status"] == evidence["status"] == "inconclusive" and not (path / "frozen_models.json").exists(),
                    "Final gate rejection produces diagnostic-only evidence")
            continue
        params = read_json(root / status["frozen_path"], status["frozen_sha256"])
        require(status["status"] == evidence["status"] == "frozen" and params == evidence["frozen"]
                and params["transform"] == fit["transform"]
                and params["fit_sample_sha256"] == fit["sample_identities_sha256"],
                "Final fit freeze protects both models and transformation")
        for kind in FAMILIES:
            require(params[kind] == evidence["models"][kind]["winner"], "Frozen model is canonical final winner")
        result[variant] = params
    return result, statistics


def session_scores(fragments, params):
    k = params["selected_states"]
    fields = ["switch_count", "switch_rate", "mean_posterior_entropy", "log_likelihood_per_round"]
    for state in range(1, k + 1):
        prefix = f"state_{state}"
        fields.extend(prefix + f"_{suffix}" for suffix in
                      ("occupancy", "final_probability", "dwell_runs", "dwell_mean_rounds",
                       "complete_dwell_mean_rounds", "left_censored_runs", "right_censored_runs"))
        fields.extend(prefix + f"_to_{dest + 1}" for dest in range(k))
    if not fragments:
        return {f"f4__{name}": None for name in fields}, 0
    rounds, entropy, likelihood = 0, 0., 0.
    first_states, last_states = Counter(), Counter()
    all_dwells, complete_dwells, edges = defaultdict(list), defaultdict(list), Counter()
    mass = np.zeros(k)
    for _, emissions, _, _ in fragments:
        transform = params["transform"]
        values = (emissions - transform["center"]) / transform["scale"]
        increments, posterior, path = infer(params["hmm"], values)
        rounds += len(path)
        likelihood += sum(increments)
        entropy -= sum(float(p) * log(float(p)) for p in posterior.ravel() if p > 0)
        mass += posterior.sum(axis=0)
        edges.update(itertools.pairwise(path))
        runs = [(state, len(list(group))) for state, group in itertools.groupby(path)]
        first_states[runs[0][0]] += 1
        last_states[runs[-1][0]] += 1
        for state, size in runs:
            all_dwells[state].append(size)
        for state, size in runs[1:-1]:
            complete_dwells[state].append(size)
        terminal = posterior[-1]
    n_edges = sum(edges.values())
    switches = sum(n for (left, right), n in edges.items() if left != right)
    scores = {"switch_count": switches, "switch_rate": switches / n_edges if n_edges else None,
              "mean_posterior_entropy": entropy / rounds, "log_likelihood_per_round": likelihood / rounds}
    for state in range(k):
        prefix = f"state_{state + 1}"
        dwell, complete = all_dwells[state], complete_dwells[state]
        scores.update({prefix + "_occupancy": mass[state] / rounds, prefix + "_final_probability": terminal[state],
                       prefix + "_dwell_runs": len(dwell), prefix + "_dwell_mean_rounds": mean(dwell) if dwell else None,
                       prefix + "_complete_dwell_mean_rounds": mean(complete) if complete else None,
                       prefix + "_left_censored_runs": first_states[state], prefix + "_right_censored_runs": last_states[state]})
        outgoing = sum(n for (left, _), n in edges.items() if left == state)
        scores.update({prefix + f"_to_{dest + 1}": edges[state, dest] / outgoing if outgoing else None for dest in range(k)})
    return {f"f4__{name}": value for name, value in scores.items()}, n_edges


def verify_readiness(name, rows, coverage, phases, readiness):
    predictor = list(rows[0])[2:]
    checked = 0
    for phase, data in readiness["partitions"].items():
        scope = [(row, diagnostic) for row, diagnostic in zip(rows, coverage, strict=True)
                 if phase in ("all", phases[row["player_id"]])]
        report = data[name]
        require((report["rows"], report["scoreable_rows"], report["accounts"], report["scoreable_accounts"]) == (
            len(scope), sum(diagnostic["scoreable"] for _, diagnostic in scope),
            len({row["player_id"] for row, _ in scope}),
            len({row["player_id"] for row, diagnostic in scope if diagnostic["scoreable"]})),
            "Readiness partitions, row and account denominators")
        cols = {}
        for field in predictor:
            cells = [row[field] for row, _ in scope]
            cols[field] = cells
            values = [val for val in cells if val is not None]
            stats = report["features"][field]
            require((stats["available"], stats["null"], stats["zero"], stats["constant"], stats["all_null"]) == (
                len(values), len(cells) - len(values), values.count(0), bool(values and len(set(values)) == 1),
                not values), "Independent finite, null, zero and constant column counts")
            distribution = stats["distribution"]
            require(distribution["n"] == len(values), "Readiness distribution sample")
            if values:
                # Explicit linear interpolation and fsum through statistics.mean.
                ordered = sorted(values)
                for fieldname, q in (("min", 0), ("p25", .25), ("median", .5), ("p75", .75),
                                     ("p95", .95), ("max", 1)):
                    m = (len(ordered)-1)*q
                    lo, hi = ordered[int(m)], ordered[min(int(m)+1, len(ordered)-1)]
                    close(distribution[fieldname], lo + (hi-lo)*(m-int(m)), "Independent quantile")
                close(distribution["mean"], mean(values), "Independent feature mean")
            if name == "transitions":
                bits = Counter(str(diagnostic[f"{field.removesuffix('_change')}_endpoints"]) for _, diagnostic in scope)
                require(report["endpoint_bit_counts"][field] == {str(bit): bits[str(bit)] for bit in range(4)},
                        "Endpoint report bit counts")
            checked += len(cells)
        actual = {tuple(x["features"]): x for x in report["redundancy"]["pairs_at_least_0_90"]}
        for x, y in itertools.combinations(predictor, 2):
            pairs = [(i, j) for i, j in zip(cols[x], cols[y], strict=True) if i is not None and j is not None]
            if len(pairs) < 3:
                require((x, y) not in actual, "Pairwise-complete correlation minimum")
                continue
            a, b = np.array(pairs).T
            if min(a) == max(a) or min(b) == max(b):
                require((x, y) not in actual, "Pairwise-constant correlation undefined")
                continue
            xm, ym = a-a.mean(), b-b.mean()
            correlation = np.dot(xm, ym) / sqrt(np.dot(xm, xm)*np.dot(ym, ym))
            require(((x, y) in actual) == (abs(correlation) >= .90), "Pearson redundancy threshold")
            if (x, y) in actual:
                require(actual[x, y]["shared_rows"] == len(pairs), "Redundancy pairwise support")
                close(actual[x, y]["pearson"], correlation, "Exact pairwise-complete Pearson correlation")
    return checked


def verify_emission_reporting(params, report):
    transform = params["transform"]
    model = params["hmm"]
    for state, row in enumerate(report):
        require(row["state"] == state and row["scaled_mean"] == model["means"][state] and
                row["scaled_diagonal_variance"] == model["variances"][state],
                "State report identifies emitted model parameters")
        native = tuple(mean * scale + center for mean, scale, center in
                       zip(model["means"][state], transform["scale"], transform["center"], strict=True))
        sd = tuple(sqrt(var) * scale for var, scale in zip(model["variances"][state], transform["scale"], strict=True))
        for got, expected in zip(row["transformed_mean_before_robust_scaling"], native, strict=True):
            close(got, expected, "Undo robust centering/scaling for state means")
        for got, expected in zip(row["transformed_standard_deviation_before_robust_scaling"], sd, strict=True):
            close(got, expected, "Undo robust scaling for state deviations")
        raw = []
        for channel, function in enumerate((expm1, sinh, expm1)):
            values = []
            for delta in (-1, 0, 1):
                try:
                    number = function(native[channel] + delta*sd[channel])
                except OverflowError:
                    number = float("inf")
                values.append(number if isfinite(number) and (channel == 1 or number >= 0) else None)
            raw.append(values)
        inverse = row["inverse_quantiles_about_0_159_0_5_0_841"]
        for key, expected in zip(("stake_reference_multiples", "net_reference_multiples", "elapsed_seconds"),
                                 raw, strict=True):
            for got, value in zip(inverse[key], expected, strict=True):
                close(got, value, "Independent inverse-transformation support and quantiles")
        for currency, reference in transform["currency_scales"].items():
            observed = row["monetary_median_by_reference"][currency]
            for channel, key in enumerate(("stake", "signed_net")):
                central = raw[channel][1]
                monetary = None if central is None else central * float(reference)
                close(observed[key], monetary if monetary is not None and isfinite(monetary) else None,
                      "Reported nominal monetary medians use the appropriate frozen reference scale")


def verify_publication(root, variant, record, common, phases, raw_sample, params, freeze, application):
    directory = (root / variant / ".current").resolve(strict=True)
    require(directory.name == record["generation"] and directory.is_relative_to(root / variant / ".generations"),
            "Active immutable family generation")
    manifest = read_json(directory / "provenance.json", record["manifest_sha256"])
    require((directory / "provenance.sha256").read_text().strip() == record["manifest_sha256"],
            "Manifest checksum seal")
    for filename, signature in manifest["artifacts_sha256"].items():
        checked_bytes(directory / filename, signature)
    for filename, signature in manifest["source_fingerprints"].items():
        checked_bytes(ROOT / filename, signature)
    require(manifest["family"] == variant and manifest["common_generation"]["sha256"] == COMMON_SHA
            and manifest["locked_split_sha256"] == LOCK_SHA and manifest["training_roster_sha256"] == ROSTER_SHA
            and manifest["fx_snapshot_sha256"] == FX_SHA, "Immutable common/split/roster/FX publication identity")
    variant_app = application["variants"][variant]
    deps = manifest["fitted_artifact_dependencies"]
    expected_deps = {
        "internal_partition": F3_SPLIT_SHA,
        "discovery_folds": digest(root / "folds.json"),
        "discovery_comparison": digest(root / "discovery_comparison.json"),
        "structural_evidence": variant_app["structural_evidence_sha256"],
        "dependency_environment": digest(root / "dependency_verification.json"),
        "fitting_source_fingerprints": digest(root / "source_fingerprints.json"),
        "publication_source_fingerprints": digest(root / "publication_source_fingerprints.json"),
        "frozen_model": freeze["frozen_sha256"],
        "fit_sample": freeze["fit_sample_sha256"],
        "refit_evidence": freeze["refit_evidence_sha256"],
        "application_comparison": digest(root / "application_comparison.json"),
    }
    compatibility = root / "checkpoint_compatibility.json"
    if compatibility.exists():
        expected_deps["checkpoint_compatibility"] = digest(compatibility)
    require(deps == expected_deps, "All frozen application dependencies authenticated")
    require(manifest["source_fingerprints"] == read_json(root / "publication_source_fingerprints.json"),
            "Published source map includes the verified application continuation")
    require(read_json(directory / "frozen_models.json") == params and
            identity_hash(params) == freeze["frozen_sha256"] and
            read_json(directory / "transformations.json") == params["transform"],
            "Family application model and transform equal final frozen payload")
    training = read_json(root / f"{variant}-coverage.json", variant_app["structural_evidence_sha256"])
    analysis = read_json(directory / "analysis.json")
    require(analysis["structure"] == training["structural"] == variant_app["structural"], "Report structural consistency")
    require(analysis["frozen"] == variant_app["model_analysis"], "Report frozen-model consistency")
    dictionary = read_json(directory / "feature_dictionary.json")
    mapping = read_json(directory / "legacy_mapping.json")
    all_records = {}
    for name, source, key in (("states", "sessions", "session_id"), ("state_coverage", "sessions", "session_id"),
                              ("transitions", "session_links", "transition_id"),
                              ("transition_coverage", "session_links", "transition_id")):
        table = verified_table(directory, name, manifest)
        data = table.to_pylist()
        require([(row["player_id"], row[key]) for row in data] ==
                [(row["player_id"], row[key]) for row in common[source]], "Exact ordered authenticated common keys")
        fields = dictionary["tables"][name]["fields"]
        require(dictionary["tables"][name]["primary_key"] == ["player_id", key]
                and [row["name"] for row in fields] == table.column_names, "Typed dictionary field coverage")
        role = "diagnostic" if name.endswith("_coverage") else "predictor"
        for i, (schema, description) in enumerate(zip(table.schema, fields, strict=True)):
            require(description["nullable"] == schema.nullable and description["physical_type"] == str(schema.type)
                    and description["unit"] and description["definition"] and description["role"] == ("key" if i < 2 else role),
                    "Dictionary role, type, units and definition")
            if i >= 2 and role == "predictor":
                require(description["null_rule"] and description["zero_rule"] and schema.nullable,
                        "Predictor availability and observed-zero definitions")
        all_records[name] = data
    states = all_records["states"]
    sc, tc = all_records["state_coverage"], all_records["transition_coverage"]
    state_map, state_cov = ({row["session_id"]: row for row in values} for values in (states, sc))
    predictors = list(states[0])[2:]
    require(len(predictors) == 4 + 7*params["selected_states"] + params["selected_states"]**2 == record["predictors"],
            "State width adapts to selected state count")
    require(set(mapping["legacy_features"]) | set(mapping["added_features"]) == set(predictors)
            and set(mapping["added_features"]) == {"f4__switch_count"}
            and all(value["adjacent_change"] == f"{k}_change" for k, value in mapping["legacy_features"].items()),
            "Complete legacy-to-session change definition mapping")
    modeled_totals = Counter()
    for session, diagnostics in zip(states, sc, strict=True):
        sid = session["session_id"]
        coverage = training["sessions"][sid]
        scoreable = bool(coverage["modeled_rounds"])
        require(diagnostics["scoreable"] == scoreable
                and diagnostics["frozen_model_sha256"] == freeze["frozen_sha256"]
                and diagnostics["available_features"] == sum(session[field] is not None for field in predictors)
                and diagnostics["modeled_rounds"] - diagnostics["sequences"] == diagnostics["within_fragment_edges"],
                "Per-session modeled/edge/descriptor denominator and model identity")
        for field in METRICS:
            require(diagnostics[field] == coverage[field], f"Published structural session coverage {field}")
        modeled_totals[phases[session["player_id"]]] += diagnostics["modeled_rounds"]
        if not scoreable:
            require(all(session[field] is None for field in predictors) and diagnostics["final_round_offset"] is None,
                    "Null descriptors on short, financial-only or unavailable sessions")
        else:
            close(sum(session[f"f4__state_{s+1}_occupancy"] for s in range(params["selected_states"])),
                  1, "All scoreable sessions have normalized posterior occupancy")
            close(sum(session[f"f4__state_{s+1}_final_probability"] for s in range(params["selected_states"])),
                  1, "All terminal posteriors are normalized")
            close(session["f4__switch_rate"], session["f4__switch_count"] / diagnostics["within_fragment_edges"],
                  "Within-fragment switch count and rate agree for every scored session")
        if scoreable and sid in raw_sample:
            fragments, _, positions = raw_sample[sid]
            values, edges = session_scores(fragments, params)
            require(edges == diagnostics["within_fragment_edges"], "Independent fragment-local edges")
            for field, expected in values.items():
                close(session[field], expected, f"Raw replay intrinsic {field}")
            last_position = fragments[-1][2][-1] - 2
            offset = sum(position > last_position for position, _ in positions)
            expected_terminal = offset == 0
            require(diagnostics["final_round_offset"] == offset and diagnostics["terminal_eligible_round_modeled"] is expected_terminal,
                    "Terminal offset excludes later unmodeled rounds")
    by_sid = {s["session_id"]: s for s in common["sessions"]}
    sampled_cells = 0
    for sid, (fragments, _, _) in raw_sample.items():
        if fragments:
            sampled_cells += len(predictors)
            terminal_ns = fragments[-1][3][-1]
            epoch_ns = by_sid[sid]["last_activity_utc"].value
            close(state_cov[sid]["final_activity_offset_seconds"], (epoch_ns - terminal_ns)/1e9,
                  "Activity-end elapsed coverage uses recorded UTC")
    delta_cells = 0
    for row, diagnostics, link in zip(all_records["transitions"], tc, common["session_links"], strict=True):
        origin, destination = link["from_session_id"], link["to_session_id"]
        a, b = state_map[origin], state_map[destination]
        require(diagnostics["frozen_model_sha256"] == freeze["frozen_sha256"] and
                diagnostics["scoreable"] == (state_cov[origin]["scoreable"] and state_cov[destination]["scoreable"]),
                "Same frozen dependency for both adjacent endpoints")
        for endpoint, sid in (("origin", origin), ("destination", destination)):
            for name in ("financial_only", "scoreable", "modeled_rounds", "within_fragment_edges", "available_features",
                         "final_round_offset", "final_activity_offset_seconds", "terminal_eligible_round_modeled"):
                require(diagnostics[f"{endpoint}_{name}"] == state_cov[sid][name], "Published endpoint coverage")
        for field in predictors:
            exists = int(a[field] is not None) + 2*int(b[field] is not None)
            require(diagnostics[f"{field}_endpoints"] == exists, "Endpoint mask for every predictor")
            close(row[f"{field}_change"], b[field] - a[field] if exists == 3 else None,
                  "Signed adjacent changes and null propagation")
            delta_cells += 1
    readiness = analysis["readiness"]
    readiness_cells = verify_readiness("states", states, sc, phases, readiness) + verify_readiness(
        "transitions", all_records["transitions"], tc, phases, readiness)
    verify_emission_reporting(params, analysis["frozen"]["hmm_state_emissions"])
    for phase, record in analysis["frozen"]["partitions"].items():
        require(record["hmm"]["modeled_rounds"] == record["gmm"]["modeled_rounds"] == modeled_totals[phase],
                "Natural frozen pair reports identical inference coverage")
        composition = record["state_composition"]["all"]["all"]
        require(sum(composition["decoded_rounds"]) == modeled_totals[phase]
                and composition["modeled_rounds"] == modeled_totals[phase], "Frozen state-composition count")
        close(sum(composition["posterior_mass_fraction"]), 1, "Frozen state-composition normalized")
        eligible = [row for row in states if phases[row["player_id"]] == phase and state_cov[row["session_id"]]["scoreable"]]
        loglik = sum(row["f4__log_likelihood_per_round"] * state_cov[row["session_id"]]["modeled_rounds"] for row in eligible)
        close(record["hmm"]["pooled_log_likelihood"], loglik, "Published HMM pooled likelihood aggregate")
        by_account = defaultdict(list)
        for row in eligible:
            by_account[row["player_id"]].append(row)
        account_scores = {}
        for player, items in by_account.items():
            count = sum(state_cov[row["session_id"]]["modeled_rounds"] for row in items)
            likelihood = sum(row["f4__log_likelihood_per_round"] * state_cov[row["session_id"]]["modeled_rounds"]
                             for row in items)
            account_scores[player] = {"modeled_rounds": count, "log_likelihood": likelihood,
                                      "log_likelihood_per_round": likelihood / count}
        score_summary(account_scores, record["hmm"])
        for index, posterior_mean in enumerate(composition["posterior_mass_fraction"], 1):
            amount = sum(row[f"f4__state_{index}_occupancy"] * state_cov[row["session_id"]]["modeled_rounds"]
                         for row in eligible)
            close(posterior_mean, amount / modeled_totals[phase], "Round-weighted posterior state composition")
        for currency, group in record["state_composition"]["currency"].items():
            rows = [row for row in eligible if state_cov[row["session_id"]]["currency"] == currency]
            n = sum(state_cov[row["session_id"]]["modeled_rounds"] for row in rows)
            require(n == group["modeled_rounds"] and len({row["player_id"] for row in rows}) == group["accounts"],
                    "Currency-specific frozen model state report coverage")
            for i, posterior_mean in enumerate(group["posterior_mass_fraction"], 1):
                amount = sum(row[f"f4__state_{i}_occupancy"] * state_cov[row["session_id"]]["modeled_rounds"]
                             for row in rows)
                close(posterior_mean, amount / n, "Currency-specific round-weighted posterior mass")
        for funding, group in record["state_composition"]["funding"].items():
            n = sum(state_cov[row["session_id"]][f"{funding.lower()}_modeled_rounds"] for row in eligible)
            require(n == group["modeled_rounds"] == sum(group["decoded_rounds"]), "Funding-specific state report coverage")
            close(sum(group["posterior_mass_fraction"]), 1, "Funding-specific posterior mass normalization")
    return {"ordered_common_key_rows": sum(map(len, all_records.values())), "independent_intrinsic_cells": sampled_cells,
            "exact_signed_delta_cells": delta_cells, "readiness_cells_checked": readiness_cells,
            "artifact_fingerprints": len(manifest["artifacts_sha256"]),
            "source_fingerprints": len(manifest["source_fingerprints"])}


def verify_resources(root, rows):
    smoke = read_json(root / "dependency_verification.json")
    expected = {"hmmlearn": "0.3.3", "scikit-learn": "1.7.2", "scipy": "1.16.3", "pyarrow": "26.0.1"}
    require(smoke["python"] == "3.12.16" and smoke["compiled_backend"] == "hmmlearn 0.3.3 kernels"
            and all(smoke["packages"][key] == value for key, value in expected.items()), "Pinned native F4 environment")
    profile = read_json(root / "resource_profile.json")
    strata = defaultdict(list)
    for row in rows:
        if row["f3_partition"] == "discovery":
            strata[row["package"], row["size_band"]].append(row["player_id"])
    sample = [
        min(group, key=lambda key: (sha256(f"f4-profile-v1:{key}".encode()).digest(), key))
        for _, group in sorted(strata.items())
    ]
    require(profile["discovery_accounts"] == len(sample) == 10 and
            profile["profile_accounts_sha256"] == identity_hash(sample), "Profile is discovery-only and deterministic")
    require(0 < profile["estimated_cpu_seconds"] < 7200 and profile["peak_rss_bytes"] <= 2*1024**3,
            "Profile against approved CPU and RSS limits")
    require(len(profile["jobs"]) == 8 and all(profile["jobs"][k]["modeled_rounds"] <= 200_000 for k in profile["jobs"]),
            "All natural and matched jobs profiled on complete bounded fragments")
    attempts = [read_json(path) for path in sorted(root.glob("resources-attempt-*.json"))]
    require(attempts and attempts[-1]["exit_code"] == 0 and attempts[-1]["phase"] == "all",
            "Bounded pilot process completed normally")
    cpu = 0
    for item in attempts:
        require(item["memory_limit_bytes"] == 2*1024**3 and item["peak_rss_bytes"] <= item["memory_limit_bytes"]
                and item["cpu_budget_at_start"] <= 7200 - cpu, "Kernel resource bounds persist across resumes")
        cpu += item["cpu_seconds"]
    require(cpu <= 7200, "Complete bounded experiment CPU usage")
    return {"profile_jobs": len(profile["jobs"]), "cpu_seconds": cpu,
            "peak_rss_bytes": max(item["peak_rss_bytes"] for item in attempts), "attempts": len(attempts)}


def verify_source_continuation(root, comparison, freeze):
    before_file, after_file = (root / name for name in ("source_fingerprints.json", "publication_source_fingerprints.json"))
    before, after = read_json(before_file), read_json(after_file)
    for rel, sha in after.items():
        checked_bytes(ROOT / rel, sha)
    old_pin, new_pin = digest(before_file), digest(after_file)
    require(comparison["binding"]["source_fingerprints_sha256"] ==
            freeze["binding"]["source_fingerprints_sha256"] == old_pin, "Original fit source digest and frozen checkpoint")
    if before == after:
        return {"changed_source_files": 0, "fitting_source_sha256": old_pin, "publication_source_sha256": new_pin}
    receipt = read_json(root / "checkpoint_compatibility.json")
    expected = {
        "scope": "frozen application JSON round-count serialization",
        "fit_source_fingerprints_sha256": old_pin,
        "publication_source_fingerprints_sha256": new_pin,
        "discovery_comparison_sha256": digest(root / "discovery_comparison.json"),
        "freeze_summary_sha256": digest(root / "freeze_summary.json"),
    }
    require(receipt == expected and before.keys() == after.keys(), "Scoped source continuation receipt")
    runner = "audit/f4_session_pilot.py"
    analysis = "src/gambling_research/features/f4_session_analysis.py"
    require({rel for rel in before if before[rel] != after[rel]} == {runner, analysis}, "Only reviewed source files changed")
    revised = {}
    for rel in (runner, analysis):
        oldpath = root / "prepublication_sources" / Path(rel).name
        revised[rel] = checked_bytes(oldpath, before[rel]).decode(), checked_bytes(ROOT / rel, after[rel]).decode()
    old, new = revised[analysis]
    require(old.replace("pairwise(np.cumsum((0, *batch.lengths))), strict=True)):\n        scope =",
                        "pairwise(np.cumsum((0, *batch.lengths)).tolist()), strict=True)):\n        scope =") == new,
            "Application change converts cumulative counters to ordinary integers")
    old, new = (ast.parse(text) for text in revised[runner])
    ignored = {"_fit_sources", "_run", "_apply"}
    nodes = lambda module: [ast.dump(node) for node in module.body if getattr(node, "name", None) not in ignored]
    require(nodes(old) == nodes(new), "Runner recovery leaves the discovery and final fitting code intact")
    return {"changed_source_files": 2, "fitting_source_sha256": old_pin, "publication_source_sha256": new_pin,
            "receipt_sha256": digest(root / "checkpoint_compatibility.json")}


def verified_prior_f3():
    folder = RESTRICTED / "f3-session-v1"
    frozen = "2653a04021c9f48666026a8e6a118827d9afcbd6910e4ba24af5d1b086696eb7"
    comparison = "0a70b2df81a71aa5dec6d27e740c7a9552b2551a7b205cd59394d604856c6fef"
    read_json(folder / "frozen_vocabularies.json", frozen)
    report = read_json(folder / "comparative_analysis.json", comparison)
    checked_bytes(ROOT / "reports/session_foundation/f3_session_comparison.json", comparison)
    variants = {}
    for name, item in report["representations"].items():
        directory = (folder / name / ".current").resolve(strict=True)
        require(directory.name == item["generation"], "Accepted F3 immutable generation")
        manifest = read_json(directory / "provenance.json", item["manifest_sha256"])
        for filename, fingerprint in manifest["artifacts_sha256"].items():
            checked_bytes(directory / filename, fingerprint)
        variants[name] = manifest["artifacts_sha256"]
    require(len(variants) == 12, "All twelve accepted F3 alternatives")
    for i in range(1, 5):
        native, sensitivity = (variants[f"F3-B{i}{suffix}"] for suffix in ("", "-S"))
        require(all(native[key] == sensitivity[key] for key in (
            "vocabulary.json", "states.parquet", "transitions.parquet", "state_coverage.parquet", "transition_coverage.parquet",
        )), "Four sensitivity variants have unchanged frozen vocabulary and numerical payloads")
    legacy = ROOT / "data/processed/f4"
    manifest = read_json(legacy / "provenance.json", LEGACY_F4_SHA)
    for name, stamp in manifest["artifacts_sha256"].items():
        checked_bytes(legacy / name, stamp)
    return {"session_f3_variants": len(variants), "session_f3_equal_sensitivity_pairs": 4,
            "session_f3_payloads": sum(map(len, variants.values())), "legacy_f4_payloads": len(manifest["artifacts_sha256"])}


def run(root, partial=False):
    core = synthetic()
    common, selected, accounts, locked, rates, reference, f2_artifacts = verify_preconditions()
    legacy_f3 = verify_prior()
    preserved = verified_prior_f3() | {"f2_payloads": f2_artifacts, "legacy_f3_payloads": legacy_f3}
    same_common = (COMMON / ".current").resolve(strict=True)
    common_manifest = read_json(same_common / "provenance.json", COMMON_SHA)
    common["session_links"] = [link for link in verified_table(same_common, "session_links", common_manifest).to_pylist()
                               if link["structurally_eligible"]]
    require(len(common["sessions"]) == 2083 and len(common["session_links"]) == 1807 and
            len(common["gaming_blocks"]) == 3231 and sum(row["financial_only"] for row in common["sessions"]) == 19,
            "Authenticated accepted common key counts")
    rows = independent_split(selected, accounts)[0]
    split = read_json(root / "internal_split.json", F3_SPLIT_SHA)
    require(split["rows"] == rows and split["training_roster_sha256"] == ROSTER_SHA, "Independently partitioned Training roster")
    phases = {row["player_id"]: row["f3_partition"] for row in rows}
    require(Counter(phases.values()) == {"discovery": 192, "application": 48}, "No holdout leakage into the fitting pool")
    folds = independent_folds(rows)
    fold_evidence = read_json(root / "folds.json")
    require(fold_evidence["folds"] == folds and all(len(group) == 64 for group in folds)
            and fold_evidence["internal_split_sha256"] == F3_SPLIT_SHA, "Independently reproduced three discovery folds")
    preflight = read_json(root / "structural_preflight.json")
    sample, sample_cases, totals = inspect_production_sample(common, selected, accounts, locked, rates, phases, preflight)
    fit_results, stats = verify_folds(root, preflight, folds, sample, rates, partial)
    output = {"status": "partial", "synthetic": core, "sample": totals, "fold_checks": stats,
              "preservation": preserved, "raw_emission_checks": {
                  variant: dict(record["counts"]) for variant, record in sample_cases.items()},
              "oracle_sha256": digest(Path(__file__).resolve())}
    if partial and not (root / "discovery_comparison.json").exists():
        return output
    comparison = read_json(root / "discovery_comparison.json")
    for filename, checksum in comparison["fold_checkpoints_sha256"].items():
        checked_bytes(root / filename, checksum)
    for label, scope in (("natural", "natural"), ("matched_monetary_refits", "matched")):
        for variant in VARIANTS:
            records = fit_results[scope][variant]
            require(len(records) == 3, "Every natural and matched variant completes each discovery fold")
            verify_selection(comparison[label][variant], records)
    matched_discovery(comparison, fit_results)
    if partial:
        return output | {"discovery_sha256": digest(root / "discovery_comparison.json"),
                         "natural_and_matched_selection_checks": 8}
    freeze, applied = (read_json(root / name) for name in ("freeze_summary.json", "application_comparison.json"))
    discoveries = set(itertools.chain.from_iterable(folds))
    frozen, final_stats = verify_final(root, discoveries, comparison, freeze, sample, rates, preflight)
    verify_selected_comparisons(applied, frozen)
    published = read_json(root / "publication_summary.json")
    require(set(published["published"]) == set(frozen)
            and published["application_sha256"] == digest(root / "application_comparison.json")
            and freeze["binding"]["discovery_comparison_sha256"] == digest(root / "discovery_comparison.json"),
            "Publication ensures one generation per success and excludes inconclusive features")
    coverage_counts, variant_report = {}, {}
    for name, variant in applied["variants"].items():
        path = root / f"{name}-coverage.json"
        evidence = read_json(path, variant["structural_evidence_sha256"])
        check_bounds(evidence, reference, common, phases, name)
        coverage_counts[name] = {
            field: evidence["structural"]["all"]["totals"][field]
            for field in ("source_blocks", "eligible_rounds", "game_boundaries", "modeled_rounds")
        }
        if name in frozen:
            variant_report[name] = verify_publication(root, name, published["published"][name], common, phases,
                sample_cases[name]["sessions"], frozen[name], freeze["variants"][name], applied)
        else:
            require(not (root / name / ".current").exists(), "Failed variant has no feature-generation pointer")
    output.update(status="pass", final_refit_checks=dict(final_stats), variant_checks=variant_report,
                  full_structural_coverage=coverage_counts,
                  inconclusive={name: value["reason"] for name, value in freeze["variants"].items()
                                if value["status"] == "inconclusive"},
                  resources=verify_resources(root, rows), discovery_sha256=digest(root / "discovery_comparison.json"),
                  source_continuation=verify_source_continuation(root, comparison, freeze),
                  application_sha256=digest(root / "application_comparison.json"),
                  publication_sha256=digest(root / "publication_summary.json"),
                  scope="Independent sample replay, full fit evidence and full published ordered key and cell checks.",
                  limitations=["Raw replay uses four deterministic locked Training accounts. Refits were not rerun.",
                               "Fit membership, sequence sampling, transform safeguards and scoring were audited. "
                               "Exact full-population robust quantiles were not independently re-estimated.",
                               "AUD-01, AUD-02 and AUD-11 remain open."])
    return output


def main():
    import pandas as pd

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=RESTRICTED / "f4-session-v1")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    with pd.option_context("mode.string_storage", "python"):
        report = run(args.root.resolve(), partial=args.partial)
    raw = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.out:
        with args.out.open("x") as stream:
            stream.write(raw)
    print(raw, end="")


if __name__ == "__main__":
    main()
