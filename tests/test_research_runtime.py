import importlib
import os
from pathlib import Path
import subprocess
import sys

import pandas as pd
import pytest

from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.extraction import prepare_history, prepare_window
from gambling_research.loader import load_file
from gambling_research.runtime import python_string_storage


def test_import_and_repeated_initialization_preserve_caller_setting():
    pytest.importorskip("pyarrow")
    with pd.option_context("mode.string_storage", "pyarrow"):
        importlib.reload(importlib.import_module("gambling_research.runtime"))
        assert pd.Series(["game"], dtype="string").dtype.storage == "pyarrow"
        with python_string_storage():
            assert pd.Series(["game"], dtype="string").dtype.storage == "python"
            with python_string_storage():
                assert pd.options.mode.string_storage == "python"
            assert pd.options.mode.string_storage == "python"
        assert pd.options.mode.string_storage == "pyarrow"


def test_runtime_preserves_financial_only_admission_and_nanosecond_cutoff(tmp_path):
    pytest.importorskip("pyarrow")
    path = tmp_path / "account.csv"
    configuration = ValidationConfig()
    path.write_text(
        ",".join(configuration.required_columns) + "\n"
        "synthetic,credit,1,2025-01-02T00:00:00.000000099Z,DepositWithdraw,,,,1.00,1.00,\n"
        "synthetic,round,2,2025-01-02T00:00:00.000000100Z,ROUND,game,1.00,0.00,,0.00,REAL\n",
        encoding="utf-8",
    )
    cutoff = pd.Timestamp("2025-01-02T00:00:00.000000100Z")
    with pd.option_context("mode.string_storage", "pyarrow"), python_string_storage():
        history = load_file(path)
        admitted = prepare_history(history, "synthetic", "EUR", configuration, EDAConfig())
        window = prepare_window(history, "synthetic", "EUR", cutoff, 1, configuration, EDAConfig())
    assert admitted.rounds["event_id"].tolist() == ["round"]
    assert window.events["event_id"].tolist() == ["credit"]
    assert window.rounds.empty


def test_launcher_initializes_before_module_import_and_in_fork_worker(tmp_path):
    pytest.importorskip("pyarrow")
    if not hasattr(os, "fork"):
        pytest.skip("Session fitting workers require POSIX fork")

    module = tmp_path / "runtime_fixture.py"
    module.write_text(
        """import os
import sys
import pandas as pd

assert pd.options.mode.string_storage == "python"
assert pd.Series(["game"], dtype="string").dtype.storage == "python"
assert sys.argv[1:] == ["--sample", "with spaces", "--help"]
child = os.fork()
if child == 0:
    os._exit(0 if pd.Series(["game"], dtype="string").dtype.storage == "python" else 9)
_, status = os.waitpid(child, 0)
assert os.waitstatus_to_exitcode(status) == 0
raise SystemExit(17)
""",
        encoding="utf-8",
    )
    source = Path(__file__).resolve().parents[1] / "src"
    paths = [str(tmp_path), str(source)]
    if os.environ.get("PYTHONPATH"):
        paths.append(os.environ["PYTHONPATH"])
    env = os.environ | {"PYTHONPATH": os.pathsep.join(paths)}
    result = subprocess.run(
        [sys.executable, "-m", "gambling_research.runtime", "runtime_fixture", "--sample", "with spaces", "--help"],
        env=env, capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 17, result.stderr
