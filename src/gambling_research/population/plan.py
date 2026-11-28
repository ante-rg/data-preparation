"""Create reproducible bounded execution plans without opening account histories."""
from collections import Counter
from dataclasses import asdict, dataclass, replace
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform

from gambling_research.features.publication import file_sha256

from .checkpoint import atomic_json, restricted_directory
from .scope import (ACCEPTED, MARKER_SHA256, OUTPUT, ROOT, TrainingFitScope, fingerprint,
                    make_scope, roster_metadata, shards)

PORTFOLIO = ROOT / "docs/population_representation_plan.json"
CONFIGS = tuple(ROOT / "config" / name for name in ("validation_v4.toml", "eda_v4.toml", "behavioral.toml"))
_RUNTIME_PACKAGES = ("pandas", "pyarrow", "numpy", "scikit-learn", "scipy", "hmmlearn", "pycatch22")
TRAINING = "full-training"


def execution_scope(purpose, locked):
    if purpose != TRAINING:
        return make_scope(purpose, locked)
    profile, largest = make_scope("p960", locked)
    training = {key for key, row in locked.rows.items() if row["split"] == "train"}
    accounts = (*profile.accounts, *sorted(training.difference(profile.accounts)))
    scope = replace(profile, accounts=accounts, purpose=TRAINING, output_root=str(OUTPUT / TRAINING))
    TrainingFitScope.from_scope(scope, locked)
    return scope, largest


@dataclass(frozen=True, slots=True)
class RepresentationPlan:
    records: tuple[dict, ...]
    sha256: str

    @classmethod
    def approved(cls):
        value = json.loads(PORTFOLIO.read_bytes())
        records = tuple(value["representations"])
        if (len({item["id"] for item in records}) != len(records)
                or Counter(item["role"] for item in records) != {"recommended": 5, "alternative": 12, "conditional": 2}
                or {item["family"] for item in records if item["role"] == "recommended"} != {"F0", "F1", "F2", "F3", "F4"}):
            raise ValueError("Invalid approved population portfolio")
        return cls(records, file_sha256(PORTFOLIO))


def runtime_fingerprint():
    return {"python": platform.python_version(), **{package: version(package) for package in _RUNTIME_PACKAGES}}


def code_fingerprints():
    base = ROOT / "src/gambling_research"
    files = set(base.rglob("*.py"))
    files.update((ROOT / "audit").glob("*_session_pilot.py"))
    files.update(ROOT / "audit" / name for name in (
        "f1_game_aware_pilot.py", "marker_phase_a_inputs.py", "behavioral_marker_phase_b.py",
        "behavioral_marker_review_amendment.py", "marker_candidates_f01.py", "marker_candidates_f234.py",
        "marker_phase_b_f01.py", "marker_phase_b_f234.py",
    ))
    return {str(file.relative_to(ROOT)): file_sha256(file) for file in sorted(files)}


def account_code_fingerprints(code):
    # Scope planning, publication and fitting do not enter account-local
    # preparation. Hash the wire/preparation interfaces and their kernels.
    import inspect
    from . import f3, f4

    included = {key: value for key, value in code.items()
                if "/population/" not in key or key.endswith(("/scope.py", "/f012.py", "/extract.py"))}
    sections = {
        "f3": (f3.prepare_account, f3._json, f3._wire_token, f3._sensitivity_edits, f3.write_tokens),
        "f4": (f4.prepare_account, f4._wire, f4._write_record, f4.write_account),
    }
    included.update({name: fingerprint([inspect.getsource(item) for item in items]) for name, items in sections.items()})
    return included


def authenticate_marker_manifest():
    path = ACCEPTED / "behavioral-markers-phase-b-amended-v1/bundle/manifest.json"
    if file_sha256(path) != MARKER_SHA256:
        raise ValueError("Accepted marker amendment manifest does not match its pinned digest")
    manifest = json.loads(path.read_bytes())
    if (manifest["active_catalog"] != {"primary_pilot_definitions": 264, "logical_markers": 300, "physical": 186,
                                      "observation_grids": 53, "f3_reference": 72, "f3_pilot_alias": 36,
                                      "occupancy_alias": 6}
            or manifest["protected_paths_verified"] != 1031):
        raise ValueError("Accepted marker amendment inventory differs")
    for name, digest in manifest["artifacts_sha256"].items():
        if file_sha256(path.parent / name) != digest:
            raise ValueError("Accepted marker delta payload differs")
    return manifest["active_catalog"]


def make_plan(purpose, locked, resources):
    scope, largest = execution_scope(purpose, locked)
    code = code_fingerprints()
    runtime = runtime_fingerprint()
    configs = {file.name: file_sha256(file) for file in CONFIGS}
    portfolio = RepresentationPlan.approved()
    marker = authenticate_marker_manifest()
    roster = {"purpose": purpose, "partition": "train", "ordered_accounts": scope.accounts,
              "split_sha256": scope.split_sha256,
              "selection": ("complete-lock-p960-prefix-v1" if purpose == TRAINING
                            else "nested-pilot-package-size-quintile-v1"),
              "targeted_largest": largest}
    inputs = {"dataset": scope.dataset, "source_contracts": scope.provider_contracts, "source_roots": scope.source_roots,
              "split_sha256": scope.split_sha256, "namespace": scope.namespace, "fx_sha256": scope.fx_sha256,
              "topology": scope.topology, "configs": configs, "code_sha256": fingerprint(account_code_fingerprints(code)),
              "runtime_sha256": fingerprint(runtime)}
    groups = shards(scope.accounts, resources.shard_accounts)
    plan = {"version": 1, "scope": asdict(scope), "scope_sha256": scope.sha256,
            "roster_sha256": scope.roster_sha256, "roster_manifest_sha256": fingerprint(roster),
            "profile_roster": roster_metadata(scope, locked, largest), "shards": groups,
            "resources": asdict(resources), "portfolio_sha256": portfolio.sha256, "runtime": runtime, "code": code,
            "account_inputs": inputs, "marker_manifest_sha256": MARKER_SHA256, "marker_catalog": marker}
    return scope, roster, plan


def persist_plan(scope, roster, plan):
    restricted_directory(OUTPUT)
    directory = restricted_directory(Path(scope.output_root))
    roster_path = directory / "roster.json"
    if roster_path.exists():
        if fingerprint(json.loads(roster_path.read_bytes())) != fingerprint(roster):
            raise ValueError("Existing frozen roster differs")
    else:
        atomic_json(roster_path, roster)
    plans = restricted_directory(directory / "plans")
    path = plans / f"{fingerprint(plan)}.json"
    if not path.exists():
        atomic_json(path, plan)
    elif file_sha256(path) != fingerprint(plan):
        raise ValueError("Existing execution plan differs")
    return directory, path


def apply_native_thread_limit():
    # The runtime launcher imports pandas before this module. threadpoolctl also
    # limits BLAS libraries already loaded by pandas, NumPy or the HMM backend.
    for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "BLIS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[name] = "1"
    from importlib.util import find_spec
    import pyarrow
    from threadpoolctl import threadpool_limits

    if find_spec("numexpr") is not None:
        import numexpr

        numexpr.set_num_threads(1)
    pyarrow.set_cpu_count(1)
    pyarrow.set_io_thread_count(1)
    return threadpool_limits(limits=1)
