"""Interactive/non-interactive `.env` configurator & license/asset setup (`docdao-pdf setup`)."""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path
from typing import Any

from docdao_pdf.config import DEFAULT_GEMINI_MODEL, DEFAULT_OPENAI_BASE_URL, DEFAULT_OPENAI_MODEL
from docdao_pdf.doctor import run_doctor
from docdao_pdf.license_client import DEFAULT_DOCDAO_API_URL
from docdao_pdf.pipeline import REPO_ROOT


def upsert_env_file(env_path: Path, updates: dict[str, str], *, template_path: Path | None = None) -> Path:
    """Create or update `.env` keys in-place while preserving comments and defaults."""
    dest = env_path.expanduser().resolve()
    if dest.is_file():
        lines = dest.read_text(encoding="utf-8").splitlines()
    elif template_path is not None and template_path.is_file():
        lines = template_path.read_text(encoding="utf-8").splitlines()
    else:
        lines = []

    seen: set[str] = set()
    new_lines: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip().removeprefix("export ").strip()
            if key in updates:
                new_lines.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        new_lines.append(raw)

    for key, val in updates.items():
        if key not in seen:
            new_lines.append(f"{key}={val}")

    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass
    return dest


def run_setup(
    *,
    provider: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    license_key: str | None = None,
    license_api_url: str | None = None,
    env_path: Path | None = None,
    fetch_assets: bool = False,
    live_ping: bool = False,
) -> dict[str, Any]:
    """Configure `.env` (LLM + Doc Dao license), optionally fetch offline assets, and verify via doctor."""
    target_env = env_path or (REPO_ROOT / ".env")
    template_env = REPO_ROOT / ".env.example"

    chosen_provider = (provider or "").strip().lower()
    key = (api_key or "").strip()
    mdl = (model or "").strip()
    b_url = (base_url or "").strip()
    lic_key = (license_key or "").strip().upper()
    lic_url = (license_api_url or "").strip().rstrip("/")

    if not chosen_provider:
        if sys.stdin.isatty():
            ans = input("Chọn nhà cung cấp API [1 = Gemini (mặc định), 2 = OpenAI-compatible]: ").strip()
            chosen_provider = "openai" if ans in {"2", "openai"} else "gemini"
        else:
            chosen_provider = "gemini"

    if chosen_provider not in {"gemini", "openai"}:
        raise ValueError(f"Provider không hợp lệ: {chosen_provider!r} (chọn 'gemini' hoặc 'openai').")

    if not key and sys.stdin.isatty():
        label = "GEMINI_API_KEY" if chosen_provider == "gemini" else "OPENAI_API_KEY"
        key = getpass.getpass(f"Nhập {label} (Enter nếu muốn tự điền vào .env sau): ").strip()

    if chosen_provider == "openai" and not b_url and sys.stdin.isatty():
        custom = input(f"Base URL [{DEFAULT_OPENAI_BASE_URL}]: ").strip()
        b_url = custom or DEFAULT_OPENAI_BASE_URL

    if not lic_key and not os.environ.get("DOCDAO_LICENSE_KEY") and sys.stdin.isatty():
        lic_key = input("Nhập DOCDAO_LICENSE_KEY nếu đã có (Enter để mua qua `docdao-pdf buy`): ").strip().upper()

    updates: dict[str, str] = {"LLM_PROVIDER": chosen_provider}
    if lic_url:
        updates["DOCDAO_API_URL"] = lic_url
        os.environ["DOCDAO_API_URL"] = lic_url
    elif not os.environ.get("DOCDAO_API_URL"):
        updates["DOCDAO_API_URL"] = DEFAULT_DOCDAO_API_URL
    if lic_key:
        updates["DOCDAO_LICENSE_KEY"] = lic_key
        os.environ["DOCDAO_LICENSE_KEY"] = lic_key

    if chosen_provider == "gemini":
        if key:
            updates["GEMINI_API_KEY"] = key
            os.environ["GEMINI_API_KEY"] = key
        updates["GEMINI_MODEL"] = mdl or DEFAULT_GEMINI_MODEL
        os.environ["GEMINI_MODEL"] = updates["GEMINI_MODEL"]
    else:
        if key:
            updates["OPENAI_API_KEY"] = key
            os.environ["OPENAI_API_KEY"] = key
        updates["OPENAI_MODEL"] = mdl or DEFAULT_OPENAI_MODEL
        updates["OPENAI_BASE_URL"] = b_url or DEFAULT_OPENAI_BASE_URL
        os.environ["OPENAI_MODEL"] = updates["OPENAI_MODEL"]
        os.environ["OPENAI_BASE_URL"] = updates["OPENAI_BASE_URL"]
    os.environ["LLM_PROVIDER"] = chosen_provider

    written_env = upsert_env_file(target_env, updates, template_path=template_env)

    assets_fetched = False
    if fetch_assets:
        root_str = str(REPO_ROOT)
        if root_str not in sys.path:
            sys.path.insert(0, root_str)
        from scripts.fetch_assets import main as fetch_assets_main

        rc = fetch_assets_main()
        assets_fetched = rc == 0

    diag = run_doctor(
        live_ping=live_ping and bool(key),
        license_key=lic_key or None,
        license_api_url=lic_url or None,
    )
    return {
        "env_file": str(written_env),
        "provider": chosen_provider,
        "assets_fetched": assets_fetched,
        "doctor": diag,
    }
