"""Glossary loading, PDF preview extraction, and LLM auto-glossary generation."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf
import yaml

from docdao_pdf.config import ProviderConfig
from docdao_pdf.license_client import LicenseClient

GLOSSARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "author": {"type": "string"},
        "domain": {"type": "string"},
        "tone": {"type": "string"},
        "extra_rules": {"type": "array", "items": {"type": "string"}},
        "terms": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"src": {"type": "string"}, "vi": {"type": "string"}},
                "required": ["src", "vi"],
            },
        },
    },
    "required": ["title", "author", "domain", "tone", "extra_rules", "terms"],
}


@dataclass
class BookMeta:
    """Normalized document profile and terminology map used across translation batches."""

    title: str
    author: str = "Không rõ"
    domain: str = "Tổng quát"
    tone: str = "Học thuật / Chuyên môn sáng rõ, tự nhiên"
    extra_rules: list[str] = field(default_factory=list)
    terms: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "author": self.author,
            "domain": self.domain,
            "tone": self.tone,
            "extra_rules": list(self.extra_rules),
            "terms": dict(self.terms),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, fallback_title: str = "") -> BookMeta:
        raw_terms = data.get("terms") or data.get("glossary") or {}
        terms = _normalize_terms(raw_terms)
        rules = [str(r).strip() for r in (data.get("extra_rules") or []) if str(r).strip()]
        return cls(
            title=str(data.get("title") or data.get("title_vi") or fallback_title).strip(),
            author=str(data.get("author") or "").strip(),
            domain=str(data.get("domain") or "").strip(),
            tone=str(data.get("tone") or "").strip(),
            extra_rules=rules,
            terms=terms,
        )


def _normalize_terms(raw: Any) -> dict[str, str]:
    terms: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            ks, vs = str(k).strip(), str(v).strip()
            if ks and vs:
                terms[ks] = vs
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                ks = str(item.get("src") or item.get("term") or "").strip()
                vs = str(item.get("vi") or item.get("dst") or "").strip()
                if ks and vs:
                    terms[ks] = vs
    return terms


def _parse_txt_glossary(text: str) -> BookMeta:
    terms: dict[str, str] = {}
    rules: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        upper = line.upper()
        if upper.startswith("PRESERVE:"):
            term = line.split(":", 1)[1].strip()
            if term:
                terms[term] = term
                rules.append(f"Giữ nguyên thuật ngữ: {term}")
            continue
        if upper.startswith(("TRANSLATE:", "CONTEXT:")):
            body = line.split(":", 1)[1].strip()
            for sep in ("->", "=>", "=", ":"):
                if sep in body:
                    k, v = body.split(sep, 1)
                    if k.strip() and v.strip():
                        terms[k.strip()] = v.strip()
                    break
            continue
        for sep in ("\t", "=>", "->", "=", ":"):
            if sep in line:
                k, v = line.split(sep, 1)
                if k.strip() and v.strip():
                    terms[k.strip()] = v.strip()
                break
    return BookMeta(title="", extra_rules=rules, terms=terms)


def load_glossary_file(path: Path) -> BookMeta:
    """Load user glossary from `.yaml`, `.yml`, `.json`, `.csv`, or `.txt`."""
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Không tìm thấy file glossary: {resolved}")
    suffix = resolved.suffix.lower()
    raw_text = resolved.read_text(encoding="utf-8")
    if suffix in {".yaml", ".yml"}:
        data = yaml.safe_load(raw_text) or {}
    elif suffix == ".json":
        data = json.loads(raw_text)
    elif suffix == ".csv":
        terms: dict[str, str] = {}
        with resolved.open(encoding="utf-8", newline="") as fh:
            for row in csv.reader(fh):
                if len(row) >= 2 and row[0].strip() and row[1].strip():
                    if row[0].strip().lower() in {"src", "source", "term"} and row[1].strip().lower() in {"vi", "dst", "target"}:
                        continue
                    terms[row[0].strip()] = row[1].strip()
        return BookMeta(title="", terms=terms)
    else:
        return _parse_txt_glossary(raw_text)

    if isinstance(data, dict) and any(k in data for k in ("terms", "glossary", "domain", "tone", "extra_rules", "title")):
        return BookMeta.from_dict(data, fallback_title="")
    if isinstance(data, dict):
        return BookMeta(title="", terms=_normalize_terms(data))
    if isinstance(data, list):
        return BookMeta(title="", terms=_normalize_terms(data))
    raise ValueError(f"Định dạng glossary không hợp lệ trong {resolved}")


def extract_pdf_preview(pdf_path: Path, *, max_pages: int = 10, max_chars: int = 5500) -> dict[str, Any]:
    """Extract PDF metadata, bookmark TOC, and opening prose at 0-token cost via PyMuPDF."""
    with pymupdf.open(str(pdf_path)) as doc:
        meta = {k: v for k, v in (doc.metadata or {}).items() if v}
        toc_lines = [
            f"{'  ' * max(0, int(lvl) - 1)}- {str(title).strip()} (tr.{pg})"
            for lvl, title, pg in (doc.get_toc(simple=True) or [])
            if str(title).strip()
        ]
        chunks: list[str] = []
        collected = 0
        for idx in range(min(max_pages, len(doc))):
            txt = (doc[idx].get_text("text") or "").strip()
            if not txt:
                continue
            chunks.append(f"[Page {idx + 1}]\n{txt}")
            collected += len(txt)
            if collected >= max_chars:
                break
        return {
            "page_count": len(doc),
            "metadata": meta,
            "toc": toc_lines[:40],
            "sample_text": "\n\n".join(chunks)[:max_chars],
        }


def merge_book_meta(auto_meta: BookMeta, user_meta: BookMeta | None) -> BookMeta:
    """Merge user-supplied glossary & rules onto auto-extracted metadata (user overrides)."""
    if user_meta is None:
        return auto_meta
    merged_terms = {**auto_meta.terms, **user_meta.terms}
    merged_rules = list(dict.fromkeys([*auto_meta.extra_rules, *user_meta.extra_rules]))
    return BookMeta(
        title=user_meta.title if user_meta.title not in {"", "Tài liệu PDF"} else auto_meta.title,
        author=user_meta.author if user_meta.author not in {"", "Không rõ"} else auto_meta.author,
        domain=user_meta.domain if user_meta.domain not in {"", "Tổng quát"} else auto_meta.domain,
        tone=user_meta.tone if user_meta.tone not in {"", "Học thuật / Chuyên môn sáng rõ, tự nhiên"} else auto_meta.tone,
        extra_rules=merged_rules,
        terms=merged_terms,
    )


def build_or_load_book_meta(
    pdf_path: Path,
    *,
    meta_cache_path: Path,
    remote_client: LicenseClient | None = None,
    license_key: str = "",
    provider_cfg: ProviderConfig | None = None,
    user_glossary_path: Path | None = None,
    auto_glossary: bool = True,
    force_refresh: bool = False,
    fallback_sample_text: str = "",
) -> BookMeta:
    """Load cached `book_meta.json` or generate via licensed server engine, then apply user overrides."""
    user_meta = load_glossary_file(user_glossary_path) if user_glossary_path else None
    if meta_cache_path.is_file() and not force_refresh:
        cached = BookMeta.from_dict(json.loads(meta_cache_path.read_text(encoding="utf-8")), fallback_title=pdf_path.stem)
        return merge_book_meta(cached, user_meta)

    preview = extract_pdf_preview(pdf_path)
    default_title = str((preview.get("metadata") or {}).get("title") or pdf_path.stem).strip()
    default_author = str((preview.get("metadata") or {}).get("author") or "Không rõ").strip()
    base = BookMeta(title=default_title, author=default_author)
    sample_text = (preview.get("sample_text") or fallback_sample_text or "").strip()

    if auto_glossary and remote_client is not None and provider_cfg is not None and license_key and sample_text:
        raw = remote_client.extract_glossary(
            license_key,
            provider_cfg,
            filename=pdf_path.name,
            pdf_meta=preview["metadata"],
            toc_lines=preview["toc"],
            sample_text=sample_text[:5500],
            existing_terms=user_meta.terms if user_meta else None,
        )
        base = BookMeta.from_dict(raw, fallback_title=default_title)

    merged = merge_book_meta(base, user_meta)
    if not merged.title:
        merged.title = default_title
    if not merged.author:
        merged.author = default_author
    if not merged.domain:
        merged.domain = "Tổng quát"
    if not merged.tone:
        merged.tone = "Học thuật / Chuyên môn sáng rõ, tự nhiên"
    meta_cache_path.parent.mkdir(parents=True, exist_ok=True)
    meta_cache_path.write_text(json.dumps(merged.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return merged
