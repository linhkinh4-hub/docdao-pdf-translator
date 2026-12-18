#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

WITH_OCR=0
FETCH_ASSETS=1
for arg in "$@"; do
  case "$arg" in
    --with-ocr) WITH_OCR=1 ;;
    --no-assets) FETCH_ASSETS=0 ;;
    *)
      echo "Tham so khong hop le: $arg (ho tro: --with-ocr, --no-assets)" >&2
      exit 2
      ;;
  esac
done

echo "[1/5] Kiem tra Python / uv..."
pick_python() {
  for cand in python3.12 python3.11 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info < (3, 13) else 1)' 2>/dev/null; then
        echo "$cand"
        return 0
      fi
    fi
  done
  return 1
}

if command -v uv >/dev/null 2>&1; then
  if [ ! -d ".venv" ]; then
    uv venv .venv --python 3.12 || uv venv .venv --python 3.11
  fi
  echo "[2/5] Cai dat thu vien loi PDF & LLM qua uv..."
  uv pip install --python .venv/bin/python -r requirements.txt
  if [ "$WITH_OCR" -eq 1 ]; then
    echo "[2b] Cai dat ho tro OCR scan (rapidocr)..."
    uv pip install --python .venv/bin/python -r requirements-ocr.txt
  fi
  uv pip install --python .venv/bin/python --no-deps -e .
else
  PY_BIN="$(pick_python || true)"
  if [ -z "$PY_BIN" ]; then
    echo "[Loi] Can Python 3.11 hoac 3.12 (hoac cai 'uv': https://docs.astral.sh/uv/)." >&2
    exit 1
  fi
  if [ ! -d ".venv" ]; then
    "$PY_BIN" -m venv .venv
  fi
  echo "[2/5] Cai dat thu vien loi PDF & LLM qua pip..."
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
  if [ "$WITH_OCR" -eq 1 ]; then
    echo "[2b] Cai dat ho tro OCR scan (rapidocr)..."
    .venv/bin/python -m pip install -r requirements-ocr.txt
  fi
  .venv/bin/python -m pip install --no-deps -e .
fi

echo "[3/5] Khoi tao thu muc input/output va file .env..."
mkdir -p input output
if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  chmod 600 .env || true
  echo "  -> Da tao .env tu .env.example (hay dien API key hoac chay: .venv/bin/docdao-pdf setup)"
fi

if [ "$FETCH_ASSETS" -eq 1 ]; then
  echo "[4/5] Tai truoc model bo cuc offline (doclayout.onnx)..."
  .venv/bin/python scripts/fetch_assets.py || echo "  -> Canh bao: chua tai duoc asset luc nay (se tu tai khi dich)."
else
  echo "[4/5] Bo qua tai asset (--no-assets)."
fi

echo "[5/5] Kiem tra trang thai he thong:"
.venv/bin/docdao-pdf doctor || true
echo ""
echo "Hoan tat cai dat! Chay '.venv/bin/docdao-pdf setup --live' de dien/kiem tra API key hoac mo thu muc nay trong Antigravity."
