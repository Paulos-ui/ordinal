#!/usr/bin/env bash
# Run project Python inside WSL with a WSL-side venv (much faster than Windows Python under antivirus scanning).
cd "$(dirname "$0")/.." && exec "${ORDINAL_VENV:-$HOME/.venvs/ordinal}/bin/python" -u "$@"
