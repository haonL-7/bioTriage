#!/usr/bin/env bash
# Baiwen Desktop bootstrap (macOS / Linux)
#   - finds Python 3.11 or 3.12
#   - creates a venv at ~/.baiwen-desktop/venv
#   - installs arc-state (the "state" CLI) + huggingface_hub
#   - downloads the SE-600M model from Hugging Face (hf-mirror fallback)
# Usage: bash install.sh
set -u

ROOT="${HOME}/.baiwen-desktop"
VENV="${ROOT}/venv"
MODEL="${BAIWEN_MODEL_DIR:-${ROOT}/SE-600M}"

echo
echo "Baiwen Desktop - SE-600M (Arc Institute State)"
echo "https://github.com/arcinstitute/state  (CC BY-NC-SA 4.0, non-commercial)"
echo

PY=""
for c in python3.12 python3.11 python3 python; do
  if command -v "$c" >/dev/null 2>&1; then
    v="$("$c" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
    if [ "$v" = "3.11" ] || [ "$v" = "3.12" ]; then PY="$c"; break; fi
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.11 or 3.12 was not found."
  echo "arc-state requires Python >= 3.11 and < 3.13 (3.13/3.14 will not work)."
  echo "Install it (e.g. brew install python@3.12, or https://www.python.org/downloads/) and run again."
  exit 1
fi
echo "Using $PY ($("$PY" --version 2>&1))"

mkdir -p "$ROOT"
"$PY" -m venv "$VENV" || { echo "Could not create a venv at $VENV"; exit 1; }
VPY="${VENV}/bin/python"

echo
echo "Installing arc-state + huggingface_hub (this pulls torch and can take a few minutes)..."
"$VPY" -m pip install --upgrade pip
if ! "$VPY" -m pip install --upgrade arc-state huggingface_hub; then
  echo "Retrying with the Tsinghua PyPI mirror..."
  "$VPY" -m pip install --upgrade -i https://pypi.tuna.tsinghua.edu.cn/simple arc-state huggingface_hub || {
    echo "pip install failed. Check your network and try again."; exit 1; }
fi

echo
echo "Downloading SE-600M into $MODEL (about 3 GB)..."
export BAIWEN_MODEL_DIR="$MODEL"
DL="import os; from huggingface_hub import snapshot_download; print(snapshot_download('arcinstitute/SE-600M', local_dir=os.environ['BAIWEN_MODEL_DIR']))"
if ! "$VPY" -c "$DL"; then
  echo "Retrying via hf-mirror.com..."
  if ! HF_ENDPOINT="https://hf-mirror.com" "$VPY" -c "$DL"; then
    echo "Model download failed. Download arcinstitute/SE-600M manually into: $MODEL"
    exit 1
  fi
fi

STATE="${VENV}/bin/state"
echo
echo "Done."
echo "  state CLI : $STATE"
echo "  model     : $MODEL"
echo
echo "Embed a dataset (.h5ad):"
echo "  \"$STATE\" emb transform --model-folder \"$MODEL\" --input X.h5ad --output Y.h5ad"
echo
echo "Tip: add $VENV/bin to PATH to just type 'state ...'."
