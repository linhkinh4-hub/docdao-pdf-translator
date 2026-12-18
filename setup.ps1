param(
  [switch]$WithOcr,
  [switch]$NoAssets
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "[1/5] Kiem tra Python / uv..."
$HasUv = $null -ne (Get-Command uv -ErrorAction SilentlyContinue)
if ($HasUv) {
  if (-not (Test-Path ".venv")) {
    uv venv .venv --python 3.12
    if ($LASTEXITCODE -ne 0) { uv venv .venv --python 3.11 }
  }
  Write-Host "[2/5] Cai dat thu vien qua uv..."
  uv pip install --python .venv\Scripts\python.exe -r requirements.txt
  if ($WithOcr) {
    uv pip install --python .venv\Scripts\python.exe -r requirements-ocr.txt
  }
  uv pip install --python .venv\Scripts\python.exe --no-deps -e .
} else {
  if (-not (Test-Path ".venv")) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
      py -3.12 -m venv .venv
      if ($LASTEXITCODE -ne 0) { py -3.11 -m venv .venv }
    } else {
      python -m venv .venv
    }
  }
  Write-Host "[2/5] Cai dat thu vien qua pip..."
  .\.venv\Scripts\python.exe -m pip install --upgrade pip
  .\.venv\Scripts\python.exe -m pip install -r requirements.txt
  if ($WithOcr) {
    .\.venv\Scripts\python.exe -m pip install -r requirements-ocr.txt
  }
  .\.venv\Scripts\python.exe -m pip install --no-deps -e .
}

Write-Host "[3/5] Tao thu muc input/output va .env..."
New-Item -ItemType Directory -Force -Path input, output | Out-Null
if (-not (Test-Path ".env") -and (Test-Path ".env.example")) {
  Copy-Item .env.example .env
}

if (-not $NoAssets) {
  Write-Host "[4/5] Tai truoc model bo cuc offline (doclayout.onnx)..."
  try {
    .\.venv\Scripts\python.exe scripts\fetch_assets.py
  } catch {
    Write-Warning "Chua tai duoc asset luc nay (se tu tai khi dich)."
  }
}

Write-Host "[5/5] Kiem tra trang thai he thong:"
.\.venv\Scripts\docdao-pdf.exe doctor
Write-Host ""
Write-Host "Hoan tat! Chay '.\.venv\Scripts\docdao-pdf.exe setup --live' de dien/kiem tra API key hoac mo thu muc trong Antigravity."
