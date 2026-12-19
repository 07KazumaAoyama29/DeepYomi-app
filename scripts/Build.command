#!/bin/sh
# Build locally, using this machine's OS and Python architecture.
set -eu
cd "$(dirname "$0")/.."
if [ ! -x .venv/bin/python ]; then
    sh ./scripts/Setup.sh
fi
if [ ! -x .build-venv/bin/python ]; then
    .venv/bin/python -m venv .build-venv
fi
.build-venv/bin/python -m pip install --disable-pip-version-check -r scripts/requirements-build.txt
exec .build-venv/bin/python -X utf8 scripts/build_release.py
