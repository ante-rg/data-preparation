"""Run the bounded descriptive F3 experiment on provider v4 histories."""

import argparse
from collections import Counter
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import re
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from ..config import ValidationConfig
from ..eda.config import EDAConfig
from ..eda.report import safe_target, serialize
from ..identity import EventIdentityRegistry
from ..loader import SUPPORT_FILES, discover_files, load_file
from .export import INDEX_FIELDS, package_catalog
from .extraction import full_history_observation_id, prepare_history
from .publication import file_sha256
from .sequential_patterns import Vocabulary, discover, score, tokenize


PANEL_BANDS = 5
MAX_ACCOUNTS = 240
PANEL_NAMESPACE = "f3-panel-v1"
SPLIT_NAMESPACE = "f3-split-v1"
DISCOVERY = "discovery"
APPLICATION = "application"


@dataclass(frozen=True)
class PilotConfig:
    accounts_per_band: int = 24
    session_gap_minutes: tuple[int, ...] = (15, 30, 60)
    min_length: int = 2
    max_length: int = 4
    min_fraction: float = 0.05
    min_accounts: int = 10
    limit: int = 100

    def __post_init__(self):
        if type(self.accounts_per_band) is not int or not 1 <= self.accounts_per_band <= 24:
            raise ValueError("Use between 1 and 24 accounts per size band")
        gaps = self.session_gap_minutes
        if not gaps or len(set(gaps)) != len(gaps) or any(type(gap) is not int or gap <= 0 for gap in gaps):
            raise ValueError("Use distinct positive whole-minute gaps")


@dataclass(frozen=True)
class _Account:
    package: str
    player_id: str
    path: Path
    relative_file: str
    currency: str
    band: int
    split: str

    @property
    def raw_key(self):
        return f"{self.package}/{self.relative_file}"


@dataclass(frozen=True)
class _Observation:
    gap: int
    split: str
    index: dict
    coverage: dict[str, int]
    segments: tuple[tuple[str, ...], ...]


def _account_rank(namespace, key):
    return sha256(json.dumps((namespace, *key), separators=(",", ":")).encode("utf-8")).digest()


