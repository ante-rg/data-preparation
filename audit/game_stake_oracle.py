"""Independently replay stake changes and destination-game histories on a locked Training subset."""

import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import io
import json
from math import isclose, isnan
from pathlib import Path
from time import monotonic
import tomllib

from audit.f0_session_oracle import (
    COMMON, COMMON_SHA, FUNDINGS, FX_PATH, FX_SHA, LOCK, LOCK_SHA, RESTRICTED, ROOT, ROSTER_SHA,
    Source, checked_bytes, policy, read_json, require, verified_table,
)


F2 = RESTRICTED / "f2-pilot-v1"
F2_DERIVATION_SHA = "335654996f073cef0a487e18c07c9f6125a63f050901e56fb3db9a62905b7a31"
F2_CACHE_SHA = "ffc72617f9796436d46096993e99778fbd88259a797038b12e8e3a9b18608053"
BANDS = tuple(map(Fraction, (".20", ".50", "1", "2", "5", "10")))
ABSOLUTE = tuple(map(Fraction, (".10", ".20", ".50", "1", "2", "3", "5", "10")))
RELATIVE = tuple(map(Fraction, (".10", ".25", ".50", "1", "1.50", "2")))
QUANTILES = tuple(map(Fraction, (".25", ".50", ".75", ".90", ".95")))
WINDOWS = (1, 5, 10)


def verify_preconditions():
    common_dir = (COMMON / ".current").resolve(strict=True)
    manifest = read_json(common_dir / "provenance.json", COMMON_SHA)
    lock = read_json(LOCK / "manifest.json", LOCK_SHA)
    roster = read_json(RESTRICTED / "pilot-v1/pilot_roster.json", ROSTER_SHA)
    selected = roster["selected_player_ids"]
    locked = {item["player_id"]: item["split"] for item in verified_table(LOCK, "splits", lock).to_pylist()}
    accounts = {item["player_id"]: item for item in read_json(
        LOCK / "roster.json", lock["artifacts_sha256"]["roster.json"])["accounts"]}
    common = {table: verified_table(common_dir, table, manifest).to_pylist()
              for table in ("players", "sessions", "gaming_blocks", "splits")}
    require(len(selected) == len(set(selected)) == 240
            and selected == [row["player_id"] for row in common["players"]]
            and selected == [row["player_id"] for row in common["splits"]]
            and all(row["split"] == locked[row["player_id"]] == "train" for row in common["splits"])
            and roster["split_manifest_sha256"] == manifest["split_manifest"]["sha256"] == LOCK_SHA,
            "Pinned common roster and Training membership")
    rates = tomllib.loads(checked_bytes(FX_PATH, FX_SHA).decode())["rates"]
    f2 = read_json(F2 / "derivation_statistics.json", F2_DERIVATION_SHA)
    require(len(f2["representations"]) == 6 == len({row["manifest_sha256"] for row in f2["representations"].values()}),
            "Six unchanged F2 variants")
    f2_artifacts = 0
    for variant, pin in f2["representations"].items():
        directory = (F2 / variant / ".current").resolve(strict=True)
        family = read_json(directory / "provenance.json", pin["manifest_sha256"])
        for name, digest in family["artifacts_sha256"].items():
            checked_bytes(directory / name, digest)
            f2_artifacts += 1
    cache = read_json(F2 / "cache/provenance.json", F2_CACHE_SHA)
    reference = read_json(F2 / "cache/game_switching.json", cache["artifacts_sha256"]["game_switching.json"])
    require(reference["overall_counts"] | {"adjacent_pairs": 690112, "game_changes": 4792,
                                          "affected_sessions": 1009, "affected_accounts": 220}
            == reference["overall_counts"], "Pinned F2 comparison totals")
    return common, selected, accounts, locked, rates, reference, f2_artifacts


