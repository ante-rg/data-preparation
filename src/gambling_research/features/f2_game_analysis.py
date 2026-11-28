"""Aggregate source-ordered game-switch statistics without retaining game identities."""

from array import array
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import pairwise
import math

import numpy as np


FUNDINGS = ("REAL", "BONUS", "MIXED")
PAIR_GROUPS = ("same_game", "game_change")
PERCENTILES = (0, 25, 50, 75, 90, 95, 99, 100)
QUANTILE_NAMES = ("min", "p25", "median", "p75", "p90", "p95", "p99", "max")


def _describe(account_samples):
    """Describe pooled records and the inverse CDF giving each contributing account equal weight."""
    if not account_samples:
        return {"observations": 0, "accounts": 0, "record_weighted": None, "equal_account_weighted": None}
    groups = [np.frombuffer(samples, dtype=np.float64) for samples in account_samples]
    values = np.concatenate(groups)
    sizes = np.array([len(group) for group in groups], dtype=np.int64)
    order = values.argsort(kind="stable")
    sorted_accounts = np.repeat(np.arange(len(groups)), sizes)[order]
    weights = 1 / sizes.astype(np.longdouble)
    cumulative = np.cumsum(weights[sorted_accounts])
    tolerance = 4 * np.finfo(cumulative.dtype).eps * len(values) * len(groups)
    weighted = [float(values[order[0]])]
    for percentile in PERCENTILES[1:-1]:
        target = np.longdouble(percentile * len(groups)) / 100
        left = int(np.searchsorted(cumulative, target - tolerance, side="left"))
        right = int(np.searchsorted(cumulative, target + tolerance, side="left"))
        # Resolve near-ties against exact account weights, to use the first
        # value whose cumulative mass reaches the requested percentile.
        while left < right:
            middle = (left + right) // 2
            counts = np.bincount(sorted_accounts[:middle + 1], minlength=len(groups))
            mass = sum(Fraction(int(n), int(size)) for n, size in zip(counts, sizes, strict=True) if n)
            if mass < Fraction(percentile * len(groups), 100):
                left = middle + 1
            else:
                right = middle
        weighted.append(float(values[order[left]]))
    weighted.append(float(values[order[-1]]))
    return {
        "observations": len(values),
        "accounts": len(groups),
        "record_weighted": dict(zip(QUANTILE_NAMES, np.percentile(values, PERCENTILES).tolist(), strict=True))
        | {"mean": float(values.mean())},
        "equal_account_weighted": dict(zip(QUANTILE_NAMES, weighted, strict=True))
        | {"mean": math.fsum(float(group.mean()) for group in groups) / len(groups)},
    }


def _fraction(numerator, denominator):
    return numerator / denominator if denominator else None


