"""Independently verify Phase A from accepted tables and a small synthetic chronology."""

import argparse
from collections import Counter, defaultdict
from fractions import Fraction
from functools import lru_cache
from hashlib import sha256
import json
import operator
from math import isclose, isfinite, sqrt
from pathlib import Path
import re
from statistics import median, stdev

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/processed/session_common"
COMMON = BASE / "pilot-v1/common/.current"
SOURCE_SNAPSHOT = "7152cb047f825ba0037ba2595817f6fc69b9cb84515e548941dd4f81f3355f03"
COMMON_PIN = "3be7c4088b64cdd0121662113b99e6789756a687bc8ac7d9c6a52cfbd0108cec"
LOCK_PIN = "d97d005609a6cdf2617f9fab9da5dec4062a19d4d54a7f19f59c57d9a2aa72c6"
ROSTER_PIN = "8f7ad96a0ba742050cc575afa6e7444d087cb2206857f1c9c9afdbcaaae0b46d"
PARTITION_PIN = "ad4476dd00129c6025da9f794d23fdc63157ae62e5401f37bbc80ece862c8bec"
FX_PIN = "e4b5e238cdbd4c9f6d64b73ab8fd33b9a68047a1190d18d17f12781ba165e02b"
F1_GAME_PIN = "783912fb54eea10ad01b31e91772de9043fd464a8fc291a6ba532269e6bf83b8"
TABLES = ("states", "transitions", "state_coverage", "transition_coverage")
COMPARE = {">": operator.gt, "<": operator.lt, ">=": operator.ge, "<=": operator.le, "==": operator.eq}


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def document(path, expected=None):
    if expected is not None:
        require(digest(path) == expected, f"Unexpected digest for {path.relative_to(ROOT)}")
    return json.loads(path.read_bytes())


def close(actual, expected, label):
    if expected is None:
        require(actual is None, label)
    else:
        require(actual is not None and isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-12), label)


def directory(variant):
    fixed = {"F0": "f0-pilot-v1-verified", "F1": "f1-pilot-v1", "F1-GAME": "f1-game-aware-v1"}
    prefixes = {"F2": "f2-pilot-v1", "F3": "f3-session-v1", "F4": "f4-session-v1"}
    return BASE / (fixed[variant] if variant in fixed else f"{prefixes[variant[:2]]}/{variant}") / ".current"


def columns(path, *names):
    return pq.read_table(path, columns=list(names)).to_pylist()


@lru_cache(maxsize=512)
def vector(variant, table, column):
    return pq.read_table(directory(variant) / (table + ".parquet"), columns=[column])[column].to_pylist()