def sample_accounts(common, selected, accounts):
    """Choose four different histories from both packages, prioritizing FX and MIXED observations."""
    players = {row["player_id"]: row["source_event_count"] for row in common["players"]}
    mixed = Counter()
    for row in common["sessions"]:
        mixed[row["player_id"]] += row["mixed_round_count"]
    sample = []
    for package in ("p1", "p2"):
        eligible = [key for key in selected if accounts[key]["source_package"] == package and players[key] <= 9000]
        sample.append(min(eligible, key=lambda key: (-mixed[key], players[key], key)))
        sample.append(min((key for key in eligible if key != sample[-1]),
                          key=lambda key: (accounts[key]["currency"] == "EUR",
                                           abs(players[key] - 6500), key)))
    return sample


def raw_blocks(common, item, key, locked):
    require(locked[key] == "train" and key in {row["player_id"] for row in common["splits"]},
            "Independent replay restricted to locked Training roster")
    package = item["source_package"]
    require(package in ("p1", "p2"), "Admitted v4 package")
    directory = ROOT / "data/raw" / package
    path = (directory / item["relative_path"]).resolve(strict=True)
    require(path.is_relative_to(directory.resolve() / "csv"), "History within admitted provider scope")
    raw = checked_bytes(path, item["source_sha256"])
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    require(all(row["player_id"] == item["provider_id"] for row in rows), "Independent raw account ownership")
    source = Source.parse(rows, *policy())
    blocks = []
    covered = []
    for block in (row for row in common["gaming_blocks"] if row["player_id"] == key):
        first, last = block["first_round_position"], block["last_round_position"]
        positions = [index for index in range(first, last + 1) if index in source.rounds]
        require(positions[0] == first and positions[-1] == last
                and len(positions) == block["round_count"]
                and source.order[first] == block["first_round_source_order"]
                and source.order[last] == block["last_round_source_order"]
                and all(source.rounds[index][0] == block["funding_source"] for index in positions)
                and source.continuity[first] == source.continuity[last],
                "Independent raw/common block resolution")
        covered.extend(positions)
        rounds = [(index, source.order[index], source.clock[index], *source.rounds[index][1:]) for index in positions]
        blocks.append((block, rounds))
    require(covered == list(source.rounds), "Common block order covers the full admitted round set")
    return blocks, len(rows)


def linear_quantile(ordered_values, probability):
    position = (len(ordered_values) - 1) * probability
    index, remainder = divmod(position.numerator, position.denominator)
    if not remainder:
        return ordered_values[index]
    return ordered_values[index] + Fraction(remainder, position.denominator) * (
        ordered_values[index + 1] - ordered_values[index]
    )


def independent_pair(previous, current, rate, account, session, funding, switch, elapsed):
    before, after = previous * rate, current * rate
    difference = after - before
    relative = difference / before if before else None
    return {
        "account": account, "session": session, "funding": FUNDINGS.index(funding), "switch": switch,
        "previous_native": previous, "current_native": current, "previous_eur": before, "current_eur": after,
        "delta_eur": difference, "relative": relative, "elapsed": elapsed,
        "previous_zero": previous == 0, "current_zero": current == 0,
        "band": 1 + sum(before >= edge for edge in BANDS) if before else 0,
        "direction": (after > before) - (after < before),
        "absolute_level": sum(abs(difference) >= edge for edge in ABSOLUTE),
        "relative_level": sum(abs(relative) >= edge for edge in RELATIVE) if relative is not None else -1,
    }


