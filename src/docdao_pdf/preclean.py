"""Pre-translation PDF inspection (OCR auto-routing) and page-range parsing."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Any

import pymupdf

MIN_TEXT_CHARS_PER_PAGE = 120.0


def parse_page_selection(pages: str | None, total_pages: int) -> list[int]:
    """Convert one-based `1,3-5` selection string into zero-based page indices."""
    if not pages:
        return list(range(total_pages))
    if not re.fullmatch(r"\s*[1-9]\d*(?:\s*-\s*[1-9]\d*)?(?:\s*,\s*[1-9]\d*(?:\s*-\s*[1-9]\d*)?)*\s*", pages):
        raise ValueError(f"Định dạng `--pages` không hợp lệ: {pages!r} (ví dụ chuẩn: '1-5,8,10-12').")
    indices: list[int] = []
    seen: set[int] = set()
    for token in pages.split(","):
        token = token.strip()
        if "-" in token:
            s_raw, e_raw = (part.strip() for part in token.split("-", 1))
            start, end = int(s_raw), int(e_raw)
            if start > end:
                raise ValueError(f"Khoảng trang không hợp lệ '{token}': trang bắt đầu lớn hơn trang kết thúc.")
            for p in range(start - 1, end):
                if 0 <= p < total_pages and p not in seen:
                    seen.add(p)
                    indices.append(p)
        else:
            p = int(token) - 1
            if 0 <= p < total_pages and p not in seen:
                seen.add(p)
                indices.append(p)
    return indices


def inspect_pdf_scan_status(pdf_path: Path, pages: str | None = None) -> dict[str, Any]:
    """Measure extracted text density on selected pages to determine whether OCR is needed."""
    with pymupdf.open(str(pdf_path)) as doc:
        total = len(doc)
        selected = parse_page_selection(pages, total)
        if not selected:
            raise ValueError(f"Không có trang hợp lệ trong phạm vi '{pages}' (tổng {total} trang).")
        sample_step = max(1, len(selected) // 24)
        sampled = selected[::sample_step][:24]
        char_counts: list[int] = []
        image_only = 0
        for idx in sampled:
            page = doc[idx]
            chars = len(re.sub(r"\s+", "", page.get_text("text") or ""))
            char_counts.append(chars)
            if chars < 40 and page.get_images():
                image_only += 1
        avg_chars = sum(char_counts) / max(1, len(char_counts))
        scan_ratio = image_only / max(1, len(sampled))
        needs_ocr = avg_chars < MIN_TEXT_CHARS_PER_PAGE and (scan_ratio >= 0.50 or avg_chars < 30.0)
        return {
            "total_pages": total,
            "sampled_pages": len(sampled),
            "avg_non_ws_chars": round(avg_chars, 1),
            "image_only_ratio": round(scan_ratio, 3),
            "needs_ocr": needs_ocr,
        }


def resolve_ocr_mode(pdf_path: Path, requested_ocr: str, pages: str | None = None) -> str:
    """Resolve `--ocr auto|off|standard|enhanced` based on actual PDF text density."""
    if requested_ocr != "auto":
        return requested_ocr
    stats = inspect_pdf_scan_status(pdf_path, pages=pages)
    if not stats["needs_ocr"]:
        return "off"
    if importlib.util.find_spec("rapidocr") is None:
        raise RuntimeError(
            f"PDF '{pdf_path.name}' là bản scan/ít text ({stats['avg_non_ws_chars']} ký tự/trang) cần OCR, "
            "nhưng chưa cài `rapidocr`. Hãy chạy: `uv pip install -r requirements-ocr.txt` "
            "hoặc truyền `--ocr off` nếu muốn bỏ qua trang scan."
        )
    return "standard"
