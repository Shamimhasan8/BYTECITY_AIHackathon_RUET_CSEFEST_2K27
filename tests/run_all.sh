#!/usr/bin/env bash
# Runs every offline check. Exit code is non-zero if any suite fails.
set -eo pipefail
cd "$(dirname "$0")/.."
export COMPILER_MODE=parser
python tests/test_parser.py
python tests/test_heldout.py | tail -1
python tests/test_mechanics.py 2>/dev/null | tail -1
python tests/test_llm_mock.py 2>/dev/null | grep '^ok'
python tests/test_cross_b.py 2>/dev/null | tail -1
python tests/test_p0_regression.py 2>/dev/null | tail -1
python tests/test_bugfix_final.py 2>/dev/null | tail -1
python tests/replay.py 2>/dev/null | tail -1
python tests/oracle/run.py 1 50 2>/dev/null | grep nights=
echo "ALL SUITES OK"
