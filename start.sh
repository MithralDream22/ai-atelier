#!/usr/bin/env bash
# AI Atelier launcher for macOS / Linux
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Setting up AI Atelier (first run only, needs internet)..."
  PY=$(command -v python3 || command -v python)
  if [ -z "$PY" ]; then echo "Python 3.9+ is required: https://www.python.org/downloads/"; exit 1; fi
  "$PY" -m venv .venv || exit 1
  .venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt || exit 1
fi
exec .venv/bin/python -m atelier "$@"
