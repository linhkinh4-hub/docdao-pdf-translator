"""Post-build PyMuPDF structural, mojibake, overlap, and Vietnamese coverage audit."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pymupdf

VI_EXCLUSIVE_CHARS = frozenset(
    "ăđơưắằẳẵặấầẩẫậếềểễệốồổỗộớờởỡợứừửữựảẻỉỏủỷãẽĩõũỹạẹịọụỵ"
    "ĂĐƠƯẮẰẲẴẶẤẦẨẪẬẾỀỂỄỆỐỒỔỖỘỚỜỞỠỢỨỪỬỮỰẢẺỈỎỦỶÃẼĨÕŨỸẠẸỊỌỤỴ"
)
_UNDEFINED_CP1252 = (0x81, 0x8D, 0x8F, 0x90, 0x9D)


def has_mojibake(value: str) -> bool:
    """Detect UTF-8 bytes erroneously decoded as Windows-1252."""
    raw = bytearray()
    for ch in value:
        code = ord(ch)
        if code in _UNDEFINED_CP1252:
            raw.append(code)
            continue
        try:
            raw.extend(ch.encode("cp1252"))
        except UnicodeEncodeError:
            return False
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return decoded != value


MOJIBAKE_SEQUENCES = (
    "\u00e2\u20ac\u201c", "\u00e2\u20ac\u201d", "\u00c2\u00a9",
    "\u00c2\u00ae", "\u00c2\u00b0", "\u00c2\u00b1", "\u00c2\u00b5",
)
FORBIDDEN_PDF_MARKERS_RE = re.compile(
    r"\{v\d+\}|</?[bs]\d+>|[\x00\ufffd]|" + "|".join(re.escape(v) for v in MOJIBAKE_SEQUENCES)
)


def file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a binary file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def mojibake_lines(text: str) -> list[str]:
    """Return any non-empty lines displaying UTF-8 bytes decoded as Windows-1252."""
    return [ln for ln in text.splitlines() if ln.strip() and has_mojibake(ln)]


def overlap_candidates(spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect text spans with substantial bounding-box overlap for layout review."""
    candidates: list[dict[str, Any]] = []
    for idx, first in enumerate(spans):
        a = pymupdf.Rect(first["bbox"])
        for second in spans[idx + 1 :]:
            b = pymupdf.Rect(second["bbox"])
            overlap = a & b
            if (
                not overlap.is_empty
                and overlap.width > max(1.0, min(a.width, b.width) * 0.25)
                and overlap.height > min(a.height, b.height) * 0.35
            ):
                candidates.append({"first": first["text"], "second": second["text"], "intersection": [round(x, 1) for x in overlap]})
    return candidates


