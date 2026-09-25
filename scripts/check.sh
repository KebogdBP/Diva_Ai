#!/usr/bin/env sh
set -eu

PATH="$(pwd)/.venv/bin:$PATH"
export PATH

.venv/bin/ruff format --check .
.venv/bin/ruff check .
.venv/bin/mypy
.venv/bin/pytest
.venv/bin/python -m build