def independent_replay(blocks, rate, account, session_ordinals):
    histories = defaultdict(list)
    seen_games = set()
    pairs, references, switches = [], [], []
    for block, rows in blocks:
        funding = block["funding_source"]
        for index, (position, order, clock, game, stake, _) in enumerate(rows):
            prior = histories[funding, game]
            prior_count = len(prior)
            switched = bool(index and rows[index - 1][3] != game)
            first = game not in seen_games
            quantiles = [None] * len(QUANTILES)
            delta = ratio = relative = through = None
            if prior_count >= 10:
                ordered_history = sorted(prior)
                quantiles = [linear_quantile(ordered_history, p) for p in QUANTILES]
                median = quantiles[1]
                delta = (stake - median) * rate
                ratio = stake / median if median else None
                relative = (stake - median) / median if median else None
                through = Fraction(sum(value <= stake for value in prior), prior_count)
            references.append(dict(zip(
                ("p25_eur", "median_eur", "p75_eur", "p90_eur", "p95_eur"),
                (q * rate if q is not None else None for q in quantiles), strict=True
            )) | dict(funding=FUNDINGS.index(funding), count=prior_count, first_game=first,
                      switch=switched, account=account, delta_eur=delta, ratio=ratio,
                      relative=relative, percentile=through))
            if index:
                _, _, previous_clock, previous_game, previous_stake, _ = rows[index - 1]
                pair = independent_pair(previous_stake, stake, rate, account, session_ordinals[block["session_id"]],
                                        funding, switched, Fraction(clock - previous_clock, 10**9))
                pairs.append(pair)
                if switched:
                    has_ref = prior_count >= 20
                    p25, median, p75, _, p95 = quantiles
                    response = []
                    for future in rows[index:index + max(WINDOWS)]:
                        if future[3] != game:
                            break
                        response.append(future[4])
                    windows = {}
                    for size in WINDOWS:
                        window = None
                        if len(response) >= size:
                            value = linear_quantile(sorted(response[:size]), Fraction(1, 2))
                            window = {
                                "stake_eur": value * rate,
                                "delta_previous_eur": (value - previous_stake) * rate,
                                "relative_previous": (value - previous_stake) / previous_stake if previous_stake else None,
                                "delta_reference_eur": (value - median) * rate if has_ref else None,
                                "relative_reference": (value - median) / median if has_ref and median else None,
                            }
                        windows[str(size)] = window
                    large = abs(pair["delta_eur"]) >= 1 and abs(pair["relative"] or 0) >= Fraction(1, 2)
                    in_iqr = p25 <= stake <= p75 if has_ref else None
                    above = stake > p95 if has_ref else None
                    switches.append({
                        "account": account, "funding": pair["funding"], "band": pair["band"],
                        "count": prior_count, "first_game": first, "zero_previous": previous_stake == 0,
                        "pair_delta_eur": pair["delta_eur"], "pair_relative": pair["relative"],
                        "reference_delta_eur": delta if has_ref else None,
                        "reference_relative": relative if has_ref else None,
                        "reference_percentile": through if has_ref else None,
                        "within_destination_iqr": in_iqr, "below_destination_p25": stake < p25 if has_ref else None,
                        "above_destination_p95": above,
                        "small_absolute_large_relative": abs(pair["delta_eur"]) < Fraction(1, 5)
                            and abs(pair["relative"] or 0) >= Fraction(1, 2),
                        "large_absolute_relative": large, "large_within_destination_iqr": bool(large and in_iqr),
                        "large_above_destination_p95": bool(large and above), "response": windows,
                    })
            prior.append(stake)
            seen_games.add(game)
    return pairs, references, switches


def compare(actual, expected, detail):
    if isinstance(expected, dict):
        require(isinstance(actual, dict), detail)
        for name, value in expected.items():
            compare(actual[name], value, f"{detail}.{name}")
    elif expected is None:
        require(actual is None or (isinstance(actual, float) and isnan(actual)), detail)
    elif isinstance(expected, Fraction):
        if isinstance(actual, (Decimal, Fraction, int)):
            require(Fraction(actual) == expected, detail)
        else:
            require(isclose(actual, float(expected), rel_tol=2e-13, abs_tol=1e-14), detail)
    elif isinstance(expected, float):
        require(actual is not None and isclose(actual, expected, rel_tol=2e-13, abs_tol=1e-14), detail)
    else:
        require(actual == expected, detail)