def audit_pdf(
    source_pdf: Path,
    output_pdf: Path,
    *,
    selected_pages: set[int] | None = None,
    render_dir: Path | None = None,
    untranslated_count: int = 0,
    untranslated_reasons: dict[str, int] | None = None,
    run_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run structural, marker, bounds, overlap, and Vietnamese coverage audit on built PDF."""
    report: dict[str, Any] = {
        "source": str(source_pdf.resolve()),
        "source_sha256": file_sha256(source_pdf),
        "output": str(output_pdf.resolve()),
        "output_sha256": file_sha256(output_pdf),
        "untranslated_segments": untranslated_count,
        "untranslated_reasons": dict(untranslated_reasons or {}),
        "run_stats": dict(run_stats or {}),
        "pages": [],
    }
    with pymupdf.open(str(source_pdf)) as src_doc, pymupdf.open(str(output_pdf)) as dst_doc:
        total_src = len(src_doc)
        pages_set = selected_pages or set(range(1, total_src + 1))
        report["selected_pages"] = sorted(pages_set)
        report["source_page_count"] = total_src
        report["output_page_count"] = len(dst_doc)
        report["page_count_match"] = total_src == len(dst_doc)

        vi_pages = 0
        src_text_pages = 0
        for idx in range(min(total_src, len(dst_doc))):
            src_p, dst_p = src_doc[idx], dst_doc[idx]
            before, after = src_p.get_pixmap(alpha=False), dst_p.get_pixmap(alpha=False)
            src_text = re.sub(r"\s+", "", src_p.get_text() or "")
            dst_text = dst_p.get_text() or ""
            spans = [
                span
                for blk in dst_p.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]
                for line in blk.get("lines", [])
                for span in line["spans"]
                if span["text"].strip()
            ]
            crop = dst_p.cropbox
            bounds = pymupdf.Rect(0, 0, crop.width, crop.height) + (-0.5, -0.5, 0.5, 0.5)
            is_sel = (idx + 1) in pages_set
            has_vi = not VI_EXCLUSIVE_CHARS.isdisjoint(dst_text)
            if is_sel and len(src_text) >= 20:
                src_text_pages += 1
            if is_sel and has_vi:
                vi_pages += 1

            overlaps = overlap_candidates(spans) if is_sel else []
            row = {
                "page": idx + 1,
                "selected": is_sel,
                "canvas_match": tuple(src_p.rect) == tuple(dst_p.rect),
                "raster_identical": (before.width, before.height, before.samples) == (after.width, after.height, after.samples),
                "has_vietnamese": has_vi,
                "forbidden_markers": sorted(set(FORBIDDEN_PDF_MARKERS_RE.findall(dst_text))),
                "mojibake_lines": mojibake_lines(dst_text),
                "out_of_canvas": [s["text"] for s in spans if not bounds.contains(pymupdf.Rect(s["bbox"]))],
                "overlap_count": len(overlaps),
                "overlap_sample": overlaps[:5],
            }
            report["pages"].append(row)

        if render_dir is not None:
            render_dir.mkdir(parents=True, exist_ok=True)
            for idx in sorted(pages_set)[:20]:
                if 1 <= idx <= len(dst_doc):
                    dst_doc[idx - 1].get_pixmap(dpi=150).save(str(render_dir / f"page_{idx:04d}_vi.png"))
            report["render_directory"] = str(render_dir.resolve())

    report["source_text_pages"] = src_text_pages
    report["selected_pages_with_vi"] = vi_pages
    report["no_vietnamese_output"] = bool(src_text_pages > 0 and vi_pages == 0)
    report["structural_gate"] = bool(
        report["page_count_match"]
        and not report["no_vietnamese_output"]
        and all(
            row["canvas_match"]
            and (
                not row["forbidden_markers"] and not row["mojibake_lines"] and not row["out_of_canvas"]
                if row["selected"]
                else row["raster_identical"]
            )
            for row in report["pages"]
        )
    )
    return report


def write_audit_reports(report: dict[str, Any], *, json_path: Path, md_path: Path) -> None:
    """Persist machine-readable JSON and client-friendly Markdown audit reports."""
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    bad_pages = [
        p for p in report["pages"]
        if p["forbidden_markers"] or p["mojibake_lines"] or p["out_of_canvas"] or not p["canvas_match"]
    ]
    overlap_pages = [p for p in report["pages"] if p["overlap_count"] > 0]
    lines = [
        "# Báo Cáo Kiểm Định Bản Dịch PDF",
        "",
        f"- **File gốc:** `{report['source']}` (`{report['source_page_count']}` trang)",
        f"- **File tiếng Việt:** `{report['output']}` (`{report['output_page_count']}` trang)",
        f"- **Cổng cấu trúc (`structural_gate`):** `{'PASS' if report['structural_gate'] else 'FAIL'}`",
        f"- **Số trang đã chọn có tiếng Việt:** `{report['selected_pages_with_vi']}` / `{len(report['selected_pages'])}`",
        f"- **Đoạn chưa dịch / giữ nguyên gốc:** `{report['untranslated_segments']}`",
        f"- **Trang có lỗi kỹ thuật (`{len(bad_pages)}`):** {[p['page'] for p in bad_pages]}",
        f"- **Trang có cảnh báo chữ chồng khung (`{len(overlap_pages)}`):** {[p['page'] for p in overlap_pages]}",
    ]
    if report.get("no_vietnamese_output"):
        lines.append("- **Cảnh báo nghiêm trọng:** Trang gốc có chữ nhưng file xuất ra chưa có chữ tiếng Việt.")
    stats = report.get("run_stats") or {}
    if stats.get("elapsed_sec") is not None:
        lines.append(f"- **Thời gian xử lý:** `{stats['elapsed_sec']}s`")
    usage = stats.get("llm_usage") or {}
    if usage.get("api_calls"):
        lines.append(
            f"- **API & Token:** `{usage['api_calls']}` lượt gọi | "
            f"`{usage.get('prompt_tokens', 0):,}` prompt + `{usage.get('output_tokens', 0):,}` output = "
            f"`{usage.get('total_tokens', 0):,}` tổng token"
        )
    if report.get("untranslated_reasons"):
        lines.append(f"- **Lý do giữ nguyên một số đoạn:** `{json.dumps(report['untranslated_reasons'], ensure_ascii=False)}`")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
