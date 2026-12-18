"""Pre-flight environment, offline-asset, OCR, license, and API diagnostic tool (`docdao-pdf doctor`)."""

from __future__ import annotations

import importlib
import importlib.util
import os
import platform
import sys
import time
from pathlib import Path
from typing import Any

from docdao_pdf.config import ConfigError, ProviderConfig, resolve_provider_config
from docdao_pdf.license_client import LicenseClient, LicenseError, resolve_license_config
from docdao_pdf.pipeline import REPO_ROOT, ensure_local_model_env


def _mask_secret(secret: str) -> str:
    if not secret:
        return "(trống)"
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}...{secret[-4:]}"


def _find_cached_layout_model() -> Path | None:
    ensure_local_model_env()
    env_p = os.environ.get("PDF_TRANSLATE_MODEL", "").strip()
    if env_p and Path(env_p).is_file():
        return Path(env_p)
    babeldoc_dir = Path.home() / ".cache" / "babeldoc" / "models"
    if babeldoc_dir.is_dir():
        found = next(babeldoc_dir.rglob("*.onnx"), None)
        if found:
            return found
    return None


def run_doctor(
    *,
    live_ping: bool = False,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    license_key: str | None = None,
    license_api_url: str | None = None,
) -> dict[str, Any]:
    """Inspect dependencies, bundled pdf2zh/fonts, layout cache, OCR, license, and `.env`."""
    req_mods = ("pymupdf", "babeldoc", "onnxruntime", "pikepdf", "yaml", "requests")
    missing_mods = [m for m in req_mods if importlib.util.find_spec(m) is None]

    fonts_dir = REPO_ROOT / "app" / "fonts"
    req_fonts = ("BeVietnamPro-Regular.ttf", "BeVietnamPro-Bold.ttf", "JetBrainsMono.ttf")
    missing_fonts = [f for f in req_fonts if not (fonts_dir / f).is_file()]

    core_ok = False
    core_version = ""
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    try:
        pdf2zh = importlib.import_module("pdf2zh")
        core_version = str(getattr(pdf2zh, "__version__", ""))
        core_ok = core_version == "1.9.11"
    except ImportError:
        core_ok = False

    layout_model = _find_cached_layout_model()
    ocr_ready = importlib.util.find_spec("rapidocr") is not None

    cfg_status: dict[str, Any] = {"configured": False}
    p_cfg: ProviderConfig | None = None
    try:
        p_cfg = resolve_provider_config(
            provider=provider, model=model, api_key=api_key, base_url=base_url, require_key=False
        )
        cfg_status = {
            "configured": bool(p_cfg.api_key),
            "provider": p_cfg.provider,
            "model": p_cfg.model,
            "base_url": p_cfg.base_url,
            "api_key_masked": _mask_secret(p_cfg.api_key),
        }
    except ConfigError as exc:
        cfg_status = {"configured": False, "error": str(exc)}

    lic_status: dict[str, Any] = {"configured": False}
    try:
        l_key, l_url = resolve_license_config(
            license_key=license_key, api_url=license_api_url, require_key=False
        )
        lic_status = {
            "configured": bool(l_key),
            "key_masked": _mask_secret(l_key),
            "api_url": l_url,
            "momo_account": "0358495217",
        }
        if live_ping:
            client = LicenseClient(l_url)
            if l_key:
                try:
                    session = client.open_session(l_key)
                    lic_status["valid"] = True
                    lic_status["mode"] = session.mode
                    lic_status["devices"] = f"{session.devices_used}/{session.max_devices}"
                    lic_status["engine_version"] = session.engine_version
                except (LicenseError, ConfigError) as exc:
                    lic_status["valid"] = False
                    lic_status["error"] = str(exc)

                if p_cfg is not None:
                    if not p_cfg.api_key:
                        cfg_status["live_ping"] = {"ok": False, "error": "Chưa có API key trong `.env` hoặc `--api-key`."}
                    else:
                        t0 = time.monotonic()
                        try:
                            ping_res = client.health_check_llm(l_key, p_cfg)
                            cfg_status["live_ping"] = {
                                "ok": bool(ping_res.get("ok")),
                                "latency_ms": round((time.monotonic() - t0) * 1000, 1),
                            }
                        except (LicenseError, ConfigError) as exc:
                            cfg_status["live_ping"] = {"ok": False, "error": str(exc)}
            else:
                try:
                    pricing = client.fetch_pricing()
                    lic_status["server_reachable"] = True
                    lic_status["price_vnd"] = pricing.get("priceVnd", 500000)
                except LicenseError as exc:
                    lic_status["server_reachable"] = False
                    lic_status["error"] = str(exc)
                if p_cfg is not None and not p_cfg.api_key:
                    cfg_status["live_ping"] = {"ok": False, "error": "Chưa có API key trong `.env` hoặc `--api-key`."}
                elif p_cfg is not None:
                    cfg_status["live_ping"] = {
                        "ok": False,
                        "error": "Cần có DOCDAO_LICENSE_KEY để kiểm tra API LLM qua máy chủ Đọc Dạo.",
                    }
    except (LicenseError, ConfigError) as exc:
        lic_status = {"configured": False, "error": str(exc)}

    ready = (
        not missing_mods
        and not missing_fonts
        and core_ok
        and bool(cfg_status.get("configured"))
        and bool(lic_status.get("configured"))
    )
    if live_ping:
        ready = ready and bool((cfg_status.get("live_ping") or {}).get("ok")) and bool(lic_status.get("valid"))

    hints: list[str] = []
    if missing_mods:
        hints.append(f"Cài thiếu gói lõi: uv pip install -r requirements.txt ({', '.join(missing_mods)})")
    if not lic_status.get("configured"):
        hints.append(
            "Thiếu mã bản quyền Đọc Dạo (500k MoMo 0358495217): chạy `.venv/bin/docdao-pdf buy --wait` "
            "hoặc nhập Key bằng `.venv/bin/docdao-pdf activate <DDPF-XXXX-XXXX-XXXX>`."
        )
    if not cfg_status.get("configured"):
        hints.append("Nạp API key dịch thuật (Gemini/OpenAI): `.venv/bin/docdao-pdf setup --provider gemini --api-key <KEY>`.")
    if layout_model is None:
        hints.append("Chạy `.venv/bin/python scripts/fetch_assets.py` nếu muốn tải trước model bố cục để dùng offline.")
    if not ocr_ready:
        hints.append("PDF scan ảnh cần thêm OCR: `uv pip install -r requirements-ocr.txt` (PDF chữ số không cần).")

    return {
        "ready": ready,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "missing_dependencies": missing_mods,
        "bundled_core": {"ok": core_ok, "version": core_version},
        "bundled_fonts_ok": not missing_fonts,
        "missing_fonts": missing_fonts,
        "layout_model_cached": str(layout_model) if layout_model else None,
        "ocr_ready": ocr_ready,
        "license": lic_status,
        "llm": cfg_status,
        "hints": hints,
    }
