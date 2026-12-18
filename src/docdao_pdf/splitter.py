"""100%-page-conserving PDF book splitter using bookmarks, printed TOC, or heading sizes."""

from __future__ import annotations

import itertools
import json
import re
import statistics
import unicodedata
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pymupdf

MAX_SPLIT_PAGES = 1500
DEFAULT_MAX_CHAPTER_PAGES = 80

_TOC_HEAD_RE = re.compile(r"^(?:table\s+of\s+contents|contents|mục\s+lục|inhalt(?:sverzeichnis)?)\b", re.IGNORECASE)
_TRAIL_PAGE_RE = re.compile(r"^(?P<title>.+?)(?:\s*\.{2,}\s*|\s{2,}|\s+)(?P<page>\d{1,4}|[ivxlcdm]{1,7})\s*$", re.IGNORECASE)
_LEAD_PAGE_RE = re.compile(r"^(?P<page>\d{1,4})\s{1,}(?P<title>[A-Za-zÀ-ỹ“\"‘].{2,140})$")
_HEAD_WORD_RE = re.compile(r"[a-z0-9à-ỹ]{3,}", re.IGNORECASE)


def _slugify(text: str, max_len: int = 48) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return (re.sub(r"[^a-z0-9]+", "-", norm).strip("-")[:max_len].strip("-")) or "section"


