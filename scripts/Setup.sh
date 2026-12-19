#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ ! -x .venv/bin/python ]; then
    if [ -e .venv ]; then
        echo 'Use a separate DeepYomi source folder for each OS (.venv already exists).' >&2
        exit 1
    fi
    python=""
    for candidate in python3 python3.14 python3.13 python3.12 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
        if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3,12))' 2>/dev/null; then
            python=$candidate
            break
        fi
    done
    if [ -z "$python" ]; then
        echo 'Python 3.12+ is required. See README.md.' >&2
        exit 1
    fi
    "$python" -m venv .venv || { echo 'Install Python with venv support (e.g. python3-venv).' >&2; exit 1; }
fi
.venv/bin/python -m pip install --disable-pip-version-check -r app/requirements.txt
echo 'Ready. Run ./scripts/DeepYomi.command'