def _panel(lookup, packages, accounts_per_band):
    selected = {}
    roster = []
    for package in sorted(packages):
        members = sorted((value["path"].stat().st_size, key)
                         for key, value in lookup.items() if key[0] == package)
        roster.extend((list(key), size) for size, key in members)
        package_panel = {}
        for band in range(PANEL_BANDS):
            start = band * len(members) // PANEL_BANDS
            end = (band + 1) * len(members) // PANEL_BANDS
            ranked = sorted((key for _, key in members[start:end]),
                            key=lambda key: (_account_rank(PANEL_NAMESPACE, key), key))
            package_panel.update((key, band + 1) for key in ranked[:accounts_per_band])
        split_rank = sorted(package_panel, key=lambda key: (_account_rank(SPLIT_NAMESPACE, key), key))
        discovery_count = max(1, 4 * len(split_rank) // 5)
        for rank, key in enumerate(split_rank):
            data = lookup[key]
            split = DISCOVERY if rank < discovery_count else APPLICATION
            selected[key] = _Account(*key, data["path"], data["file"], data["currency"], package_panel[key], split)
    if len(selected) > MAX_ACCOUNTS:
        raise ValueError(f"F3 pilot supports at most {MAX_ACCOUNTS} selected accounts")
    if {item.split for item in selected.values()} != {DISCOVERY, APPLICATION}:
        raise ValueError("F3 pilot needs both discovery and application accounts")
    roster_hash = sha256(json.dumps(roster, separators=(",", ":")).encode("utf-8")).hexdigest()
    return tuple(selected[key] for key in sorted(selected)), roster_hash


def _support_hashes(raw_root, packages):
    return {
        path.relative_to(raw_root).as_posix(): file_sha256(path)
        for package in sorted(packages)
        for path in discover_files(raw_root / package)
        if path.name in SUPPORT_FILES | {"manifest.json"} or path.name.lower() == "readme.md"
    }


def _observations(accounts, split, identity, inputs, options, validation_config, eda_config):
    for account in accounts:
        if account.split != split:
            continue
        source = load_file(account.path)
        source.relative_path = account.relative_file
        if source.sha256 != inputs[account.raw_key]:
            raise ValueError("A selected F3 history changed before extraction")
        view = prepare_history(source, account.player_id, account.currency, validation_config, eda_config)
        identity.add_account(account.player_id, account.raw_key)
        identity.add_events(account.raw_key, zip(view.events.event_id, view.events["_source_record"]))
        first, last = view.events.timestamp.iloc[0], view.events.timestamp.iloc[-1]
        for gap in options.session_gap_minutes:
            segments, coverage = tokenize(view, gap)
            index = dict(
                observation_id=full_history_observation_id(account.package, account.player_id, first, last, gap),
                source_package=account.package,
                player_id=account.player_id,
                currency=account.currency,
                history_mode="full_history",
                observed_start_utc=serialize(first),
                observed_end_utc=serialize(last),
                observed_span_seconds=(last - first).total_seconds(),
                cutoff_utc=None,
                window_days=None,
                session_gap_minutes=gap,
                window_start_inclusive_utc=None,
                window_end_exclusive_utc=None,
                coverage_status="unverified",
                observed_event_count=len(view.events),
                observed_round_count=len(view.rounds),
            )
            yield _Observation(gap, split, index, coverage, segments)


def _pattern_columns(gap, vocabulary):
    return [f"f3__g{gap}__{rank:03d}" for rank in range(1, len(vocabulary.patterns) + 1)]


def _vocabulary_artifact(vocabularies, settings):
    return {
        "schema_version": 1,
        "parameters": settings,
        "by_gap_minutes": {
            str(gap): {
                "eligible_discovery_accounts": vocab.eligible_accounts,
                "patterns": [
                    {"name": name, "tokens": pattern.tokens, "support_accounts": pattern.support}
                    for name, pattern in zip(_pattern_columns(gap, vocab), vocab.patterns, strict=True)
                ],
            }
            for gap, vocab in vocabularies.items()
        },
    }


def _write_json(path, value):
    path.write_text(json.dumps(value, indent=2, default=serialize) + "\n", encoding="utf-8")


def _write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(fields)
        writer.writerows(rows)


def _write_bundle(stage, observations, vocabularies, coverage_fields, parameters):
    keys = [row.index["observation_id"] for row in observations]
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate F3 observation key")
    if any(set(row.coverage) != set(coverage_fields) for row in observations):
        raise ValueError("F3 coverage schema changed between observations")

    _write_csv(stage / "observation_index.csv", INDEX_FIELDS,
               ([row.index[field] for field in INDEX_FIELDS] for row in observations))
    _write_csv(stage / "split_assignments.csv", ("observation_id", "split"),
               ((key, row.split) for key, row in zip(keys, observations, strict=True)))
    _write_csv(stage / "coverage.csv", ("observation_id", *coverage_fields),
               ((key, *(row.coverage[field] for field in coverage_fields))
                for key, row in zip(keys, observations, strict=True)))

    features, feature_sets, gap_summary = {}, {}, {}
    for gap, vocabulary in vocabularies.items():
        columns = _pattern_columns(gap, vocabulary)
        name = f"pattern_presence_{gap}m"
        feature_sets[name] = columns
        rows = [row for row in observations if row.gap == gap]
        scores = [score(row.segments, vocabulary) for row in rows]
        if any(len(values) != len(columns) for values in scores):
            raise ValueError("F3 score schema differs from its vocabulary")
        _write_csv(stage / f"{name}.csv", ("observation_id", *columns),
                   ((row.index["observation_id"], *values) for row, values in zip(rows, scores, strict=True)))
        for column, pattern in zip(columns, vocabulary.patterns, strict=True):
            features[column] = dict(
                name=column,
                group="sequential_patterns",
                role="predictor",
                unit="binary_presence",
                session_gap_minutes=gap,
                pattern=pattern.tokens,
                definition="One when the contiguous retained-token pattern appears within a round session.",
                missing_value="Blank when every retained sequence is shorter than this pattern.",
                zero_value="Zero when a sufficiently long retained sequence exists and the pattern is absent.",
            )
        summary = dict(eligible_discovery_accounts=vocabulary.eligible_accounts, patterns=len(columns), split={})
        for split in (DISCOVERY, APPLICATION):
            subset = [(row, values) for row, values in zip(rows, scores, strict=True) if row.split == split]
            counts = Counter(value for _, values in subset for value in values)
            summary["split"][split] = dict(
                observations=len(subset),
                observations_with_match=sum(1 in values for _, values in subset),
                observations_eligible_for_min_length=sum(
                    any(len(segment) >= parameters["min_length"] for segment in row.segments) for row, _ in subset
                ),
                present_cells=counts[1],
                absent_cells=counts[0],
                blank_cells=counts[None],
                coverage_totals={
                    field: sum(row.coverage[field] for row, _ in subset)
                    for field in coverage_fields if field != "max_segment_tokens"
                },
                max_segment_tokens=max((row.coverage.get("max_segment_tokens", 0) for row, _ in subset), default=0),
            )
        gap_summary[str(gap)] = summary

    dictionary = dict(
        schema_version=1,
        identifier={"name": "observation_id", "role": "identifier", "use_as_predictor": False},
        metadata_file="observation_index.csv",
        split_file="split_assignments.csv",
        coverage={"file": "coverage.csv", "role": "diagnostics", "columns": list(coverage_fields)},
        vocabulary_file="vocabulary.json",
        feature_sets=feature_sets,
        features=features,
    )
    _write_json(stage / "feature_dictionary.json", dictionary)
    return gap_summary


def _pilot_target(out, raw_root):
    safe_target(out, raw_root)
    protected = (
        Path("data/raw"), Path("audit"), Path("reports"), Path("data/processed/features"),
        Path("data/processed/features_catch22"),
    )
    if any(out.resolve().is_relative_to(path.resolve()) for path in protected):
        raise ValueError("F3 pilot output must be outside raw data, audits, and reference reports or features")
    if out.exists():
        raise ValueError(f"Refusing to overwrite an existing F3 output: {out}")


def run_pilot(raw_root, packages, out, options, validation_config, eda_config):
    """Publish a read-only-input, discovery-fitted F3 pilot to a new directory."""
    _pilot_target(out, raw_root)
    if not packages or any(not re.fullmatch(r"[A-Za-z0-9_-]+", package) for package in packages):
        raise ValueError("Select source packages with simple directory names")
    if ("selfexclusevOn" not in validation_config.known_event_types
            or "selfexclusevOn" in eda_config.additional_continuity_break_types):
        raise ValueError("F3 requires treating self-exclusion as a recognized event without a continuity break")
    support = _support_hashes(raw_root, packages)
    _, lookup = package_catalog(raw_root, packages)
    accounts, roster_hash = _panel(lookup, packages, options.accounts_per_band)
    input_hashes = {account.raw_key: file_sha256(account.path) for account in accounts}
    mining = {key: value for key, value in asdict(options).items()
              if key in {"min_length", "max_length", "min_fraction", "min_accounts", "limit"}}
    vocabulary_parameters = dict(
        **mining,
        session_gap_minutes=options.session_gap_minutes,
        pattern_type="contiguous_retained_tokens",
        support_unit="distinct discovery accounts with an eligible sequence",
        ranking="descending support, then lexicographic token tuple",
        validation_configuration=asdict(validation_config),
        eda_configuration=eda_config.to_dict(),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".f3-pilot-", dir=out.parent) as scratch:
        scratch = Path(scratch)
        stage = scratch / "artifacts"
        stage.mkdir()
        with EventIdentityRegistry(scratch / "identity.sqlite3") as identity:
            discovery_observations = list(
                _observations(accounts, DISCOVERY, identity, input_hashes, options, validation_config, eda_config)
            )
            vocabularies: dict[int, Vocabulary] = {
                gap: discover((row.segments for row in discovery_observations if row.gap == gap), **mining)
                for gap in options.session_gap_minutes
            }
            _write_json(stage / "vocabulary.json", _vocabulary_artifact(vocabularies, vocabulary_parameters))
            application_observations = _observations(
                accounts, APPLICATION, identity, input_hashes, options, validation_config, eda_config
            )
            gap_order = {gap: index for index, gap in enumerate(options.session_gap_minutes)}
            observations = sorted(
                [*discovery_observations, *application_observations],
                key=lambda row: (row.index["source_package"], row.index["player_id"], gap_order[row.gap]),
            )
        coverage_fields = list(observations[0].coverage)
        gap_summary = _write_bundle(stage, observations, vocabularies, coverage_fields, mining)
        counts = Counter(account.split for account in accounts)
        summary = dict(
            accounts=len(accounts),
            accounts_by_split={split: counts[split] for split in (DISCOVERY, APPLICATION)},
            accounts_by_package={
                package: dict(sorted(Counter(account.split for account in accounts if account.package == package).items()))
                for package in sorted(packages)
            },
            observations=len(observations),
            by_gap_minutes=gap_summary,
        )
        _write_json(stage / "summary.json", summary)
        current_inputs = {account.raw_key: file_sha256(account.path) for account in accounts}
        _, current_lookup = package_catalog(raw_root, packages)
        _, current_roster_hash = _panel(current_lookup, packages, options.accounts_per_band)
        if (current_inputs != input_hashes or _support_hashes(raw_root, packages) != support
                or current_lookup != lookup or current_roster_hash != roster_hash):
            raise ValueError("F3 inputs changed during extraction")
        artifacts = {path.name: file_sha256(path) for path in sorted(stage.iterdir())}
        source_root = Path(__file__).parents[1]
        provenance = dict(
            schema_version=1,
            created_at_utc=datetime.now(timezone.utc),
            scope="bounded descriptive full-history sequential pattern pilot",
            configuration=asdict(options),
            validation_configuration=asdict(validation_config),
            eda_configuration=eda_config.to_dict(),
            runtime_versions=dict(python=platform.python_version(), pandas=pd.__version__, numpy=np.__version__),
            panel=dict(
                packages=sorted(packages), size_bands=PANEL_BANDS, max_accounts=MAX_ACCOUNTS,
                rank_namespace=PANEL_NAMESPACE, split_rank_namespace=SPLIT_NAMESPACE,
                split="first floor(4n/5) accounts in stable hash order per package, with at least one discovery account",
                roster_sha256=roster_hash,
                size_bytes_band_by_selected_input={account.raw_key: account.band for account in accounts},
            ),
            raw_input_sha256=input_hashes,
            source_metadata_sha256=support,
            source_code_sha256={
                path.relative_to(source_root).as_posix(): file_sha256(path)
                for path in sorted(source_root.rglob("*.py"))
            },
            artifacts_sha256=artifacts,
            vocabulary_sha256=artifacts["vocabulary.json"],
        )
        _write_json(stage / "provenance.json", provenance)
        _pilot_target(out, raw_root)
        stage.rename(out)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--packages", nargs="+", default=["p1", "p2"])
    parser.add_argument("--out", type=Path, default=Path("data/processed/f3_pilot"))
    parser.add_argument("--validation-config", type=Path, default=Path("config/validation_v4.toml"))
    parser.add_argument("--eda-config", type=Path, default=Path("config/eda_v4.toml"))
    parser.add_argument("--accounts-per-band", type=int, default=24)
    args = parser.parse_args()
    try:
        summary = run_pilot(
            args.raw_root, args.packages, args.out, PilotConfig(accounts_per_band=args.accounts_per_band),
            ValidationConfig.load(args.validation_config), EDAConfig.load(args.eda_config),
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