def authenticate(aggregate, manifest):
    provenance = manifest["input_provenance"]
    past = document(BASE / "post-f4-stabilization/preservation_snapshot.json", SOURCE_SNAPSHOT)
    require(len(past) == 904, "Accepted snapshot inventory")
    for relative, expected in past.items():
        path = ROOT / relative
        current = str(path.readlink()) if path.is_symlink() else digest(path)
        require(current == expected, f"Changed accepted path {relative}")

    common_manifest = document(COMMON / "provenance.json", COMMON_PIN)
    split_root = BASE / "split-v1"
    split_manifest = document(split_root / "manifest.json", LOCK_PIN)
    roster = document(BASE / "pilot-v1/pilot_roster.json", ROSTER_PIN)["selected_player_ids"]
    partition = document(BASE / "f3-session-v1/internal_split.json", PARTITION_PIN)
    require(provenance["fx_sha256"] == FX_PIN, "Frozen FX identity")
    require(digest(ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml") == FX_PIN, "Immutable FX bytes")
    require(provenance["partition_sha256"] == PARTITION_PIN, "Aggregate internal split binding")
    require(provenance["common_manifest_sha256"] == COMMON_PIN, "Aggregate common binding")
    require(provenance["split_sha256"] == LOCK_PIN and provenance["roster_sha256"] == ROSTER_PIN,
            "Aggregate Training membership binding")
    for name, checksum in common_manifest["artifacts_sha256"].items():
        require(digest(COMMON / name) == checksum, "Accepted common artifact hash")
    for name, checksum in split_manifest["artifacts_sha256"].items():
        require(digest(split_root / name) == checksum, "Accepted split artifact hash")
    membership = {row["player_id"]: row["split"] for row in columns(split_root / "splits.parquet", "player_id", "split")}
    groups = defaultdict(set)
    strata = defaultdict(list)
    require([row["player_id"] for row in partition["rows"]] == roster and len(set(roster)) == 240,
            "Exact ordered pilot and partition identity")
    for row in partition["rows"]:
        key, group = row["player_id"], row["f3_partition"]
        require(membership[key] == "train", "Every study account belongs to the locked Training split")
        groups[group].add(key)
        if group == "discovery":
            strata[row["package"], row["size_band"]].append(key)
    require(set(groups) == {"discovery", "application"} and
            (len(groups["discovery"]), len(groups["application"])) == (192, 48)
            and groups["discovery"].isdisjoint(groups["application"]), "Disjoint internal partition")
    weights = {key: Fraction(4 * len(members), 5) for key, members in strata.items()}
    allocated = {key: int(weight) for key, weight in weights.items()}
    for key in sorted(strata, key=lambda k: (allocated[k] - weights[k], k))[:154 - sum(allocated.values())]:
        allocated[key] += 1
    subsamples = []
    for repeat in range(10):
        selected = {member for key, members in strata.items()
                    for member in sorted(members, key=lambda m: (
                        sha256(f"f3-v2-stability-v1:{repeat}:{m}".encode()).digest(), m))[:allocated[key]]}
        require(len(selected) == 154 and selected <= groups["discovery"], "Stratified discovery subsample")
        subsamples.append(selected)
    require([sha256("\n".join(sorted(sample)).encode()).hexdigest() for sample in subsamples]
            == provenance["subsample_sha256"], "Independently reproduced all subsample fingerprints")

    sessions = columns(COMMON / "sessions.parquet", "player_id", "session_id", "first_event_position",
                       "last_event_position", "duration_ns", "eligible_round_count", "financial_only")
    links = [r for r in columns(COMMON / "session_links.parquet", "player_id", "transition_id", "from_session_id",
                                "to_session_id", "structurally_eligible") if r["structurally_eligible"]]
    players = columns(COMMON / "players.parquet", "player_id", "source_event_count")
    require([row["player_id"] for row in players] == roster, "Pilot common player order")
    require((sum(r["source_event_count"] for r in players), sum(r["eligible_round_count"] for r in sessions),
             len(sessions), pq.ParquetFile(COMMON / "gaming_blocks.parquet").metadata.num_rows,
             len(links), sum(r["financial_only"] for r in sessions))
            == (697402, 693343, 2083, 3231, 1807, 19), "Accepted structural counts")
    keys = {table: [(r["player_id"], r["session_id" if table.startswith("state") else "transition_id"])
                    for r in (sessions if table.startswith("state") else links)]
            for table in TABLES}
    widths = {"F0": (66, 117), "F1": (156, 213), "F1-GAME": (177, 240),
              "F2": (330, 330), "F3": (300, 400), "F4": (22, 22)}
    f2 = document(BASE / "f2-pilot-v1/derivation_statistics.json",
                  "335654996f073cef0a487e18c07c9f6125a63f050901e56fb3db9a62905b7a31")
    f3 = document(BASE / "f3-session-v1/comparative_analysis.json",
                  "0a70b2df81a71aa5dec6d27e740c7a9552b2551a7b205cd59394d604856c6fef")
    f3_vocabs = document(BASE / "f3-session-v1/frozen_vocabularies.json",
                         "2653a04021c9f48666026a8e6a118827d9afcbd6910e4ba24af5d1b086696eb7")
    f4 = document(BASE / "f4-session-v1/publication_summary.json",
                  "b44dfe77455d9959c698eace1d029214a58b5a30b1e8dc4469dcbcfad2efb6dd")
    f4_models = document(BASE / "f4-session-v1/freeze_summary.json",
                         "b62a3263cbf2f2d3d3e955c893c03e10f5dad976f5b37f81ed99d56e3fecec8f")
    pins = {variant: record["manifest_sha256"] for checkpoint in (f2["representations"], f3["representations"],
                                                                f4["published"])
            for variant, record in checkpoint.items()}
    pins |= {"F0": "a1f942f9327cabbab69e399023f50110ceee3cb9aff192f0de283844ba8a0e64",
             "F1": "0de6e8ec7743be1889b5b318d5b7399b9e4dce04348fcc506fab0bf9d506efaf", "F1-GAME": F1_GAME_PIN}
    require(len(pins) == 24 and pins == provenance["family_manifests"], "Exact family manifest inventory")
    dictionaries, artifacts = {}, 0
    family_hashes = {}
    for variant, fingerprint in pins.items():
        family_dir = directory(variant)
        accepted = document(family_dir / "provenance.json", fingerprint)
        require(accepted["locked_split_sha256"] == LOCK_PIN
                and accepted["common_generation"]["sha256"] == COMMON_PIN, "Family common and split identity")
        hashes = accepted["artifacts_sha256"]
        family_hashes[variant] = hashes
        for name, expected in hashes.items():
            require(digest(family_dir / name) == expected, "Published family payload digest")
            artifacts += 1
        dictionary = document(family_dir / "feature_dictionary.json", provenance["dictionary_sha256"][variant])
        require((len(dictionary["tables"]["states"]["fields"]) - 2,
                 len(dictionary["tables"]["transitions"]["fields"]) - 2) == widths.get(variant, widths[variant[:2]]),
                "Published predictor width")
        dictionaries[variant] = set()
        for table in TABLES:
            key = "session_id" if table.startswith("state") else "transition_id"
            table_path = family_dir / f"{table}.parquet"
            observed = columns(table_path, "player_id", key)
            require([(r["player_id"], r[key]) for r in observed] == keys[table], "Every ordered common row identity")
            actual_schema = pq.ParquetFile(table_path).schema_arrow.names
            expected_names = [field["name"] for field in dictionary["tables"][table]["fields"]]
            require(actual_schema == expected_names, "Independent Parquet schema/dictionary reconciliation")
            dictionaries[variant].update(expected_names)
        if variant.startswith("F3-"):
            require(document(family_dir / "vocabulary.json") == f3_vocabs["vocabularies"][variant]
                    and hashes["vocabulary.json"] == provenance["f3_vocabulary_sha256"][variant],
                    "Exact frozen F3 vocabulary and ordered motifs")
        if variant.startswith("F4-"):
            frozen = f4_models["variants"][variant]
            model = document(BASE / "f4-session-v1" / frozen["frozen_path"], frozen["frozen_sha256"])
            require(frozen["frozen_sha256"] == provenance["f4_model_sha256"][variant]
                    and model["selected_states"] == 2
                    and document(family_dir / "frozen_models.json") == model
                    and document(family_dir / "transformations.json") == model["transform"],
                    "Exact frozen F4 model, states and transform")
    require(f4_models["variants"]["F4-B1"]["status"] == "inconclusive", "F4-B1 diagnostic-only")
    for i in range(1, 5):
        a, b = (family_hashes[f"F3-B{i}{suffix}"] for suffix in ("", "-S"))
        require(all(a[name] == b[name] for name in ("vocabulary.json", *(t + ".parquet" for t in TABLES))),
                "Four F3 primary and sensitivity family payload equivalences")
    hist_binding = document(directory("F1-GAME") / "historical_context.json")
    hist_root = BASE / "f1-game-aware-v1/checkpoint"
    hist_manifest = document(hist_root / "manifest.json", hist_binding["checkpoint_manifest_sha256"])
    for file, checksum in hist_manifest["artifacts_sha256"].items():
        require(digest(hist_root / file) == checksum, "Game-aware F1 historical checkpoint preservation")
    history = pq.read_table(hist_root / "historical_context.parquet").to_pylist()
    require(len(history) == hist_binding["rows"], "Game-aware opportunity count")
    for name, artifact in manifest["artifacts"].items():
        require(digest(aggregate / name) == artifact["sha256"] and
                (aggregate / name).stat().st_size == artifact["bytes"], "Exact Phase A aggregate outputs")
    for name, expected in manifest["sources_sha256"].items():
        require(digest(ROOT / name) == expected, f"Phase A source binding differs: {name}")
    freeze = document(aggregate.parent / "frozen_candidates.json", manifest["frozen_candidates_sha256"])
    require(freeze["discovery_identity"] == provenance and freeze["sources_sha256"] == manifest["sources_sha256"],
            "Discovery freeze binds the identical sources and inputs")
    return (groups, subsamples, sessions, links, keys, dictionaries, history, freeze,
            {"accepted_payloads": artifacts, "preserved_paths": len(past), "families": len(pins),
             "ordered_common_keys": len(pins) * sum(map(len, keys.values())), "history_opportunities": len(history)})


def finite(value):
    return value is not None and isfinite(value)


def conditional(value, name):
    return finite(value) and {
        "all": lambda: True, "nonzero": lambda: value != 0,
        "positive": lambda: value > 0, "negative": lambda: value < 0,
    }[name]()


def estimates(rows, percentiles):
    ordered = sorted((float(x), account) for account, x in rows)
    if not ordered:
        return {method: {str(q): None for q in percentiles} for method in ("observation", "account")}
    count = Counter(account for _, account in ordered)
    weighted, mass = [], Fraction(0)
    for value, player in ordered:
        mass += Fraction(1, count[player])
        weighted.append((value, mass))
    equal_obs, equal_accounts = {}, {}
    for percentile in percentiles:
        scaled_rank = Fraction((len(ordered) - 1) * percentile, 100)
        below = int(scaled_rank)
        p = scaled_rank - below
        low, high = ordered[below][0], ordered[min(below + 1, len(ordered) - 1)][0]
        equal_obs[str(percentile)] = float((1 - p) * Fraction(low) + p * Fraction(high))
        target = Fraction(len(count) * percentile, 100)
        equal_accounts[str(percentile)] = next(value for value, cumulative in weighted if cumulative >= target)
    return {"observation": equal_obs, "account": equal_accounts}


def label(value, rule):
    if not finite(value) or rule["threshold"] is None:
        return None
    return COMPARE[rule["operator"]](value, rule["threshold"])


def counts(rows, rule):
    outcomes = [(acc, label(value, rule)) for acc, value in rows]
    yes = [(acc, mark) for acc, mark in outcomes if mark is True]
    no = [(acc, mark) for acc, mark in outcomes if mark is False]
    unknown = [(acc, mark) for acc, mark in outcomes if mark is None]
    resolved = yes + no
    opportunities = Counter(acc for acc, _ in resolved)
    positives = Counter(acc for acc, _ in yes)
    return {
        "total": len(rows), "positive": len(yes), "negative": len(no), "unresolved": len(unknown),
        "evaluable": len(resolved), "evaluability": len(resolved) / len(rows) if rows else None,
        "positive_prevalence": len(yes) / len(resolved) if resolved else None,
        "negative_prevalence": len(no) / len(resolved) if resolved else None,
        "equal_account_positive_prevalence": (
            sum(positives[acc] / count for acc, count in opportunities.items()) / len(opportunities)
            if opportunities else None
        ),
        "accounts": len({acc for acc, _ in rows}), "evaluable_accounts": len(opportunities),
        "positive_accounts": len(positives), "negative_accounts": len({acc for acc, _ in no}),
        "unresolved_accounts": len({acc for acc, _ in unknown}),
    }


def compare_reductions(observed, expected, message):
    for name, value in expected.items():
        if isinstance(value, float):
            close(observed[name], value, f"{message}: {name}")
        else:
            require(observed[name] == value, f"{message}: {name}")


def support_case(values, *conditions):
    return [value if all(flags) else None for value, flags in zip(values, zip(*conditions, strict=True), strict=True)]


def independently_derived(markers, sessions, links, history):
    session_map = {(r["player_id"], r["session_id"]): i for i, r in enumerate(sessions)}
    origin = [session_map[r["player_id"], r["from_session_id"]] for r in links]
    destination = [session_map[r["player_id"], r["to_session_id"]] for r in links]
    state_keys = [(r["player_id"], r["session_id"]) for r in sessions]
    link_keys = [(r["player_id"], r["transition_id"]) for r in links]
    derivations = {}
    for marker_id, marker in markers.items():
        variant, scope, concept, funding, *suffix = marker_id.split(".")
        if scope == "history" and ".prior" in marker_id:
            continue
        src = marker["source"]
        key = state_keys if scope == "state" else link_keys
        table = "states" if scope == "state" else "transitions"
        if variant == "F0" and scope == "state":
            if concept == "LONG_SESSION":
                values = [row["duration_ns"] / 1e9 for row in sessions]
            else:
                rounds = vector(variant, table, src[1])
                minimum = 5 if suffix and suffix[-1] == "min5" else 1
                if concept == "HIGH_PLAY_INTENSITY":
                    values = [(60e9 * n / r["duration_ns"] if n >= minimum and r["duration_ns"] else None)
                              for n, r in zip(rounds, sessions, strict=True)]
                else:
                    values = [float(x) if x is not None and n >= minimum else None
                              for x, n in zip(vector(variant, table, src[0]), rounds, strict=True)]
        elif variant == "F0" and scope == "transition":
            if len(src) == 2 and src[0].endswith("session_duration_seconds"):
                values = []
                for left, right in zip(*(vector(variant, table, col) for col in src), strict=True):
                    if not finite(left) or not finite(right):
                        values.append(None)
                    else:
                        axes = marker["rule_thresholds"]
                        comparison = lambda val, rule: val >= rule["value"] if rule["operator"] == ">=" else val <= rule["value"]
                        values.append(int(comparison(left, axes[0]) and comparison(right, axes[1])))
            elif concept.startswith("SESSION_DURATION_"):
                values = vector(variant, table, src[0])
            else:
                rounds = vector(variant, "states", src[1])
                values = support_case(vector(variant, table, src[0]), [rounds[a] > 0 and rounds[b] > 0
                                                                     for a, b in zip(origin, destination, strict=True)])
        elif variant == "F1" and scope == "state" and concept in {"BIG_WIN", "LOSS_STREAK"}:
            field, opportunity = src[:2]
            history_evidence = vector(variant, "state_coverage", opportunity)
            values = [(int(value > 0) if concept == "BIG_WIN" else value) if available else None
                      for value, available in zip(vector(variant, table, field), history_evidence, strict=True)]
        elif variant == "F1" and "AFTER_LOSS" in concept:
            coverage = "state_coverage" if scope == "state" else "transition_coverage"
            value = vector(variant, table, src[0])
            cutoff = int(suffix[0].removeprefix("prefix")) if suffix else 1
            bonus = "BONUS_CREDIT" in concept
            if scope == "state":
                run_counts = vector(variant, table, src[1])
                if bonus:
                    missing = [bool(a or b) for a, b in zip(vector(variant, coverage, "bonus_balance_missing_amount_count"),
                                                           vector(variant, coverage, "bonus_balance_ambiguous_classification_count"),
                                                           strict=True)]
                else:
                    missing = [False] * len(value)
                association = "bonus_credit" if bonus else "deposit"
                mean = vector(variant, table, f"{funding}_{association}_after_loss_mean_loss_run_length")
                longest = vector(variant, table, f"{funding}_max_observed_loss_run")
                values = []
                for n, loss, m, max_, incomplete in zip(value, run_counts, mean, longest, missing, strict=True):
                    if n and (cutoff == 1 or m > cutoff - 1):
                        observed = 1
                    elif not loss or incomplete:
                        observed = None
                    elif n == 0 or max_ < cutoff or (n == 1 and m <= cutoff - 1):
                        observed = 0
                    else:
                        observed = None
                    values.append(observed)
            else:
                terminal_funding = vector(variant, coverage, "terminal_funding")
                missing = vector(variant, coverage, "prefix_bonus_missing_count")
                length = vector(variant, table, src[1])
                values = []
                for n, f, m, run in zip(value, terminal_funding, missing, length, strict=True):
                    if f != funding or n is None:
                        observed = None
                    elif n:
                        observed = int(cutoff == 1 or run >= cutoff)
                    elif bonus and m:
                        observed = None
                    else:
                        observed = 0
                    values.append(observed)
        elif variant == "F1" and concept.startswith("PACE_"):
            paired = vector(variant, "states", src[1])
            supported = ([count > 0 for count in paired] if scope == "state" else
                         [paired[a] > 0 and paired[b] > 0 for a, b in zip(origin, destination, strict=True)])
            values = support_case(vector(variant, table, src[0]), supported)
        elif variant in {"F1", "F1-GAME"} and concept.startswith("POST_") and (
            suffix and suffix[-1].startswith("min")
        ):
            minimum = int(suffix[-1][3:])
            count_table = "state_coverage" if variant == "F1-GAME" else "states"
            coverage = vector(variant, count_table, src[1])
            values = support_case(vector(variant, table, src[0]), [n >= minimum for n in coverage])
        elif variant == "F1-GAME" and scope == "state" and concept.startswith("CROSS_GAME_STAKE_"):
            pairs, unavailable, confirmed, missing = (vector(variant, "state_coverage", column) for column in src[:4])
            joint_missing = (vector(variant, "state_coverage", src[2].rsplit("both_", 1)[0] + "unavailable")
                             if "min5pairs" in suffix else [0] * len(pairs))
            minimum = 5 if "min5pairs" in suffix else 1
            values = [None if opportunities - missing_joint < minimum else
                      1 if yes else 0 if not missing_stake and not unresolved else None
                      for opportunities, missing_stake, yes, unresolved, missing_joint in
                      zip(pairs, unavailable, confirmed, missing, joint_missing, strict=True)]
        elif variant == "F1-GAME" and scope == "state" and concept.startswith("SAME_GAME_STAKE_"):
            pairs, confirmed, missing = (vector(variant, "state_coverage", column) for column in src[:3])
            minimum = 5 if "min5pairs" in suffix else 1
            values = [None if n - m < minimum else 1 if yes else 0 if not m else None
                      for n, yes, m in zip(pairs, confirmed, missing, strict=True)]
        elif variant == "F1-GAME" and scope == "state" and concept == "GAME_SWITCH":
            same, cross = (vector(variant, "state_coverage", column) for column in src)
            values = [1 if different else 0 if matching_game else None
                      for matching_game, different in zip(same, cross, strict=True)]
        elif variant == "F1-GAME" and scope == "state" and concept == "OBSERVED_STAKE_MOVEMENT":
            evidence = [vector(variant, "state_coverage", field) for field in src]
            values = [1 if si or sd or ci or cd else 0 if (sp or cp) and not (sm or cm) else None
                      for si, sd, sp, sm, ci, cd, cp, cm in zip(*evidence, strict=True)]
        elif variant == "F1-GAME" and scope == "state" and suffix and suffix[-1] == "any_positive":
            positive, complete, triggers = (vector(variant, "state_coverage", field) for field in src)
            values = [1 if yes else (0 if observed and compare == observed else None)
                      for yes, compare, observed in zip(positive, complete, triggers, strict=True)]
        elif variant == "F1-GAME" and scope == "transition":
            coverage = "transition_coverage"
            if concept == "GAME_COMPOSITION_SHIFT":
                left, right = (vector(variant, coverage, column) for column in src[1:3])
                values = support_case(vector(variant, table, src[0]), [a > 0 and b > 0 for a, b in zip(left, right, strict=True)])
            else:
                valid, left, right, common, l_share, r_share = (vector(variant, coverage, column) for column in src[1:])
                minimum = int(suffix[0].removeprefix("share")) / 100 if suffix else 0
                values = support_case(vector(variant, table, src[0]), [
                    positive and a > 0 and b > 0 and shared > 0 and before >= minimum and after >= minimum
                    for positive, a, b, shared, before, after in zip(valid, left, right, common, l_share, r_share, strict=True)
                ])
        elif variant == "F1-GAME" and scope == "history":
            context, _, _ = suffix
            pred, complete, *_ = src
            evidence = [r for r in history if r["scope"] == context]
            key = [(r["player_id"], r["observation_id"], r["comparison_ordinal"]) for r in evidence]
            values = [r[pred] if r["funding"] == funding and r["prior_count"] >= 20 and r[complete] else None for r in evidence]
        elif variant.startswith("F2-"):
            stem = src.split(";", 1)[0].split(".", 1)[1].removeprefix("abs_change__")
            count = vector(variant, "state_coverage", f"contributing_runs__{stem}")
            minimum = int(suffix[0][3:-4])
            if scope == "state":
                values = support_case(vector(variant, table, stem), [n >= minimum for n in count])
            else:
                mask = vector(variant, "transition_coverage", f"availability__{stem}")
                values = support_case(vector(variant, table, "abs_change__" + stem),
                                      [m == 3 and count[a] >= minimum and count[b] >= minimum
                                       for m, a, b in zip(mask, origin, destination, strict=True)])
        elif variant.startswith("F3-"):
            motif_id = marker["motif"]["id"]
            minimum = int(re.search(r"min(\d+)starts", marker_id)[1])
            confirmed = vector(variant, "state_coverage", f"{motif_id}_evaluable_starts")
            unresolved = vector(variant, "state_coverage", f"{motif_id}_unresolved_starts")
            starts = vector(variant, "state_coverage", f"{motif_id}_structural_starts")
            value = vector(variant, "states", f"{motif_id}_presence")
            verify_min = minimum if scope == "state" else 1
            presence = [int(v) if v is not None and n >= verify_min else None
                        for v, n in zip(value, starts, strict=True)]
            for score, n, known, unknown in zip(value, starts, confirmed, unresolved, strict=True):
                require(score in (0, 1, None) and (score != 0 or n > 0 and unknown == 0)
                        and (score != 1 or known > 0), "F3 presence opportunity semantics")
            if scope == "state":
                values = presence
            else:
                want = (0, 1) if concept == "MOTIF_APPEARANCE" else (1, 0)
                values = [int((presence[a], presence[b]) == want)
                          if presence[a] is not None and presence[b] is not None and
                          starts[a] >= minimum and starts[b] >= minimum else None
                          for a, b in zip(origin, destination, strict=True)]
        elif variant in {"F4-A1", "F4-A2", "F4-B2"}:
            col = src.split(";", 1)[0].split(".", 1)[1].removesuffix("_change")
            eligible = vector(variant, "state_coverage", "eligible_rounds")
            modeled = vector(variant, "state_coverage", "modeled_rounds")
            edges = vector(variant, "state_coverage", "within_fragment_edges")
            pure = vector(variant, "state_coverage", f"{funding}_eligible_rounds") if funding in {"real", "bonus"} else eligible
            reference = vector(variant, "states", col)
            n_min = marker["minimum_modeled_rounds"]
            half = marker["minimum_eligible_round_fraction"]
            supported = [value is not None and n > 0 and count == n and m >= n_min
                         and (half is None or 2 * m >= n) and (col != "f4__switch_rate" or edge >= 4)
                         for value, n, count, m, edge in zip(reference, eligible, pure, modeled, edges, strict=True)]
            if col == "f4__switch_rate":
                numerator = vector(variant, "states", "f4__switch_count")
                for rate, changes, edge in zip(reference, numerator, edges, strict=True):
                    close(rate, (changes / edge) if edge else None, "Frozen model Viterbi switch numerator and denominator")
            if scope == "state":
                values = support_case(reference, supported)
            else:
                values = [reference[b] - reference[a] if supported[a] and supported[b] else None
                          for a, b in zip(origin, destination, strict=True)]
        else:
            continue
        derivations[marker_id] = dict(zip(key, (float(x) if finite(x) else None for x in values), strict=True))

    # Calculate expanding strictly prior eligible-session medians from the independently derived base descriptors.
    chronological = sorted(sessions, key=lambda r: (r["player_id"], r["first_event_position"]))
    for marker_id, marker in markers.items():
        if marker["scope"] != "history" or ".prior" not in marker_id:
            continue
        name, minimum, kind = marker_id.rsplit(".", 2)
        baseline = derivations[name.replace(".history.", ".state.")]
        prior = defaultdict(list)
        values = {}
        for row in chronological:
            key = row["player_id"], row["session_id"]
            seen, current = prior[key[0]], baseline[key]
            delta = None
            if current is not None:
                if len(seen) >= int(minimum[5:]):
                    ref = median(seen)
                    delta = (current - ref) if kind == "absolute" else ((current - ref) / ref if ref > 0 else None)
                seen.append(current)
            values[key] = delta
        derivations[marker_id] = values
    return derivations


def check_dictionary(markers, schemas, histories, freeze, registry, model_pins):
    outcomes = {"selfexclusevon", "balance_after", "activation_id", "outcome", "target"}
    history_fields = set(histories[0])
    compared = 0
    for ident, row in markers.items():
        require(ident == row["marker_id"] and row["approval_status"] == "proposed",
                "Dictionary identity and provisional status")
        require(row["scope"] in {"state", "transition", "history"} and
                row["key_columns"][:1] == ["player_id"] and row["definition_version"] and row["owner_decision"],
                "Observation scope and decision metadata")
        require(freeze["markers"][ident]["definition_sha256"] == sha256(
            (json.dumps(row, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()).hexdigest(),
            "Immutable dictionary definition before application scoring")
        if "frozen_model_sha256" in row:
            require(row["frozen_model_sha256"] == model_pins[row["representation"]], "Marker-model identity")
        unsupported = not freeze["markers"][ident]["candidates"]
        if unsupported:
            continue
        variant = ident.split(".")[0]
        source = row["source"]
        if isinstance(source, list):
            if variant == "F1-GAME" and row["scope"] == "history":
                names = history_fields
            else:
                names = schemas[variant]
        else:
            source = re.findall(r"(?:states|transitions|state_coverage|transition_coverage)\.(\w+)", source)
            names = schemas[variant]
        require(source and set(source) <= names and not {s.casefold() for s in source} & outcomes,
                f"Authentic behavioral predictor or evidence mapping: {ident}")
        compared += len(source)
        for rule in freeze["markers"][ident]["candidates"]:
            emitted = registry[rule["candidate_id"]]
            require(all(emitted[key] == val for key, val in rule.items()) and emitted["approval_status"] == "proposed",
                    "Application registry uses frozen discovery thresholds and rule identities")
    return compared


def verify_statistics(derived, markers, groups, subsamples, coverage, registry, freeze):
    checked = Counter()
    for ident, key_values in derived.items():
        marker = markers[ident]
        data = {name: [(key[0], value) for key, value in key_values.items() if key[0] in accounts]
                for name, accounts in groups.items()}
        for name, rows in data.items():
            evidence = coverage[ident][name]
            finite_rows = [(account, x) for account, x in rows if finite(x)]
            valid = [value for _, value in finite_rows]
            expected = {"total": len(rows), "finite": len(valid), "zeros": valid.count(0),
                        "positive": sum(v > 0 for v in valid), "negative": sum(v < 0 for v in valid),
                        "unique_finite": len(set(valid)), "null": len(rows) - len(valid),
                        "constant": len(set(valid)) == 1, "all_null": not valid,
                        "contributing_accounts": len({a for a, _ in finite_rows}),
                        "represented_accounts": len({a for a, _ in rows})}
            compare_reductions(evidence["structure"], expected, f"Distribution of {ident} in {name}")
            checked["descriptor_partition_structures"] += 1
            if not marker.get("calibrate"):
                continue
            for slice_name, result in evidence["slices"].items():
                conditioned = [(a, v) for a, v in rows if conditional(v, slice_name)]
                require(result["observations"] == len(conditioned) and result["accounts"] == len({a for a, _ in conditioned}),
                        "Correct distinct observation and contributing-account counts in conditioning slice")
                percentiles = sorted(map(int, result["quantiles"]["account"]))
                expected = estimates(conditioned, percentiles)
                for method, estimates_ in expected.items():
                    for target, threshold in estimates_.items():
                        close(result["quantiles"][method][target], threshold, f"Weighted quantile {ident} {name} {slice_name} {method} {target}")
                        checked["independent_quantiles"] += 1

        rules = freeze["markers"][ident]["candidates"]
        discovery = data["discovery"]
        condition = marker.get("conditioning", "all")
        conditioned = [(a, v) for a, v in discovery if conditional(v, condition)]
        quantile_levels = sorted({rule["percentile"] for rule in rules if rule["class"] == "population"})
        cutoff = estimates(conditioned, quantile_levels)
        replicated = [[(a, v) for a, v in discovery if a in subset] for subset in subsamples]
        replicated_fit = [[(a, v) for a, v in rows if conditional(v, condition)] for rows in replicated]
        replicated_quantiles = [estimates(rows, quantile_levels) for rows in replicated_fit]
        for rule in rules:
            candidate = registry[rule["candidate_id"]]
            for name, rows in data.items():
                compare_reductions(candidate[name], counts(rows, rule), f"{ident} {name} {rule['candidate_id']}")
                tie = None if rule["threshold"] is None else sum(v == rule["threshold"] for _, v in rows)
                require(candidate["exact_threshold_ties"][name] == tie, f"Exact finite threshold ties: {ident}")
            checked["independent_candidate_rules"] += 1
            if rule["class"] != "population":
                continue
            method, p = rule["weighting"], str(rule["percentile"])
            close(rule["threshold"], cutoff[method][p], f"Calibration excludes internal application: {ident}")
            require(not (rule["threshold"] == 0 and rule["operator"] == ">="),
                    "Zero threshold guard on inclusive fitted candidate")
            stability = candidate["stability"]
            sampled = []
            full_prevalence = []
            fixed_coverages = []
            for record, sample, fit, expected_q in zip(stability["replicates"], replicated, replicated_fit,
                                                        replicated_quantiles, strict=True):
                expected = expected_q[method][p]
                close(record["threshold"], expected, "Independently fitted deterministic subsample threshold")
                r_q = record["threshold"]
                use = r_q is not None and (r_q != 0 or rule["operator"] != ">=")
                require(record["usable"] == use and record["fit_observations"] == len(fit)
                        and record["fit_accounts"] == len({a for a, _ in fit}), "Subsample support and usability")
                fitted_rule = rule | {"threshold": r_q if use else None}
                compare_reductions(record["subsample"], counts(sample, fitted_rule), "Subsample threshold prevalence")
                compare_reductions(record["full_discovery"], counts(discovery, fitted_rule), "Transferred subsample cutoff to full discovery")
                fixed = counts(sample, rule)["evaluability"]
                close(record["fixed_rule_subsample_evaluability"], fixed,
                      "Full discovery rule's evaluability on subsample")
                if fixed is not None:
                    fixed_coverages.append(fixed)
                if use:
                    sampled.append(r_q)
                    full_prevalence.append(record["full_discovery"]["positive_prevalence"])
                checked["independent_stability_replicates"] += 1
            require(stability["usable_subsamples"] == len(sampled)
                    and stability["threshold_range"] == ([min(sampled), max(sampled)] if sampled else None)
                    and stability["full_discovery_prevalence_range"] ==
                    ([min(full_prevalence), max(full_prevalence)] if full_prevalence else None),
                    "Population threshold stability range and counts")
            require(stability["fixed_rule_evaluability_range"] ==
                    ([min(fixed_coverages), max(fixed_coverages)] if fixed_coverages else None), "Fixed-rule coverage stability")
            close(stability["threshold_sd"], stdev(sampled) if len(sampled) > 1 else None,
                  "Threshold dispersion over usable subsamples")
            flags = set()
            if len({account for account, _ in conditioned}) < 10:
                flags.add("fewer_than_ten_calibration_accounts")
            if len(sampled) < 8:
                flags.add("fewer_than_eight_usable_subsamples")
            if len({value for _, value in conditioned}) < 2:
                flags.add("fewer_than_two_distinct_calibration_values")
            if full_prevalence and max(full_prevalence) - min(full_prevalence) > 0.10:
                flags.add("prevalence_range_above_ten_percentage_points")
            require(flags == set(stability["flags"]), "Independent stability flag calculation")
    return checked


def pair_expected(left, right, l_rule, r_rule, group):
    joint = [(label(val, l_rule), label(right[key], r_rule)) for key, val in left.items()
             if key[0] in group and key in right]
    categories = Counter((a, b) for a, b in joint if a is not None and b is not None)
    n = sum(categories.values())
    both, left_only, right_only = (categories[(True, True)], categories[(True, False)], categories[(False, True)])
    neither = categories[(False, False)]
    a, b = both + left_only, both + right_only
    union = both + left_only + right_only
    denominator = sqrt(a * b * (n - a) * (n - b))
    return {
        "jointly_evaluable": n, "left_positive": a, "right_positive": b, "both_positive": both,
        "left_only_positive": left_only, "right_only_positive": right_only, "both_negative": neither,
        "joint_positive_prevalence": both / n if n else None, "positive_jaccard": both / union if union else None,
        "binary_agreement": (both + neither) / n if n else None,
        "phi": (n * both - a * b) / denominator if denominator else None,
        "identical_on_common_support": bool(n and left_only == right_only == 0),
    }


def verify_pairwise(aggregate, markers, registry, derived, groups):
    comparisons = Counter()
    independent_quota = Counter()
    with (aggregate / "cooccurrence.jsonl").open() as handle:
        for line in handle:
            row = json.loads(line)
            l_rule, r_rule = registry[row["left"]], registry[row["right"]]
            left, right = l_rule["marker_id"], r_rule["marker_id"]
            lh, rh = markers[left], markers[right]
            scope = row["scope"]
            require(lh["scope"] == rh["scope"] == scope and
                    row["comparison_scope"] == lh.get("comparison_scope", scope) == rh.get("comparison_scope", scope)
                    and row["key_columns"] == lh["key_columns"] == rh["key_columns"], "Independent co-occurrence scope validation")
            cross = lh["family"] != rh["family"]
            require(row["within_family"] == (not cross), "Cross-family classification")
            comparisons["pairwise_rows"] += 1
            stratum = (scope, cross)
            if left in derived and right in derived and independent_quota[stratum] < 25:
                independent_quota[stratum] += 1
                for part, selection in groups.items():
                    expected = pair_expected(derived[left], derived[right], l_rule, r_rule, selection)
                    compare_reductions(row[part], expected, f"Independently reproduced {scope} {part} co-occurrence")
                    comparisons["independent_pairwise_partitions"] += 1
            for part in groups:
                result = row[part]
                n, x, y, q = (result[k] for k in ("jointly_evaluable", "left_only_positive",
                                                 "right_only_positive", "both_positive"))
                require(n == x + y + q + result["both_negative"], "Exhaustive pairwise-complete outcomes")
                if result["declared_mutually_exclusive"]:
                    require(q == 0, "Directional mutual exclusion")
                    comparisons["declared_exclusive_partitions"] += 1
                close(result["positive_jaccard"], q / (x + y + q) if x + y + q else None,
                      "Pairwise-complete positive overlap")
    return comparisons


def synthetic_chronology():
    # Exercise the Phase A routine only as the system under test. Expected values are direct hand calculations.
    import pandas as pd
    from audit.marker_phase_a_stats import chronological_references

    histories = [("a", "before", 0, 1, 2.), ("a", "unknown", 2, 3, None),
                 ("a", "later", 7, 8, 10.), ("b", "foreign", 4, 5, 700.), ("a", "current", 10, 11, 12.)]

    def compile_rows(rows):
        frame = pd.DataFrame(rows, columns=("player_id", "session_id", "first_event_position",
                                            "last_event_position", "statistic"))
        frame = frame.set_index(["player_id", "session_id"])
        return chronological_references(frame.pop("statistic"), frame, minima=(2,))

    base = compile_rows(histories)
    future = compile_rows([("a", "future", 20, 21, 1e6)] + histories[::-1])
    expected = base.loc[("a", "current")]
    require(expected["prior_count"] == 2 and expected["median"] == 6 and expected["delta"] == 6
            and expected["relative"] == 1, "Prior references exclude current, other accounts, and missing earlier observations")
    pd.testing.assert_frame_equal(base, future.loc[base.index])
    # The original accepted game-aware oracle already verifies forward sorting, exact arithmetic and source-order ties.
    # An independent case checks that preload of future stake coordinates cannot enter an earlier frozen reference.
    from decimal import Decimal
    from types import SimpleNamespace
    from gambling_research.features.f1_game_history import Destination, historical_context
    from gambling_research.features.f1_inputs import Round, Session

    def rounds(positions, stakes, block, funding):
        return tuple(Round(p, p, 0, funding, Decimal(stake), Decimal(0), block)
                     for p, stake in zip(positions, stakes, strict=True))

    def session(name, *blocks):
        return Session("a", name, blocks[0][0].position, blocks[-1][-1].position, 0, 0,
                       "scope", "scope", 60, blocks, ())

    old = rounds(range(20), range(2, 42, 2), "old", "REAL")
    incompatible = rounds([20], [10_000], "incompatible", "BONUS")
    origin, current = rounds([21, 22], [1, 45], "current", "REAL")
    rest = rounds([23, 24, 25, 26], [41, 42, 43, 44], "current", "REAL")
    later = rounds([27], [10_000], "future", "REAL")
    games = {**dict.fromkeys(range(28), "G"), 21: "H"}
    comparison = SimpleNamespace(same_game=False, delta_eur=44, relative=44, direction=1,
                                 threshold_status=lambda policy: "both")
    dest = Destination("adjacent_switch", "s2", origin, current, comparison)
    cohorts = (session("s1", old, incompatible), session("s2", (origin, current, *rest)))
    checkpoint, = historical_context(cohorts, games, [dest], Decimal("0.50"))
    appended, = historical_context(cohorts + (session("s3", later),), games, [dest], Decimal("0.50"))
    require(checkpoint == appended and checkpoint["prior_count"] == 20
            and checkpoint["prior_median_eur"] == 10.5 and checkpoint["prior_p95_eur"] == 19.05
            and checkpoint["rounds_5_median_eur"] == 21.5 and checkpoint["rounds_10_complete"] is False,
            "Game-aware reference and persistence under later append and funding-incompatible prior observations")
    return 2


def documentation():
    files = [ROOT / name for name in ("README.md", "README_AGENTS.md", "docs/research_status.md",
                                      "docs/research_decisions.md", "docs/behavioral_marker_design.md",
                                      "docs/f1_game_aware_implementation_report.md",
                                      "docs/behavioral_marker_threshold_analysis.md", "docs/behavioral_marker_owner_decisions.md")]
    paths, unresolved = 0, []
    for path in files:
        if not path.is_file():
            unresolved.append(str(path.relative_to(ROOT)))
            continue
        for url in re.findall(r"\]\(([^ )]+)\)", path.read_text()):
            if "://" in url or url.startswith("mailto:"):
                continue
            target, _, anchor = url.partition("#")
            resolved = (path.parent / target).resolve() if target else path
            if not resolved.exists():
                unresolved.append(f"{path.relative_to(ROOT)} -> {url}")
            elif anchor and resolved.suffix == ".md" and re.match(r"^[a-z0-9-]+$", anchor):
                headings = re.findall(r"^#{1,6} +(.+)$", resolved.read_text(), flags=re.M)
                slugs = [re.sub(r"[^\w\s-]", "", h.lower()).replace(" ", "-") for h in headings]
                if anchor not in slugs:
                    unresolved.append(f"{path.relative_to(ROOT)} -> {url}")
            paths += 1
    readme = files[0].read_text()
    research = files[1].read_text()
    require("game-aware F1 experiment as a separate candidate alongside the original control" in readme
            and "audit.behavioral_marker_phase_a" in readme and "gambling_research.runtime" in readme,
            "Root README acceptance, artifact flow and verified runtime entry point")
    comparative = research.split("### Comparative evaluation (later)", 1)[1].split("## 8.", 1)[0]
    require(all(concept in comparative for concept in
                ("F0 Aggregated Statistics", "F1 Hand-crafted Behavioral Features",
                 "F2 Time Series Feature Extraction", "F3 Sequential Pattern Mining", "F4 Hidden Markov Models"))
            and "supplementary" in comparative, "Five independent primary experiments with supplementary combinations")
    require("Phase B implementation and verification after separate authorization" in research
            and "future `artifacts/` archive" in research, "Phase B authorization and deferred release cleanup")
    return {"local_links_checked": paths, "unresolved_local_links": sorted(set(unresolved)),
            "acceptance_reader_and_stage_handoffs_verified": True}


def verify_cards(aggregate, markers, registry, freeze, coverage):
    cards = document(aggregate / "decision_cards.json")
    require(set(cards) == set(markers), "Every definition has an owner decision card")
    for ident, card in cards.items():
        marker = markers[ident]
        rules = freeze["markers"][ident]["candidates"]
        require(card["definition"] == marker and card["candidate_ids"] == [rule["candidate_id"] for rule in rules]
                and card["disposition_evidence"], "Complete decision card definition and links")
        detail = coverage.get(ident, {})
        require(card["availability_counts"] == {name: stats["structure"] for name, stats in detail.items()},
                "Decision card contains the verified availability and support")
        chosen = card["reference_candidate"]
        if chosen:
            require(chosen == registry[chosen["candidate_id"]] and chosen["reporting_reference"],
                    "Owner reporting reference uses the authenticated threshold evidence")
        discovered = detail.get("discovery", {}).get("structure")
        if discovered and discovered["all_null"]:
            require(card["proposed_disposition"] == "Insufficient support", "Sparse decision card gates")
        if discovered and 0 < discovered["contributing_accounts"] < 10:
            require(card["proposed_disposition"] == "Defer pending larger Training calibration",
                    "Thin discovery accounts defer calibration")
    return len(cards)


def run(aggregate):
    manifest = document(aggregate / "manifest.json")
    (groups, subsets, sessions, links, _, schemas, history, freeze, preserved) = authenticate(aggregate, manifest)
    markers = document(aggregate / "marker_dictionary.json")["markers"]
    registry = document(aggregate / "threshold_registry.json")["candidates"]
    coverage = document(aggregate / "coverage_distributions.json")
    verified_columns = check_dictionary(markers, schemas, history, freeze, registry,
                                        manifest["input_provenance"]["f4_model_sha256"])
    derived = independently_derived(markers, sessions, links, history)
    arithmetic = verify_statistics(derived, markers, groups, subsets, coverage, registry, freeze)
    pairwise = verify_pairwise(aggregate, markers, registry, derived, groups)
    cards = verify_cards(aggregate, markers, registry, freeze, coverage)
    require(len(markers) == manifest["definitions"] and len(registry) == manifest["candidate_rules"]
            and pairwise["pairwise_rows"] == manifest["cooccurrence_pairs"], "Aggregate counts match record inventory")
    return {
        "status": "verified_with_minor_traceability_note",
        "findings": [{
            "severity": "minor",
            "scope": "Four REAL and BONUS F1 cross-game primary five-comparable-pair definitions.",
            "reference": "audit/marker_candidates_f01.py:484",
            "observation": "The inherited source list names direction-specific unavailable counts; the support experiment uses the total unavailable count.",
            "independent_verification": "The oracle recovered five-pair eligibility using cross-game pairs minus total primary unavailable pairs and matched all discovery and application counts.",
            "impact": "A source-list traceability omission. Exact evidence is available in the supporting coverage and analytical documentation.",
        }],
        "correction_reverification": {
            "observed_exclusivity_for_directional_and_same_motif_pairs": True,
            "sparse_discovery_card_dispositions": True,
            "meaningful_inclusive_lower_zero_and_upper_zero_guard": True,
            "five_pair_sensitivity": True,
        },
        "review_scope": {
            "artifact_preservation": preserved,
            "ordered_discovery_application_populations": [len(groups[x]) for x in ("discovery", "application")],
            "independently_reconstructed_discovery_subsamples": len(subsets),
            "published_source_column_references": verified_columns,
            "independently_derived_markers": len(derived),
            "arithmetic_checks": dict(arithmetic), "pairwise_checks": dict(pairwise),
            "hand_derived_append_cases": synthetic_chronology(), "documentation_links": documentation(),
            "owner_decision_cards_verified": cards,
        },
        "verified_aggregate_manifest_sha256": digest(aggregate / "manifest.json"),
        "verified_freeze_sha256": manifest["frozen_candidates_sha256"],
        "oracle_sha256": digest(Path(__file__)),
        "limitations": [
            "Published state/transition descriptors and the verified game-aware history ledger are source truth for this Phase A audit.",
            "Semantic review covered all family mappings. Independent arithmetic replay covers every executable definition and a stratified sample of paired computations.",
            "No raw histories, accepted family extraction, catch22 backend, motif discovery or HMM training were invoked.",
            "Disjoint internal application checks measure previously explored Training data.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aggregate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.aggregate.resolve())
    with args.out.open("x", encoding="utf-8") as handle:
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False), file=handle)
    print(json.dumps(result["review_scope"], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
