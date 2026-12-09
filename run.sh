#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 demo.py
python3 pipeline.py "$@"
