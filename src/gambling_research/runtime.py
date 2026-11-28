"""Launch research commands with the verified pandas runtime settings."""

import argparse
from runpy import run_module
import sys

import pandas as pd


def python_string_storage():
    """Use Python-backed pandas strings for the active operation."""
    return pd.option_context("mode.string_storage", "python")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", help="Module to execute as __main__")
    parser.add_argument("arguments", nargs=argparse.REMAINDER, help="Arguments for the module")
    args = parser.parse_args()

    original_argv = sys.argv
    sys.argv = [args.module, *args.arguments]
    try:
        with python_string_storage():
            run_module(args.module, run_name="__main__", alter_sys=True)
    finally:
        sys.argv = original_argv


if __name__ == "__main__":
    main()