def compare_extract(blocks, rate_text, account, ordinals):
    from audit.game_stake_pilot import extract_account
    from gambling_research.features.f2_session_signals import Round

    sample = [(block, tuple(Round(pos, order, clock, game,
                                  Decimal(stake.numerator) / stake.denominator,
                                  Decimal(payout.numerator) / payout.denominator)
                            for pos, order, clock, game, stake, payout in rows)) for block, rows in blocks]
    actual = extract_account(iter(sample), Decimal(rate_text), account, ordinals)
    expected = independent_replay(blocks, Fraction(rate_text), account, ordinals)
    for kind, observed, reference in zip(("pair", "reference", "switch"), actual, expected, strict=True):
        require(len(observed) == len(reference), f"Independent {kind} row count")
        for row, target in zip(observed, reference, strict=True):
            if kind == "switch":
                compare(row, target, f"Independent {kind} row")
            else:
                compare({field: row[field].item() for field in row.dtype.names}, target, f"Independent {kind} row")
    return actual, expected


def synthetic_fixture():
    def block(start, session, funding, data):
        header = {"session_id": session, "funding_source": funding}
        rounds = [(i, i + 1, i // 2 * 10**9, game, Fraction(stake), Fraction(0))
                  for i, (game, stake) in enumerate(data, start)]
        return header, rounds

    # Destination P25 interpolates between 1 and 3, while the current stake's CDF equals .25.
    history = block(0, "earlier", "REAL", [("destination", "1")] * 5 + [("destination", "3")] * 15)
    revisited_with_other_funding = block(20, "earlier", "BONUS", [("destination", "0"), ("novel", ".15")])
    response = block(22, "later", "REAL", [("origin", ".20"), ("destination", "2"), ("destination", "5"),
                                          ("destination", "7"), ("destination", "8"), ("destination", "9"),
                                          ("new", ".20"), ("new", ".30")])
    truncated = block(30, "later", "REAL", [("destination", ".30"), ("origin", ".70")])
    future = block(32, "future", "REAL", [("destination", "100"), ("destination", "100"), ("new", "0")])
    return [history, revisited_with_other_funding, response, truncated], future


def verify_synthetic():
    import numpy as np

    blocks, future = synthetic_fixture()
    ordinals = {"earlier": 4, "later": 8, "future": 9}
    head, expected = compare_extract(blocks, "1", 0, ordinals)
    full, _ = compare_extract([*blocks, future], "1", 0, ordinals)
    require(len(full[1]) > len(head[1]), "Future-append fixture must add rounds")
    np.testing.assert_array_equal(head[1]["count"], full[1]["count"][:len(head[1])])
    for field in head[1].dtype.names:
        np.testing.assert_array_equal(head[1][field], full[1][field][:len(head[1])])
    require(head[2] == full[2][:len(head[2])], "Completed historical blocks invariant to appended future")
    first, return_switch = head[2][:2]
    require(first["first_game"] and first["zero_previous"] and first["pair_relative"] is None,
            "First-time destination and zero prior stake remain distinct")
    require(head[1][20]["count"] == 0 and not head[1][20]["first_game"],
            "Funding changes reset the reference opportunity without hiding an earlier game visit")
    require(return_switch["count"] == 20 and return_switch["reference_percentile"] == .25
            and return_switch["below_destination_p25"]
            and return_switch["response"]["5"]["stake_eur"] == 7
            and return_switch["response"]["5"]["delta_reference_eur"] == 4
            and return_switch["response"]["10"] is None,
            "Pre-switch median stays frozen and response stops at game change")
    # The previous fixture's last same-game pair is .20 -> .30. A rate just below
    # one maps the displayed float to the threshold, while exact eligibility differs.
    below, _ = compare_extract(blocks, "0.9999999999999999999999999999999999", 0, ordinals)
    observed = [row for row in below[0] if row["previous_native"] == .2 and row["current_native"] == .3][0]
    neutral = [row for row in head[0] if row["previous_native"] == .2 and row["current_native"] == .3][0]
    require((neutral["band"], neutral["absolute_level"], neutral["relative_level"]) == (2, 1, 3)
            and (observed["band"], observed["absolute_level"], observed["relative_level"]) == (1, 0, 3)
            and neutral["delta_eur"] == observed["delta_eur"] == .1, "Exact FX and threshold boundaries")
    def rows(start, games, stakes):
        return [(i, i + 1, i * 10**9, game, Fraction(stake), Fraction(0))
                for i, (game, stake) in enumerate(zip(games, stakes, strict=True), start)]

    block = {"session_id": "later", "funding_source": "REAL"}
    zero_history = rows(100, ["zeroes"] * 50, ["0"] * 50)
    short_response = rows(150, ["seed", "zeroes", "zeroes"], [".20", ".30", ".50"])
    same_game_next_block = rows(153, ["zeroes"] * 11, [".3"] * 11)
    split, _ = compare_extract([(block, zero_history), (block, short_response), (block, same_game_next_block)],
                               "1", 0, ordinals)
    observed_switch, = split[2]
    require(observed_switch["count"] == 50 and observed_switch["reference_delta_eur"] == .3
            and observed_switch["reference_relative"] is None
            and observed_switch["response"]["5"] is None and observed_switch["response"]["10"] is None,
            "An observed zero reference median and a same-game next block leave ratios and incomplete windows absent")
    complete_response = rows(150, ["seed"] + ["zeroes"] * 11, [".20"] + [".30"] * 11)
    one_block, _ = compare_extract([(block, zero_history), (block, complete_response)], "1", 0, ordinals)
    require(one_block[2][0]["response"]["10"]["stake_eur"] == .3, "Complete 10-round response")
    return {"pair_rows": len(head[0]), "prior_reference_rows": len(head[1]), "switches": len(head[2]),
            "append_invariance_rows": len(head[1]), "exact_currency_boundary": True,
            "common_block_truncation_and_zero_median": True,
            "specific_threshold_checks": verify_weighting_fixture()}


def weighted_proportion(rows, predicate):
    opportunities, hits = Counter(), Counter()
    for row in rows:
        account = row["account"]
        opportunities[account] += 1
        hits[account] += bool(predicate(row))
    return sum((Fraction(hits[account], count) for account, count in opportunities.items()), Fraction()) / (
        len(opportunities)
    ) if opportunities else None


def expected_bins(rows):
    denominators = Counter(row["account"] for row in rows)
    result = {}
    for row in rows:
        key = row["absolute_level"], row["relative_level"]
        count, weight = result.get(key, (0, Fraction()))
        result[key] = count + 1, weight + Fraction(1, len(denominators) * denominators[row["account"]])
    return result


def verify_magnitude_distribution(observed, rows, field):
    values = sorted((abs(row[field]), row["account"]) for row in rows if row[field] is not None)
    compare(observed["pairs"], len(values), "Independent distribution event count")
    accounts = Counter(account for _, account in values)
    compare(observed["accounts"], len(accounts), "Independent distribution account count")
    if not values:
        compare(observed["event_weighted"], None, "Empty event distribution")
        compare(observed["equal_account_weighted"], None, "Empty account distribution")
        return 0
    ordered = [value for value, _ in values]
    weights = {account: Fraction(1, len(accounts) * count) for account, count in accounts.items()}
    probabilities = (25, 50, 75, 90, 95, 99)
    exact_quantiles = iter(probabilities)
    percentile = next(exact_quantiles, None)
    cumulative = Fraction()
    for value, account in values:
        cumulative += weights[account]
        while percentile is not None and cumulative >= Fraction(percentile, 100):
            compare(observed["equal_account_weighted"][f"p{percentile}"], value, "Account-weighted quantile")
            compare(observed["event_weighted"][f"p{percentile}"],
                    linear_quantile(ordered, Fraction(percentile, 100)), "Event-weighted quantile")
            percentile = next(exact_quantiles, None)
    require(percentile is None, "All weighted quantiles resolved")
    compare(observed["event_weighted"]["mean"], sum(ordered) / len(ordered), "Event-weighted mean")
    compare(observed["equal_account_weighted"]["mean"],
            sum(value * weights[account] for value, account in values), "Account-weighted mean")
    return 2 * (len(probabilities) + 1)


def check_weighted_summary(actual, rows):
    evaluable = [row for row in rows if row["relative"] is not None]
    grid = actual["threshold_grid"]
    compare(grid["evaluable_pairs"], len(evaluable), "Threshold denominator")
    compare(grid["evaluable_accounts"], len({r["account"] for r in evaluable}), "Threshold accounts")
    checks = 0
    for index in (0, 1, 8, 20, 34, 47):
        cell = grid["cells"][index]
        absolute, relative = Fraction(cell["absolute_eur"]), Fraction(cell["relative_fraction"])
        for status, flags in (("both", (True, True)), ("absolute_only", (True, False)),
                              ("relative_only", (False, True))):
            def predicate(row):
                return (abs(row["delta_eur"]) >= absolute, abs(row["relative"]) >= relative) == flags
            qualified = [row for row in evaluable if predicate(row)]
            compare(cell[status], {
                "pairs": len(qualified), "accounts": len({r["account"] for r in qualified}),
                "sessions": len({r["session"] for r in qualified}),
                "event_rate": Fraction(len(qualified), len(evaluable)) if evaluable else None,
                "equal_account_rate": weighted_proportion(evaluable, predicate),
            }, "Independent threshold status")
            for direction, sign in (("increase", 1), ("decrease", -1)):
                eligible = [r for r in evaluable if r["direction"] == sign]
                hits = sum(predicate(row) for row in eligible)
                compare(cell[status][direction], {
                    "pairs": hits,
                    "event_rate": Fraction(hits, len(eligible)) if eligible else None,
                    "equal_account_rate": weighted_proportion(eligible, predicate),
                    "equal_account_rate_all_jointly_evaluable": weighted_proportion(
                        evaluable, lambda row: row["direction"] == sign and predicate(row)
                    ),
                }, "Independent directional threshold status")
                checks += 1
            checks += 1
    for group, use in (("all_pairs", evaluable), ("changed_pairs", [r for r in evaluable if r["direction"]])):
        bins = expected_bins(use)
        joint = actual["joint_magnitude_bins"][group]
        compare(joint["jointly_evaluable_pairs"], len(use), "Joint opportunity count")
        for (a, b), (count, weight) in bins.items():
            compare(joint["counts"][a][b], count, "Joint event count")
            compare(joint["equal_account_weighted_shares"][a][b], weight, "Joint exact rational account weight")
            checks += 1
    for group, selected in (("all_pairs", rows), ("changed_pairs", [r for r in rows if r["direction"]])):
        for column, output in (("delta_eur", "absolute_change_eur"), ("relative", "absolute_relative_change")):
            checks += verify_magnitude_distribution(actual["distributions"][group][output], selected, column)
    return checks


def verify_weighting_fixture():
    from audit.game_stake_summary import describe, summarize_pairs
    import numpy as np

    values = (0., 0., 0., 10., 30.)
    people = (1, 1, 1, 2, 3)
    observed = describe(values, people)
    # Event median is zero and adjusted account median is ten.
    compare(observed, {"pairs": 5, "accounts": 3, "event_weighted": {"p50": 0., "mean": 8.},
                       "equal_account_weighted": {"p50": 10., "mean": Fraction(40, 3)}},
            "Manually derived weighting fixture")
    blocks, future = synthetic_fixture()
    ordinals = {"earlier": 4, "later": 8, "future": 9}
    first, reference = compare_extract(blocks, "1", 0, ordinals)
    second, reference_elsewhere = compare_extract([future], "1", 1, ordinals)
    observed = summarize_pairs(np.concatenate((first[0], second[0])))
    expected_pairs = reference[0] + reference_elsewhere[0]
    return sum(check_weighted_summary(observed["fundings"][name]["all_pairs"],
                                      [r for r in expected_pairs if r["funding"] == code])
               for code, name in enumerate(FUNDINGS))


def verify_published_outputs(directory, common, reference):
    manifest = read_json(directory / "provenance.json")
    require(manifest["version"] == "game-aware-stake-change-v1"
            and (manifest["accounts"], manifest["source_events"], manifest["eligible_rounds"]) == (240, 697402, 693343)
            and manifest["f2_derivation_sha256"] == F2_DERIVATION_SHA and manifest["fx_sha256"] == FX_SHA,
            "Analysis manifest binds the pilot, F2 and FX")
    cache_manifest = read_json(F2 / "cache/provenance.json", F2_CACHE_SHA)
    require(manifest["input_binding"] == cache_manifest["input_binding"], "Exact pinned input binding")
    for path, fingerprint in manifest["source_fingerprints"].items():
        checked_bytes(ROOT / path, fingerprint)
    expected_outputs = {"comparison.json", "reference_and_persistence.json", "reconciliation.json"}
    require(set(manifest["artifacts_sha256"]) == expected_outputs, "Expected aggregate artifact inventory")
    outputs = {name: read_json(directory / name, fingerprint)
               for name, fingerprint in manifest["artifacts_sha256"].items()}
    reconciliation = outputs["reconciliation.json"]
    comparison = outputs["comparison.json"]
    history = outputs["reference_and_persistence.json"]
    compare(reference["overall_counts"], reconciliation["overall"], "Overall F2 reconciliation")
    verified_cells = 0
    for funding in FUNDINGS:
        ref = reference["funding"][funding]
        compare(ref, reconciliation["funding"][funding], "Funding F2 reconciliation")
        funding_comparison = comparison["fundings"][funding]
        fund_history = history["fundings"][funding]
        common_rounds = sum(row["round_count"] for row in common["gaming_blocks"] if row["funding_source"] == funding)
        compare(fund_history["all_rounds"]["rounds"], common_rounds, "Historical coverage uses every eligible round")
        compare(fund_history["switches"]["rounds"], ref["game_changes"], "Destination reference switch scope")
        for group in ("all_rounds", "switches"):
            coverage = fund_history[group]
            counts = [coverage["by_minimum"][str(n)]["available"] for n in (10, 20, 50)]
            require(0 <= counts[2] <= counts[1] <= counts[0] <= coverage["rounds"], "Reference availability at 10/20/50")
            require(coverage["first_game_any_funding"] <= coverage["no_previous_same_funding_game_stake"],
                    "First-observed game is a subset of no same-funding history")
            compare(coverage["rounds"], coverage["no_previous_same_funding_game_stake"]
                    + coverage["insufficient_positive_prior_count_at_20"] + counts[1], "Reference opportunity partition")
        for old_name, new_name in (("same_game", "within_game"), ("game_change", "cross_game")):
            f2 = ref["adjacent_pair_groups"][old_name]
            actual = funding_comparison[new_name]
            compare(actual["counts"]["pairs"], f2["pairs"], "Compatible pair report")
            compare(actual["rates"]["changed"]["pairs"], f2["stake_changes"], "Exact stake changes")
            compare(actual["rates"]["changed"]["equal_account_rate"], f2["equal_account_stake_change_fraction"],
                    "Equal-account change rate independently pinned by F2")
        for group in ("all_pairs", "within_game", "cross_game"):
            margin = funding_comparison[group]
            bands = [row[group] for row in funding_comparison["bands"].values()]
            compare(margin["counts"]["pairs"], sum(row["counts"]["pairs"] for row in bands), "Band partition")
            for index, cell in enumerate(margin["threshold_grid"]["cells"]):
                for status in ("both", "absolute_only", "relative_only"):
                    compare(cell[status]["pairs"], sum(row["threshold_grid"]["cells"][index][status]["pairs"]
                                                      for row in bands), "Band-to-funding threshold count")
                    compare(cell[status]["pairs"], cell[status]["increase"]["pairs"]
                            + cell[status]["decrease"]["pairs"], "Increase/decrease disjoint threshold partition")
                    verified_cells += 1
        group = fund_history["switch_analysis"]["all"]
        compare(group["switches"], ref["game_changes"], "Persistence switch scope")
        compare(group["with_reference"], fund_history["switches"]["by_minimum"]["20"]["available"],
                "Persistence uses frozen principal destination reference")
        complete = []
        for window in ("1", "5", "10"):
            slot = group["windows"][window]
            compare(slot["complete"] + slot["incomplete"], group["switches"], "Complete/incomplete persistence split")
            require(0 <= slot["with_frozen_reference"] <= min(group["with_reference"], slot["complete"]),
                    "Comparable response references")
            complete.append(slot["complete"])
        require(0 <= complete[2] <= complete[1] <= complete[0] == group["switches"], "Nested response support")
        regions = group["joint_switch_reference_position"]
        compare(sum(sum(values.values()) for values in regions.values()), group["with_reference"],
                "Exclusive reference-position classification")
    return {"aggregate_artifacts": len(outputs), "threshold_cell_status_checks": verified_cells,
            "analysis_manifest_sha256": sha256((directory / "provenance.json").read_bytes()).hexdigest(),
            "artifact_sha256": manifest["artifacts_sha256"]}


def run(directory):
    from audit.game_stake_summary import summarize_pairs
    import numpy as np

    started = monotonic()
    common, selected, accounts, locked, rates, reference, preserved = verify_preconditions()
    published = verify_published_outputs(directory, common, reference)
    synthetic = verify_synthetic()
    checks = Counter()
    reproduced, expected_pairs = [], []
    for n, key in enumerate(sample_accounts(common, selected, accounts)):
        blocks, events = raw_blocks(common, accounts[key], key, locked)
        session_ordinals = {row["session_id"]: i for i, row in enumerate(common["sessions"])}
        observed, expected = compare_extract(blocks, rates[accounts[key]["currency"]], n, session_ordinals)
        reproduced.append(observed[0])
        expected_pairs.extend(expected[0])
        checks.update(accounts=1, source_events=events, gaming_blocks=len(blocks), adjacent_pairs=len(expected[0]),
                      round_references=len(expected[1]), switches=len(expected[2]),
                      complete_persistence_windows=sum(result is not None for row in expected[2]
                                                       for result in row["response"].values()))
    sample_summary = summarize_pairs(np.concatenate(reproduced))
    summary_checks = 0
    for index, funding in enumerate(FUNDINGS):
        subgroup = sample_summary["fundings"][funding]
        pairs = [row for row in expected_pairs if row["funding"] == index]
        for label, rows in (("all_pairs", pairs), ("within_game", [r for r in pairs if not r["switch"]]),
                            ("cross_game", [r for r in pairs if r["switch"]])):
            summary_checks += check_weighted_summary(subgroup[label], rows)
    return {
        "status": "verified_bounded_with_recorded_limitations",
        "elapsed_seconds": monotonic() - started,
        "audit_source_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "preserved_f2_payloads": preserved,
        "synthetic": synthetic,
        "raw_sample": dict(checks) | {"threshold_distribution_and_joined_bin_checks": summary_checks},
        "publication": published,
        "corrections_verified": ["Below-IQR cases use strict comparison with interpolated historical P25."],
        "limitations": ["Direct raw replay covers four deterministic Training histories from both v4 packages.",
                        "Full-pilot verification uses artifact bindings, reference totals and consistency checks.",
                        "Exploratory thresholds and destination stake references remain descriptive."],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, default=RESTRICTED / "game-stake-v1")
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    evidence = (json.dumps(run(options.pilot), sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
    with options.out.open("xb") as handle:
        handle.write(evidence)
    print(f"Independent bounded audit verified. Evidence SHA-256 {sha256(evidence).hexdigest()}")


if __name__ == "__main__":
    main()
