"""End-to-end layout-preserving Vietnamese PDF translation orchestrator."""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pymupdf

from docdao_pdf.batch_translator import (
    load_translations_jsonl,
    read_segments_jsonl,
    translate_segments_file,
)
from docdao_pdf.config import ProviderConfig, TranslationConfig
from docdao_pdf.glossary import build_or_load_book_meta
from docdao_pdf.license_client import LicenseClient, resolve_license_config
from docdao_pdf.preclean import parse_page_selection, resolve_ocr_mode
from docdao_pdf.qa.pdf_audit import audit_pdf, write_audit_reports
from docdao_pdf.splitter import merge_pdf_chapters, resolve_manifest_parts, split_pdf_book

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class PipelineResult:
    """Summary of an end-to-end PDF translation run."""

    output_pdf: Path
    audit_json: Path
    audit_md: Path
    work_dir: Path
    total_segments: int
    translated_segments: int
    failed_segments: int
    structural_gate: bool
    untranslated_in_pdf: int
    elapsed_sec: float = 0.0
    llm_usage: dict[str, int] = field(default_factory=dict)


def ensure_local_model_env() -> Path | None:
    """Point `PDF_TRANSLATE_MODEL` to bundled `app/assets/doclayout.onnx` when present offline."""
    local_model = REPO_ROOT / "app" / "assets" / "doclayout.onnx"
    if "PDF_TRANSLATE_MODEL" not in os.environ and local_model.is_file():
        os.environ["PDF_TRANSLATE_MODEL"] = str(local_model)
    return local_model if local_model.is_file() else None