def _extract_page_features(doc: pymupdf.Document) -> tuple[list[dict[str, Any]], float]:
    features: list[dict[str, Any]] = []
    font_samples: list[float] = []
    step = max(1, len(doc) // 40)
    for p_idx, page in enumerate(doc, 1):
        ph = max(1.0, float(page.rect.height))
        top_lines: list[tuple[str, float]] = []
        for blk in page.get_text("dict").get("blocks", []):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", []):
                spans = ln.get("spans", [])
                txt = "".join(str(s.get("text") or "") for s in spans).strip()
                sz = max((float(s.get("size") or 0.0) for s in spans), default=0.0)
                if txt and len(txt) >= 20 and p_idx % step == 1 and sz > 0:
                    font_samples.append(sz)
                if txt and (float(ln.get("bbox", (0, 0, 0, 0))[1]) / ph) <= 0.48 and len(top_lines) < 25:
                    top_lines.append((txt, sz))
        features.append({"pdf_page": p_idx, "top_lines": top_lines})
    return features, float(statistics.median(font_samples) if font_samples else 10.5)


def _tier0_bookmarks(doc: pymupdf.Document, total_pages: int) -> tuple[bool, list[dict[str, Any]], int]:
    cleaned = [
        {"level": int(lvl), "title": str(t).strip(), "pdf_page": int(pg)}
        for lvl, t, pg in (doc.get_toc(simple=True) or [])
        if str(t).strip() and 1 <= int(pg) <= total_pages
    ]
    if len(cleaned) < 2:
        return False, [], 1
    levels = sorted({e["level"] for e in cleaned})
    primary_lvl = (
        levels[1]
        if len(levels) > 1 and sum(1 for e in cleaned if e["level"] == levels[1]) >= max(3, sum(1 for e in cleaned if e["level"] == levels[0]))
        else levels[0]
    )
    primaries = [e for e in cleaned if e["level"] == primary_lvl]
    monotonic = sum(1 for a, b in itertools.pairwise(primaries) if b["pdf_page"] >= a["pdf_page"])
    if len(primaries) < 2 or (monotonic / max(1, len(primaries) - 1)) < 0.85:
        return False, [], primary_lvl
    return True, primaries, primary_lvl


def _detect_printed_toc_pages(doc: pymupdf.Document, max_scan: int = 40) -> list[int]:
    toc_pages: list[int] = []
    for i in range(min(max_scan, len(doc))):
        page = doc[i]
        lines = [ln.strip() for ln in (page.get_text("text") or "").splitlines() if ln.strip()]
        has_head = any(_TOC_HEAD_RE.match(ln) for ln in lines[:6])
        toc_hits = sum(1 for ln in lines if _TRAIL_PAGE_RE.match(ln) or _LEAD_PAGE_RE.match(ln))
        fwd_links = sum(1 for lk in (page.get_links() or []) if lk.get("kind") == 1 and int(lk.get("page", -1)) + 1 > i + 2)
        if (has_head and (toc_hits >= 2 or fwd_links >= 4)) or toc_hits >= 5 or fwd_links >= 8:
            toc_pages.append(i + 1)
    return toc_pages


def _parse_toc_entries(doc: pymupdf.Document, toc_pages: list[int]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for pno in toc_pages:
        page = doc[pno - 1]
        fwd = [lk for lk in (page.get_links() or []) if lk.get("kind") == 1 and int(lk.get("page", -1)) + 1 > pno + 1]
        for ln in (page.get_text("text") or "").splitlines():
            s = re.sub(r"\s+", " ", ln).strip()
            if len(s) < 3 or _TOC_HEAD_RE.match(s):
                continue
            m = _TRAIL_PAGE_RE.match(s) or _LEAD_PAGE_RE.match(s)
            if not m:
                continue
            title, pg_tok = re.sub(r"[\s.·•]+$", "", m.group("title")).strip(), m.group("page").strip()
            if len(title) >= 2 and not (pg_tok.isdigit() and 1800 <= int(pg_tok) <= 2099):
                entries.append({"title": title, "printed_page": pg_tok, "level": 1, "goto_page": 0})
        if not entries and fwd:
            entries.extend({"title": f"Section {idx}", "printed_page": "", "level": 1, "goto_page": int(lk["page"]) + 1} for idx, lk in enumerate(fwd, 1))
    return entries


def _heading_matches_page(title: str, top_lines: list[tuple[str, float]]) -> bool:
    words = {w.lower() for w in _HEAD_WORD_RE.findall(title)}
    if not words:
        return False
    page_words = set(_HEAD_WORD_RE.findall(" ".join(t for t, _ in top_lines).lower()))
    return (len(words & page_words) / len(words)) >= 0.50


def _resolve_offsets(
    entries: list[dict[str, Any]], labels: dict[str, int], features: list[dict[str, Any]], min_body: int, total_pages: int
) -> list[dict[str, Any]]:
    offsets: Counter[int] = Counter()
    for e in entries:
        tok = str(e.get("printed_page") or "").strip()
        if tok.isdigit():
            pnum = int(tok)
            for off in range(-5, min(60, total_pages)):
                pdf_p = pnum + off
                if min_body <= pdf_p <= total_pages and _heading_matches_page(str(e["title"]), features[pdf_p - 1]["top_lines"]):
                    offsets[off] += 1
    modal_off = offsets.most_common(1)[0][0] if offsets else 0
    resolved: list[dict[str, Any]] = []
    last_p = 0
    for e in entries:
        goto_p, tok = int(e.get("goto_page") or 0), str(e.get("printed_page") or "").strip().lower()
        cand = goto_p if min_body <= goto_p <= total_pages else labels.get(tok, 0)
        if not cand and tok.isdigit():
            cand = int(tok) + modal_off
        if max(1, last_p) <= cand <= total_pages:
            last_p = cand
            resolved.append({"title": str(e["title"]), "start_page": cand, "level": int(e.get("level") or 1)})
    return resolved


def _build_split_plan(
    total_pages: int, items: list[dict[str, Any]], max_chapter_pages: int, features: list[dict[str, Any]] | None = None, body_size: float = 10.5
) -> list[dict[str, Any]]:
    dedup: list[dict[str, Any]] = []
    for it in sorted(items, key=lambda x: int(x["start_page"])):
        sp = max(1, min(total_pages, int(it["start_page"])))
        if not dedup or dedup[-1]["start_page"] != sp:
            dedup.append({"title": str(it["title"]), "start_page": sp})
    if not dedup:
        return [{"part_index": 1, "title": "Full Book", "slug": "full-book", "start_page": 1, "end_page": total_pages}]
    if dedup[0]["start_page"] > 1:
        dedup.insert(0, {"title": "Front Matter", "start_page": 1})
    raw: list[dict[str, Any]] = []
    for idx, cur in enumerate(dedup):
        sp = cur["start_page"]
        ep = (dedup[idx + 1]["start_page"] - 1) if idx + 1 < len(dedup) else total_pages
        if ep < sp:
            continue
        mid_cuts = [
            c
            for c in ([pf["pdf_page"] for pf in features[sp:ep] if any(sz >= body_size * 1.25 for _, sz in pf["top_lines"])] if features and (ep - sp + 1) > max_chapter_pages else [])
            if c - sp >= 10 and ep - c >= 10
        ]
        if mid_cuts:
            pts = [sp, *mid_cuts[:3], ep + 1]
            raw.extend({"title": f"{cur['title']} (Part {si})", "start_page": a, "end_page": b - 1} for si, (a, b) in enumerate(itertools.pairwise(pts), 1))
        else:
            raw.append({"title": cur["title"], "start_page": sp, "end_page": ep})
    return [{"part_index": i, "title": p["title"], "slug": _slugify(p["title"]), "start_page": p["start_page"], "end_page": p["end_page"]} for i, p in enumerate(raw, 1)]


def assert_page_conservation(plan: list[dict[str, Any]], total_pages: int) -> None:
    """Verify split plan spans 1..total_pages contiguously with zero gaps or overlaps."""
    expected = 1
    for part in plan:
        s, e = int(part["start_page"]), int(part["end_page"])
        if s != expected or e < s:
            raise ValueError(f"Vi phạm bảo toàn trang tại {part}: cần start={expected}")
        expected = e + 1
    if expected - 1 != total_pages:
        raise ValueError(f"Bảo toàn trang không đủ: phủ {expected - 1}/{total_pages}")


def inspect_pdf_book(
    pdf_path: Path, *, max_chapter_pages: int = DEFAULT_MAX_CHAPTER_PAGES, max_pages: int = MAX_SPLIT_PAGES
) -> dict[str, Any]:
    """Inspect PDF structure across bookmarks, printed TOC, or heading sizes."""
    with pymupdf.open(str(pdf_path)) as doc:
        if doc.needs_pass or len(doc) == 0 or (max_pages > 0 and len(doc) > max_pages):
            raise ValueError(f"PDF bị khóa hoặc vượt giới hạn trang ({len(doc)}): {pdf_path}")
        total = len(doc)
        ok0, primaries0, lvl0 = _tier0_bookmarks(doc, total)
        if ok0:
            plan = _build_split_plan(total, [{"title": e["title"], "start_page": e["pdf_page"]} for e in primaries0], max_chapter_pages)
            assert_page_conservation(plan, total)
            return {"pdf": str(pdf_path), "total_pages": total, "tier": "tier0_bookmarks", "primary_level": lvl0, "toc_pages": [], "entries": primaries0, "plan": plan}
        toc_pages = _detect_printed_toc_pages(doc)
        if toc_pages:
            entries = _parse_toc_entries(doc, toc_pages)
            feats, body_sz = _extract_page_features(doc)
            labels = {str(doc[i].get_label() or "").strip().lower(): i + 1 for i in range(total) if str(doc[i].get_label() or "").strip()}
            min_body = (max(toc_pages) + 1) if max(toc_pages) < total else 1
            resolved = _resolve_offsets(entries, labels, feats, min_body, total)
            plan = _build_split_plan(total, resolved, max_chapter_pages, feats, body_sz)
            assert_page_conservation(plan, total)
            return {"pdf": str(pdf_path), "total_pages": total, "tier": "tier1_printed_toc", "toc_pages": toc_pages, "entries": entries, "plan": plan}
        feats, body_sz = _extract_page_features(doc)
        heads = [{"title": txt, "pdf_page": pf["pdf_page"]} for pf in feats for txt, sz in pf["top_lines"][:1] if 4 <= len(txt) <= 120 and sz >= body_sz * 1.25]
        plan = _build_split_plan(total, [{"title": h["title"], "start_page": h["pdf_page"]} for h in heads], max_chapter_pages, feats, body_sz)
        assert_page_conservation(plan, total)
        return {"pdf": str(pdf_path), "total_pages": total, "tier": "tier2_headings_fallback", "toc_pages": [], "entries": heads, "plan": plan}


def split_pdf_book(
    pdf_path: Path, out_dir: Path, *, max_chapter_pages: int = DEFAULT_MAX_CHAPTER_PAGES
) -> dict[str, Any]:
    """Split a large PDF into contiguous chapter PDFs with 100% page conservation."""
    info = inspect_pdf_book(pdf_path, max_chapter_pages=max_chapter_pages)
    plan = info["plan"]
    out_dir.mkdir(parents=True, exist_ok=True)
    parts_meta: list[dict[str, Any]] = []
    with pymupdf.open(str(pdf_path)) as doc:
        assert_page_conservation(plan, len(doc))
        for part in plan:
            idx, s, e = int(part["part_index"]), int(part["start_page"]), int(part["end_page"])
            fname = f"{idx:02d}_{_slugify(str(part.get('slug') or part['title']))}.pdf"
            out_doc = pymupdf.open()
            try:
                out_doc.insert_pdf(doc, from_page=s - 1, to_page=e - 1)
                out_doc.save(str(out_dir / fname), garbage=3, deflate=True)
            finally:
                out_doc.close()
            parts_meta.append({**part, "file": fname, "pages": e - s + 1})
    manifest = {"source_pdf": pdf_path.name, "tier": info["tier"], "total_pages": info["total_pages"], "total_parts": len(parts_meta), "parts": parts_meta}
    (out_dir / "split_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def resolve_manifest_parts(
    manifest_path: Path, translated_dir: Path | None = None
) -> tuple[list[Path], list[str], int]:
    """Resolve ordered chapter PDF paths and titles from `split_manifest.json`."""
    m_path = manifest_path.expanduser().resolve()
    if not m_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy split_manifest.json: {m_path}")
    data = json.loads(m_path.read_text(encoding="utf-8"))
    parts = data.get("parts") or []
    if not parts:
        raise ValueError(f"split_manifest.json không có danh sách parts hợp lệ: {m_path}")

    resolved_paths: list[Path] = []
    titles: list[str] = []
    search_dir = (translated_dir or m_path.parent).expanduser().resolve()
    for part in parts:
        raw_name = str(part["file"])
        stem = Path(raw_name).stem
        candidates = (
            [search_dir / f"{stem}-vi.pdf", search_dir / raw_name]
            if translated_dir is not None
            else [search_dir / f"{stem}-vi.pdf", search_dir / raw_name, m_path.parent / raw_name]
        )
        chosen = next((c for c in candidates if c.is_file()), None)
        if chosen is None:
            raise FileNotFoundError(
                f"Thiếu file chương '{stem}-vi.pdf' (hoặc '{raw_name}') trong {search_dir}."
            )
        resolved_paths.append(chosen)
        titles.append(str(part.get("title") or stem))
    return resolved_paths, titles, int(data.get("total_pages") or 0)


def merge_pdf_chapters(
    part_pdfs: Sequence[Path],
    out_pdf: Path,
    *,
    titles: Sequence[str] | None = None,
    expected_total_pages: int | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Merge ordered chapter PDFs into a single book PDF with 100% page conservation."""
    if not part_pdfs:
        raise ValueError("Cần ít nhất 1 file PDF chương để ghép.")
    dest = out_pdf.expanduser().resolve()
    if dest.exists() and not overwrite:
        raise FileExistsError(f"File ghép đã tồn tại: {dest}. Truyền `--overwrite` nếu muốn ghi đè.")
    dest.parent.mkdir(parents=True, exist_ok=True)

    merged = pymupdf.open()
    toc_entries: list[list[Any]] = []
    sum_pages = 0
    part_rows: list[dict[str, Any]] = []
    try:
        for idx, raw_p in enumerate(part_pdfs):
            p = raw_p.expanduser().resolve()
            if not p.is_file():
                raise FileNotFoundError(f"Không tìm thấy file chương PDF: {p}")
            with pymupdf.open(str(p)) as sub:
                cnt = len(sub)
                if cnt == 0:
                    raise ValueError(f"File chương rỗng (0 trang): {p}")
                start_page = sum_pages + 1
                merged.insert_pdf(sub)
                sum_pages += cnt
                ch_title = str(titles[idx]) if titles and idx < len(titles) else p.stem
                toc_entries.append([1, ch_title, start_page])
                part_rows.append({"file": p.name, "title": ch_title, "start_page": start_page, "pages": cnt})

        if expected_total_pages and sum_pages != expected_total_pages:
            raise ValueError(
                f"Tổng trang sau ghép ({sum_pages}) không khớp sách gốc ({expected_total_pages})."
            )
        if toc_entries:
            merged.set_toc(toc_entries)
        tmp = dest.with_name(f".{dest.name}.tmp")
        merged.save(str(tmp), garbage=3, deflate=True)
        tmp.replace(dest)
    finally:
        merged.close()

    return {
        "output_pdf": str(dest),
        "total_parts": len(part_rows),
        "total_pages": sum_pages,
        "page_conserved": True,
        "parts": part_rows,
    }
