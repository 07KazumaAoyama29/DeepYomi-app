#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ -x ./DeepYomi ]; then
    exec ./DeepYomi "$@"
fi
cd ..
if ! .venv/bin/python -c 'import sys,PIL,pypdf,jwt,cryptography,keyring,jsonschema; assert sys.version_info >= (3,12)' 2>/dev/null; then
    sh ./scripts/Setup.sh
fi
if [ "${1:-}" = test ]; then
    PYTHONPATH="$PWD/app:$PWD/scripts" .venv/bin/python -X utf8 -m unittest discover -s tests -v
    node tests/test_render.mjs
    node tests/test_preview.mjs
    exec node tests/test_ui.mjs
fi
exec .venv/bin/python -X utf8 app/server.py "$@"