def load_core_translate_pdf() -> Callable[..., Any]:
    """Import and return bundled `scripts.translate_pdf.translate_pdf`."""
    ensure_local_model_env()
    root_str = str(REPO_ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    from scripts.translate_pdf import translate_pdf

    return translate_pdf


def _read_failed_sources(failed_path: Path) -> set[str]:
    if not failed_path.is_file():
        return set()
    srcs: set[str] = set()
    for line in failed_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            src = str(json.loads(line).get("src") or "")
        except ValueError:
            continue
        if src:
            srcs.add(src)
    return srcs


def translate_pdf_end_to_end(
    input_pdf: Path,
    output_dir: Path,
    *,
    provider_cfg: ProviderConfig,
    cfg: TranslationConfig,
    license_key: str | None = None,
    license_api_url: str | None = None,
    remote_client: LicenseClient | None = None,
    pages: str | None = None,
    user_glossary_path: Path | None = None,
    work_dir: Path | None = None,
    overwrite: bool = False,
    render_qa_pages: bool = False,
    extract_fn: Callable[..., Any] | None = None,
    rebuild_fn: Callable[..., Any] | None = None,
    log_fn: Callable[[str], None] | None = None,
) -> PipelineResult:
    """Run full PDF-to-Vietnamese-PDF pipeline via Doc Dao Server Engine: License -> Extract -> Translate -> Rebuild -> Audit."""
    t0 = time.monotonic()
    log = log_fn or (lambda _msg: None)
    src_pdf = input_pdf.expanduser().resolve()
    out_dir = output_dir.expanduser().resolve()
    expected_pdf = out_dir / f"{src_pdf.stem}-vi.pdf"
    if expected_pdf.exists() and not overwrite:
        raise FileExistsError(
            f"File đích đã tồn tại: {expected_pdf}. Truyền `--overwrite` nếu muốn ghi đè (dừng sớm để không tốn token)."
        )

    l_key, l_url = resolve_license_config(license_key=license_key, api_url=license_api_url, require_key=True)
    client = remote_client or LicenseClient(l_url)
    log(f"[0/5] Xác thực bản quyền Đọc Dạo Server Engine ({client.api_url})...")
    client.open_session(l_key)

    out_dir.mkdir(parents=True, exist_ok=True)
    wdir = (work_dir or (out_dir / f".work_{src_pdf.stem}")).expanduser().resolve()
    wdir.mkdir(parents=True, exist_ok=True)

    segments_path = wdir / "segments.jsonl"
    translations_path = wdir / "translations.jsonl"
    remaining_path = wdir / "remaining.jsonl"
    failed_path = wdir / "failed_segments.jsonl"
    meta_path = wdir / "book_meta.json"

    with pymupdf.open(str(src_pdf)) as doc:
        total_pages = len(doc)
    selected_set = {p + 1 for p in parse_page_selection(pages, total_pages)}

    if cfg.auto_split_over > 0 and pages is None and total_pages > cfg.auto_split_over:
        return _translate_auto_split_book(
            src_pdf=src_pdf,
            out_dir=out_dir,
            expected_pdf=expected_pdf,
            wdir=wdir,
            total_pages=total_pages,
            selected_set=selected_set,
            remote_client=client,
            license_key=l_key,
            provider_cfg=provider_cfg,
            cfg=cfg,
            user_glossary_path=user_glossary_path,
            overwrite=overwrite,
            render_qa_pages=render_qa_pages,
            extract_fn=extract_fn,
            rebuild_fn=rebuild_fn,
            log=log,
            t0=t0,
        )

    log(f"[1/5] Khảo sát PDF ({len(selected_set)}/{total_pages} trang)...")
    ocr_mode = resolve_ocr_mode(src_pdf, cfg.ocr_mode, pages=pages)
    core_fn = load_core_translate_pdf() if (extract_fn is None or rebuild_fn is None) else None
    run_extract = extract_fn or core_fn
    run_rebuild = rebuild_fn or core_fn

    if not segments_path.is_file() or segments_path.stat().st_size == 0:
        log(f"[2/5] Tách đoạn văn bản giữ bố cục (OCR={ocr_mode})...")
        run_extract(
            src_pdf,
            None,
            target_language="vi",
            source_language=cfg.source_lang,
            pages=pages,
            threads=cfg.threads,
            engine="handoff",
            emit_segments=segments_path,
            ocr=ocr_mode,
            bilingual="off",
        )
    else:
        log("[2/5] Tái sử dụng segments.jsonl từ checkpoint...")

    fallback_sample = "\n".join(read_segments_jsonl(segments_path)[:40])
    log("[3/5] Đọc/sinh hồ sơ sách & bảng thuật ngữ (Server Engine)...")
    book_meta = build_or_load_book_meta(
        src_pdf,
        meta_cache_path=meta_path,
        remote_client=client,
        license_key=l_key,
        provider_cfg=provider_cfg,
        user_glossary_path=user_glossary_path,
        auto_glossary=cfg.auto_glossary,
        fallback_sample_text=fallback_sample,
    )

    log("[4/5] Dịch & kiểm định QA trên máy chủ Đọc Dạo...")
    stats = translate_segments_file(
        segments_path,
        translations_path,
        book_meta=book_meta,
        remote_client=client,
        license_key=l_key,
        provider_cfg=provider_cfg,
        cfg=cfg,
        failed_jsonl=failed_path,
        on_batch_done=lambda done, total: log(f"      Tiến độ dịch: {done}/{total} đoạn đạt QA"),
    )

    log("[5/5] Dựng lại PDF Tiếng Việt & kiểm định cấu trúc...")
    result = run_rebuild(
        src_pdf,
        out_dir,
        target_language="vi",
        source_language=cfg.source_lang,
        pages=pages,
        threads=cfg.threads,
        engine="handoff",
        segments=translations_path,
        emit_segments=remaining_path,
        ocr=ocr_mode,
        bilingual="off",
        overwrite=overwrite,
    )

    rem_segs = read_segments_jsonl(remaining_path)
    done_before = load_translations_jsonl(translations_path, cfg)
    known_failed = _read_failed_sources(failed_path)
    new_rem = [s for s in rem_segs if s not in done_before and s not in known_failed]
    if new_rem:
        log(f"      Dịch bổ sung {len(new_rem)} đoạn phát sinh khi dựng PDF...")
        catchup_failed = wdir / "catchup_failed.jsonl"
        catchup_stats = translate_segments_file(
            remaining_path,
            translations_path,
            book_meta=book_meta,
            remote_client=client,
            license_key=l_key,
            provider_cfg=provider_cfg,
            cfg=cfg,
            failed_jsonl=catchup_failed,
            exclude_sources=known_failed,
        )
        stats["translated"] = len(load_translations_jsonl(translations_path, cfg))
        stats["failed"] = len(known_failed | _read_failed_sources(catchup_failed))
        result = run_rebuild(
            src_pdf,
            out_dir,
            target_language="vi",
            source_language=cfg.source_lang,
            pages=pages,
            threads=cfg.threads,
            engine="handoff",
            segments=translations_path,
            emit_segments=remaining_path,
            ocr=ocr_mode,
            bilingual="off",
            overwrite=True,
        )
        catchup_failed.unlink(missing_ok=True)
        _ = catchup_stats

    output_pdf = Path(result.path) if getattr(result, "path", None) else expected_pdf
    elapsed = round(time.monotonic() - t0, 2)
    raw_usage = client.get_usage() if callable(getattr(client, "get_usage", None)) else {}
    usage = {str(k): int(v) for k, v in raw_usage.items()} if isinstance(raw_usage, dict) else {}
    render_dir = (wdir / "qa_renders") if render_qa_pages else None
    audit_rep = audit_pdf(
        src_pdf,
        output_pdf,
        selected_pages=selected_set,
        render_dir=render_dir,
        untranslated_count=int(getattr(result, "untranslated", 0) or 0),
        untranslated_reasons=dict(getattr(result, "reasons", {}) or {}),
        run_stats={"elapsed_sec": elapsed, "llm_usage": usage},
    )
    audit_json = out_dir / f"{src_pdf.stem}-vi.audit.json"
    audit_md = out_dir / f"{src_pdf.stem}-vi.audit.md"
    write_audit_reports(audit_rep, json_path=audit_json, md_path=audit_md)

    return PipelineResult(
        output_pdf=output_pdf,
        audit_json=audit_json,
        audit_md=audit_md,
        work_dir=wdir,
        total_segments=stats["total"],
        translated_segments=stats["translated"],
        failed_segments=stats["failed"],
        structural_gate=bool(audit_rep["structural_gate"]),
        untranslated_in_pdf=int(audit_rep["untranslated_segments"]),
        elapsed_sec=elapsed,
        llm_usage=usage,
    )


def _translate_auto_split_book(
    *,
    src_pdf: Path,
    out_dir: Path,
    expected_pdf: Path,
    wdir: Path,
    total_pages: int,
    selected_set: set[int],
    remote_client: LicenseClient,
    license_key: str,
    provider_cfg: ProviderConfig,
    cfg: TranslationConfig,
    user_glossary_path: Path | None,
    overwrite: bool,
    render_qa_pages: bool,
    extract_fn: Callable[..., Any] | None,
    rebuild_fn: Callable[..., Any] | None,
    log: Callable[[str], None],
    t0: float,
) -> PipelineResult:
    """Orchestrate split -> shared server glossary -> chapter translation -> merge -> audit."""
    chapters_src = wdir / "chapters_src"
    chapters_vi = wdir / "chapters_vi"
    manifest_path = chapters_src / "split_manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        log(f"[Auto-Split] Sách dày {total_pages} trang (> {cfg.auto_split_over}) -> tách chương...")
        manifest = split_pdf_book(src_pdf, chapters_src, max_chapter_pages=cfg.max_chapter_pages)

    parts = manifest.get("parts") or []
    if len(parts) <= 1:
        single_cfg = replace(cfg, auto_split_over=0)
        return translate_pdf_end_to_end(
            src_pdf,
            out_dir,
            provider_cfg=provider_cfg,
            cfg=single_cfg,
            license_key=license_key,
            license_api_url=remote_client.api_url,
            remote_client=remote_client,
            user_glossary_path=user_glossary_path,
            work_dir=wdir,
            overwrite=overwrite,
            render_qa_pages=render_qa_pages,
            extract_fn=extract_fn,
            rebuild_fn=rebuild_fn,
            log_fn=log,
        )

    meta_path = wdir / "book_meta.json"
    log(f"[Glossary] Lập bảng thuật ngữ chung cho {len(parts)} chương...")
    build_or_load_book_meta(
        src_pdf,
        meta_cache_path=meta_path,
        remote_client=remote_client,
        license_key=license_key,
        provider_cfg=provider_cfg,
        user_glossary_path=user_glossary_path,
        auto_glossary=cfg.auto_glossary,
    )

    chapter_cfg = replace(cfg, auto_split_over=0, auto_glossary=False)
    chapters_vi.mkdir(parents=True, exist_ok=True)
    tot_segs = trans_segs = fail_segs = untran_pdf = 0

    for idx, part in enumerate(parts, 1):
        part_file = chapters_src / str(part["file"])
        ch_out_pdf = chapters_vi / f"{part_file.stem}-vi.pdf"
        ch_audit_json = chapters_vi / f"{part_file.stem}-vi.audit.json"
        if ch_out_pdf.is_file() and ch_audit_json.is_file() and not overwrite:
            prev = json.loads(ch_audit_json.read_text(encoding="utf-8"))
            if prev.get("structural_gate"):
                log(f"[Chương {idx}/{len(parts)}] Tái sử dụng kết quả đạt QA: {ch_out_pdf.name}")
                untran_pdf += int(prev.get("untranslated_segments", 0))
                continue

        log(f"[Chương {idx}/{len(parts)}] Dịch '{part['title']}' ({part['pages']} trang)...")
        ch_res = translate_pdf_end_to_end(
            part_file,
            chapters_vi,
            provider_cfg=provider_cfg,
            cfg=chapter_cfg,
            license_key=license_key,
            license_api_url=remote_client.api_url,
            remote_client=remote_client,
            user_glossary_path=meta_path,
            work_dir=wdir / f".work_{part_file.stem}",
            overwrite=True,
            render_qa_pages=False,
            extract_fn=extract_fn,
            rebuild_fn=rebuild_fn,
            log_fn=log,
        )
        tot_segs += ch_res.total_segments
        trans_segs += ch_res.translated_segments
        fail_segs += ch_res.failed_segments
        untran_pdf += ch_res.untranslated_in_pdf

    log(f"[Merge] Ghép {len(parts)} chương thành {expected_pdf.name}...")
    vi_parts, titles, expected_total = resolve_manifest_parts(manifest_path, translated_dir=chapters_vi)
    merge_pdf_chapters(
        vi_parts,
        expected_pdf,
        titles=titles,
        expected_total_pages=expected_total or total_pages,
        overwrite=overwrite,
    )

    elapsed = round(time.monotonic() - t0, 2)
    raw_usage = remote_client.get_usage() if callable(getattr(remote_client, "get_usage", None)) else {}
    usage = {str(k): int(v) for k, v in raw_usage.items()} if isinstance(raw_usage, dict) else {}
    render_dir = (wdir / "qa_renders") if render_qa_pages else None
    audit_rep = audit_pdf(
        src_pdf,
        expected_pdf,
        selected_pages=selected_set,
        render_dir=render_dir,
        untranslated_count=untran_pdf,
        run_stats={"elapsed_sec": elapsed, "llm_usage": usage, "auto_split_parts": len(parts)},
    )
    audit_json = out_dir / f"{src_pdf.stem}-vi.audit.json"
    audit_md = out_dir / f"{src_pdf.stem}-vi.audit.md"
    write_audit_reports(audit_rep, json_path=audit_json, md_path=audit_md)
    return PipelineResult(
        output_pdf=expected_pdf,
        audit_json=audit_json,
        audit_md=audit_md,
        work_dir=wdir,
        total_segments=tot_segs,
        translated_segments=trans_segs,
        failed_segments=fail_segs,
        structural_gate=bool(audit_rep["structural_gate"]),
        untranslated_in_pdf=untran_pdf,
        elapsed_sec=elapsed,
        llm_usage=usage,
    )
