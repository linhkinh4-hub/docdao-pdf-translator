"""Configuration and `.env` loader for Doc Dao PDF Translator."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"


class ConfigError(ValueError):
    """Raised when required provider configuration or API credentials are invalid."""


def load_dotenv(env_path: Path | str | None = None) -> dict[str, str]:
    """Load `KEY=VALUE` pairs from `.env` into `os.environ` without overwriting existing vars."""
    candidates = [Path(env_path)] if env_path else [Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"]
    loaded: dict[str, str] = {}
    target = next((p for p in candidates if p.is_file()), None)
    if target is None:
        return loaded
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)
            loaded[key] = os.environ[key]
    return loaded


@dataclass(frozen=True)
class ProviderConfig:
    """Normalized LLM provider connection settings."""

    provider: str
    api_key: str
    model: str
    base_url: str
    timeout_sec: int = 120


@dataclass(frozen=True)
class TranslationConfig:
    """Batching, concurrency, OCR, auto-split, and QA parameters for a PDF translation run."""

    source_lang: str = "auto"
    target_lang: str = "vi"
    batch_size: int = 12
    max_batch_chars: int = 4200
    concurrency: int = 2
    max_retries: int = 2
    ocr_mode: str = "auto"
    auto_glossary: bool = True
    threads: int = 4
    auto_split_over: int = 120
    max_chapter_pages: int = 60
    min_length_ratio: float = 0.35
    max_length_ratio: float = 2.40


def _env_int(name: str, default: int, *, minimum: int = 1, maximum: int = 3600) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"Biến môi trường {name} phải là số nguyên, nhận: {raw!r}") from exc
    return max(minimum, min(maximum, value))


def resolve_provider_config(
    *,
    provider: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout_sec: int | None = None,
    env_file: Path | str | None = None,
    require_key: bool = True,
) -> ProviderConfig:
    """Build `ProviderConfig` from CLI arguments, process env, and `.env`."""
    load_dotenv(env_file)
    chosen = (provider or os.environ.get("LLM_PROVIDER") or "gemini").strip().lower()
    if chosen not in {"gemini", "openai"}:
        raise ConfigError(f"LLM_PROVIDER không hợp lệ: {chosen!r} (chỉ hỗ trợ 'gemini' hoặc 'openai').")

    timeout = timeout_sec if timeout_sec is not None else _env_int("REQUEST_TIMEOUT_SEC", 120, minimum=10, maximum=900)
    if chosen == "gemini":
        key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
        mdl = (model or os.environ.get("GEMINI_MODEL") or os.environ.get("LLM_MODEL") or DEFAULT_GEMINI_MODEL).strip()
        url = (base_url or os.environ.get("GEMINI_BASE_URL") or DEFAULT_GEMINI_BASE_URL).strip().rstrip("/")
    else:
        key = (api_key or os.environ.get("OPENAI_API_KEY") or "").strip()
        mdl = (model or os.environ.get("OPENAI_MODEL") or os.environ.get("LLM_MODEL") or DEFAULT_OPENAI_MODEL).strip()
        url = (base_url or os.environ.get("OPENAI_BASE_URL") or DEFAULT_OPENAI_BASE_URL).strip().rstrip("/")
        if url.endswith("/chat/completions"):
            url = url[: -len("/chat/completions")].rstrip("/")

    if require_key and not key:
        env_var = "GEMINI_API_KEY" if chosen == "gemini" else "OPENAI_API_KEY"
        raise ConfigError(f"Thiếu {env_var}. Hãy điền vào file `.env` hoặc truyền `--api-key`.")
    return ProviderConfig(provider=chosen, api_key=key, model=mdl, base_url=url, timeout_sec=timeout)


def resolve_translation_config(
    *,
    source_lang: str | None = None,
    batch_size: int | None = None,
    max_batch_chars: int | None = None,
    concurrency: int | None = None,
    max_retries: int | None = None,
    ocr_mode: str | None = None,
    auto_glossary: bool = True,
    threads: int | None = None,
    auto_split_over: int | None = None,
    max_chapter_pages: int | None = None,
) -> TranslationConfig:
    """Build `TranslationConfig` from CLI overrides and `.env` defaults."""
    load_dotenv()
    ocr = (ocr_mode or os.environ.get("OCR_MODE") or "auto").strip().lower()
    if ocr not in {"auto", "off", "standard", "enhanced"}:
        raise ConfigError(f"OCR mode không hợp lệ: {ocr!r} (chọn: auto, off, standard, enhanced).")
    return TranslationConfig(
        source_lang=(source_lang or os.environ.get("SOURCE_LANG") or "auto").strip(),
        batch_size=batch_size if batch_size is not None else _env_int("BATCH_SIZE", 12, minimum=1, maximum=40),
        max_batch_chars=max_batch_chars if max_batch_chars is not None else _env_int("MAX_BATCH_CHARS", 4200, minimum=500, maximum=24000),
        concurrency=concurrency if concurrency is not None else _env_int("CONCURRENCY", 2, minimum=1, maximum=8),
        max_retries=max_retries if max_retries is not None else _env_int("MAX_RETRIES", 2, minimum=0, maximum=5),
        ocr_mode=ocr,
        auto_glossary=auto_glossary,
        threads=threads if threads is not None else _env_int("PDF_THREADS", 4, minimum=1, maximum=8),
        auto_split_over=auto_split_over if auto_split_over is not None else _env_int("AUTO_SPLIT_OVER_PAGES", 120, minimum=0, maximum=2000),
        max_chapter_pages=max_chapter_pages if max_chapter_pages is not None else _env_int("MAX_CHAPTER_PAGES", 60, minimum=5, maximum=400),
    )