class GameSwitchAnalysis:
    def __init__(self):
        self._pending_samples = defaultdict(lambda: array("d"))
        self._samples = defaultdict(list)
        self._pending_counts = defaultdict(Counter)
        self._accounts = defaultdict(list)
        self._session_games = defaultdict(set)
        self._affected = defaultdict(set)
        self._sessions = Counter()
        self._distinct_game_histograms = defaultdict(Counter)
        self._sequence_lengths = defaultdict(Counter)

    def observe_block(self, currency, block, rounds):
        """Record comparisons only across adjacent eligible rounds of one common block."""
        funding, session = block["funding_source"], block["session_id"]
        self._session_games[(funding, session)].update(round_.game_id for round_ in rounds)
        self._session_games[("all_sessions", session)].update(round_.game_id for round_ in rounds)
        sequence_length = 1
        for previous, current in pairwise(rounds):
            changed_game = current.game_id != previous.game_id
            group = "game_change" if changed_game else "same_game"
            counts = self._pending_counts[(funding, group)]
            counts["pairs"] += 1
            counts["stake_changes"] += current.stake != previous.stake
            if changed_game:
                self._affected[funding].add(session)
                self._affected["all_sessions"].add(session)
                self._record_sequence(funding, sequence_length)
                sequence_length = 1
            else:
                sequence_length += 1
            elapsed_seconds = (current.timestamp_ns - previous.timestamp_ns) / 1_000_000_000
            self._pending_samples[(funding, group, "elapsed_seconds")].append(elapsed_seconds)
            delta = current.stake - previous.stake
            self._append((funding, group, "absolute_native_stake_change", currency), abs(delta), counts)
            if previous.stake > 0:
                self._append((funding, group, "relative_stake_change"), delta / previous.stake, counts)
                self._append((funding, group, "absolute_relative_stake_change"), abs(delta) / previous.stake, counts)
            else:
                counts["zero_denominator_exclusions"] += 1
        self._record_sequence(funding, sequence_length)

    def _record_sequence(self, funding, length):
        self._sequence_lengths[funding][length] += 1
        self._pending_samples[(funding, "same_game_sequence_length")].append(length)

    def _append(self, key, value, counts):
        sample = float(value)
        if math.isfinite(sample) and (sample != 0 or value == 0):
            self._pending_samples[key].append(sample)
        else:
            counts[f"invalid_{key[2]}"] += 1

    def finish_account(self, sessions):
        """Commit one account's denominators and discard identifiers used for counting."""
        for scope in (*FUNDINGS, "all_sessions"):
            self._pending_counts[(scope, "scope")]["affected_sessions"] = len(self._affected[scope])
            for session in sessions:
                total = len(self._session_games[(scope, session["session_id"])])
                self._pending_samples[(scope, "distinct_games_per_session")].append(total)
                self._distinct_game_histograms[scope][total] += 1
                self._sessions[scope] += total > 0
        for funding in FUNDINGS:
            same = self._pending_counts[(funding, "same_game")]["pairs"]
            change = self._pending_counts[(funding, "game_change")]["pairs"]
            self._pending_counts[(funding, "scope")].update(adjacent_pairs=same + change, game_changes=change)
        self._pending_counts[("all_sessions", "scope")].update(
            adjacent_pairs=sum(self._pending_counts[(funding, "scope")]["adjacent_pairs"] for funding in FUNDINGS),
            game_changes=sum(self._pending_counts[(funding, "scope")]["game_changes"] for funding in FUNDINGS),
        )
        for key, values in self._pending_samples.items():
            self._samples[key].append(values)
        for key, counts in self._pending_counts.items():
            self._accounts[key].append(counts)
        self._pending_samples.clear()
        self._pending_counts.clear()
        self._session_games.clear()
        self._affected.clear()

    def report(self):
        funding_report = {}
        for funding in FUNDINGS:
            groups = {}
            for group in PAIR_GROUPS:
                counts_by_account = self._accounts[(funding, group)]
                totals = sum(counts_by_account, Counter())
                has_pair = [counts for counts in counts_by_account if counts["pairs"]]
                distributions = {
                    name: _describe(self._samples.get((funding, group, name), []))
                    for name in ("elapsed_seconds", "relative_stake_change", "absolute_relative_stake_change")
                }
                distributions["absolute_native_stake_change_by_currency"] = {
                    key[3]: _describe(samples) for key, samples in sorted(self._samples.items())
                    if len(key) == 4 and key[:2] == (funding, group)
                }
                groups[group] = {
                    **{name: totals[name] for name in ("pairs", "stake_changes", "zero_denominator_exclusions",
                                                      "invalid_absolute_native_stake_change",
                                                      "invalid_relative_stake_change", "invalid_absolute_relative_stake_change")},
                    "accounts_with_pairs": len(has_pair),
                    "stake_change_fraction": _fraction(totals["stake_changes"], totals["pairs"]),
                    "equal_account_stake_change_fraction": _fraction(
                        math.fsum(counts["stake_changes"] / counts["pairs"] for counts in has_pair), len(has_pair)
                    ),
                    "distributions": distributions,
                }
            funding_report[funding] = self._scope_report(funding) | {
                "adjacent_pair_groups": groups,
                "same_game_sequence_lengths": _describe(self._samples.get((funding, "same_game_sequence_length"), [])),
                "same_game_sequence_length_histogram": dict(sorted(self._sequence_lengths[funding].items())),
            }
        return {
            "method": {
                "pairs": "Adjacent eligible rounds inside the same common gaming block.",
                "funding": "Combined totals reconcile pair and affected session/account counts only.",
                "stake_change": "Exact native Decimal inequality. Relative comparisons require positive previous stake.",
                "quantiles": "Linear for record weights. Inverse empirical CDF for equal account weights.",
                "distinct_games": "Includes zero-game sessions in the distribution.",
            },
            "overall_counts": self._scope_report("all_sessions"),
            "funding": funding_report,
        }

    def _scope_report(self, scope):
        counts = self._accounts[(scope, "scope")]
        total = sum(counts, Counter())
        has_pair = [row for row in counts if row["adjacent_pairs"]]
        return {
            "adjacent_pairs": total["adjacent_pairs"],
            "game_changes": total["game_changes"],
            "game_change_fraction": _fraction(total["game_changes"], total["adjacent_pairs"]),
            "accounts_with_adjacent_pairs": len(has_pair),
            "equal_account_game_change_fraction": _fraction(
                math.fsum(row["game_changes"] / row["adjacent_pairs"] for row in has_pair), len(has_pair)
            ),
            "affected_sessions": total["affected_sessions"],
            "affected_accounts": sum(row["affected_sessions"] > 0 for row in counts),
            "sessions_with_game": self._sessions[scope],
            "distinct_games_per_session": _describe(self._samples.get((scope, "distinct_games_per_session"), [])),
            "distinct_games_per_session_histogram": dict(sorted(self._distinct_game_histograms[scope].items())),
        }
