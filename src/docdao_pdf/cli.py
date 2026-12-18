"""Command-line interface for Doc Dao PDF Translator (file-only Vietnamese output)."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from docdao_pdf.batch_translator import translate_segments_file
from docdao_pdf.config import ConfigError, ProviderConfig, resolve_provider_config, resolve_translation_config
from docdao_pdf.doctor import run_doctor
from docdao_pdf.glossary import BookMeta, build_or_load_book_meta, load_glossary_file
from docdao_pdf.license_client import LicenseClient, LicenseError, resolve_license_config
from docdao_pdf.pipeline import REPO_ROOT, load_core_translate_pdf, translate_pdf_end_to_end
from docdao_pdf.preclean import parse_page_selection, resolve_ocr_mode
from docdao_pdf.qa.pdf_audit import audit_pdf, write_audit_reports
from docdao_pdf.setup_cmd import run_setup, upsert_env_file
from docdao_pdf.splitter import merge_pdf_chapters, resolve_manifest_parts, split_pdf_book


def _add_llm_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--provider", choices=["gemini", "openai"], help="LLM provider (mac dinh doc tu .env)")
    parser.add_argument("--model", help="Ten model (vd: gemini-2.5-flash, gpt-4o-mini)")
    parser.add_argument("--api-key", help="API key (uu tien hon .env)")
    parser.add_argument("--base-url", help="Custom OpenAI/Gemini base URL")


def _add_license_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--license-key", help="Ma ban quyen DDPF-XXXX-XXXX-XXXX (uu tien hon .env)")
    parser.add_argument("--license-api-url", help="URL may chu ban quyen Doc Dao")


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="docdao-pdf",
        description="Dich sach & tai lieu PDF sang Tieng Viet giu nguyen 100%% bo cuc trang goc.",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_tr = sub.add_parser("translate", help="Chay tron quy trinh: Ban quyen -> Tach -> Glossary -> Dich+QA -> Xuat PDF -> Audit")
    p_tr.add_argument("input_pdf", type=Path)
    p_tr.add_argument("--out", "-o", type=Path, default=Path("output"), help="Thu muc xuat file PDF Tieng Viet")
    p_tr.add_argument("--work-dir", type=Path, help="Thu muc luu checkpoint & glossary trung gian")
    p_tr.add_argument("--glossary", type=Path, help="File glossary rieng (.yaml/.json/.txt/.csv)")
    p_tr.add_argument("--source-lang", help="Ngon ngu nguon (mac dinh: auto)")
    p_tr.add_argument("--pages", help="Chon trang 1-based, vd: 1-10,15")
    p_tr.add_argument("--ocr", choices=["auto", "off", "standard", "enhanced"], help="Che do OCR cho PDF scan")
    p_tr.add_argument("--batch-size", type=int, help="So doan toi da moi lan goi API (mac dinh: 12)")
    p_tr.add_argument("--concurrency", type=int, help="So luong song song goi API (mac dinh: 2)")
    p_tr.add_argument("--no-auto-glossary", action="store_true", help="Tat buoc tu sinh glossary bang LLM")
    p_tr.add_argument("--render-qa-pages", action="store_true", help="Xuat anh PNG toi da 20 trang de soat bang mat")
    p_tr.add_argument("--overwrite", action="store_true", help="Ghi de file PDF dich neu da ton tai")
    p_tr.add_argument("--auto-split-over", type=int, help="Tu tach & ghep chuong neu sach vuot N trang (mac dinh: 120, 0 de tat)")
    p_tr.add_argument("--max-chapter-pages", type=int, help="So trang toi da moi chuong khi auto-split (mac dinh: 60)")
    p_tr.add_argument("--single-pass", action="store_true", help="Tat auto-split, dich thang 1 lan toan bo PDF")
    p_tr.add_argument("--quiet", "-q", action="store_true", help="Tat log tien do tren stderr (chi in JSON ket qua)")
    _add_llm_flags(p_tr)
    _add_license_flags(p_tr)

    p_ext = sub.add_parser("extract", help="Buoc 1: Tach cac doan van can dich ra segments.jsonl")
    p_ext.add_argument("input_pdf", type=Path)
    p_ext.add_argument("--out", "-o", type=Path, required=True, help="Duong dan file segments.jsonl")
    p_ext.add_argument("--source-lang", default="auto")
    p_ext.add_argument("--pages")
    p_ext.add_argument("--ocr", default="auto", choices=["auto", "off", "standard", "enhanced"])

    p_gl = sub.add_parser("glossary", help="Sinh va luu file book_meta.json + thuat ngu cho sach")
    p_gl.add_argument("input_pdf", type=Path)
    p_gl.add_argument("--out", "-o", type=Path, required=True, help="Duong dan luu book_meta.json")
    p_gl.add_argument("--glossary", type=Path, help="File glossary nguoi dung de gop them")
    p_gl.add_argument("--force", action="store_true", help="Tao lai ke ca khi file da ton tai")
    _add_llm_flags(p_gl)
    _add_license_flags(p_gl)

    p_ts = sub.add_parser("translate-segments", help="Dich file segments.jsonl sang translations.jsonl kem QA")
    p_ts.add_argument("segments_jsonl", type=Path)
    p_ts.add_argument("--out", "-o", type=Path, required=True, help="File translations.jsonl")
    p_ts.add_argument("--meta", type=Path, required=True, help="File book_meta.json (hoac glossary)")
    p_ts.add_argument("--batch-size", type=int)
    p_ts.add_argument("--concurrency", type=int)
    _add_llm_flags(p_ts)
    _add_license_flags(p_ts)

    p_rb = sub.add_parser("rebuild", help="Dung lai PDF Tieng Viet tu file translations.jsonl")
    p_rb.add_argument("input_pdf", type=Path)
    p_rb.add_argument("--segments", type=Path, required=True, help="File translations.jsonl")
    p_rb.add_argument("--out", "-o", type=Path, default=Path("output"))
    p_rb.add_argument("--source-lang", default="auto")
    p_rb.add_argument("--pages")
    p_rb.add_argument("--ocr", default="auto", choices=["auto", "off", "standard", "enhanced"])
    p_rb.add_argument("--overwrite", action="store_true")

    p_sp = sub.add_parser("split", help="Tach PDF day (nhieu tram trang) theo bookmark/muc luc bao toan 100%% trang")
    p_sp.add_argument("input_pdf", type=Path)
    p_sp.add_argument("--out", "-o", type=Path, required=True, help="Thu muc luu cac file PDF chuong")
    p_sp.add_argument("--max-chapter-pages", type=int, default=80)

    p_mg = sub.add_parser("merge", help="Ghep cac file PDF chuong da dich thanh 1 cuon hoan chinh + bookmark")
    p_mg.add_argument("part_pdfs", nargs="*", type=Path, help="Danh sach file PDF theo thu tu (hoac dung --manifest)")
    p_mg.add_argument("--manifest", type=Path, help="File split_manifest.json tu lenh split")
    p_mg.add_argument("--translated-dir", type=Path, help="Thu muc chua cac file chuong *-vi.pdf")
    p_mg.add_argument("--out", "-o", type=Path, required=True, help="Duong dan file PDF sau khi ghep")
    p_mg.add_argument("--overwrite", action="store_true", help="Ghi de file dich neu da ton tai")

    p_au = sub.add_parser("audit", help="Kiem dinh cau truc, loi font/mojibake va tran khung PDF sau dich")
    p_au.add_argument("source_pdf", type=Path)
    p_au.add_argument("output_pdf", type=Path)
    p_au.add_argument("--pages")
    p_au.add_argument("--render-dir", type=Path)
    p_au.add_argument("--out", "-o", type=Path, help="Tien to duong dan xuat bao cao (.audit.json/.audit.md)")

    p_dr = sub.add_parser("doctor", help="Kiem tra moi truong, font, model offline, OCR, ban quyen va API")
    p_dr.add_argument("--live", action="store_true", help="Gui ping thu toi may chu ban quyen & LLM API")
    _add_llm_flags(p_dr)
    _add_license_flags(p_dr)

    p_st = sub.add_parser("setup", help="Cau hinh `.env` (API key + ma ban quyen), tai asset offline va kiem tra")
    p_st.add_argument("--fetch-assets", action="store_true", help="Tai san doclayout.onnx vao app/assets de chay offline")
    p_st.add_argument("--live", action="store_true", help="Kiem tra ket noi ngay sau khi luu .env")
    _add_llm_flags(p_st)
    _add_license_flags(p_st)

    p_by = sub.add_parser("buy", help="Tao ma don MoMo 500k (0358495217) va tu dong nhan License Key khi duoc duyet")
    p_by.add_argument("--contact", default="", help="Ten, Email hoac Zalo cua ban de doi soat don")
    p_by.add_argument("--confirm", action="store_true", help="Bao admin Telegram la ban da chuyen khoan")
    p_by.add_argument("--wait", action="store_true", help="Cho duyet tu dong va tu luu Key vao .env")
    p_by.add_argument("--timeout", type=int, default=600, help="Thoi gian cho toi da (giay)")
    p_by.add_argument("--license-api-url", help="URL may chu ban quyen Doc Dao")

    p_ac = sub.add_parser("activate", help="Kich hoat va luu ma ban quyen DDPF-XXXX-XXXX-XXXX vao .env")
    p_ac.add_argument("key", help="Ma ban quyen dang DDPF-XXXX-XXXX-XXXX")
    p_ac.add_argument("--license-api-url", help="URL may chu ban quyen Doc Dao")
    return ap


def _make_remote_settings(args: argparse.Namespace) -> tuple[ProviderConfig, str, LicenseClient]:
    p_cfg = resolve_provider_config(
        provider=getattr(args, "provider", None),
        model=getattr(args, "model", None),
        api_key=getattr(args, "api_key", None),
        base_url=getattr(args, "base_url", None),
    )
    l_key, l_url = resolve_license_config(
        license_key=getattr(args, "license_key", None),
        api_url=getattr(args, "license_api_url", None),
        require_key=True,
    )
    return p_cfg, l_key, LicenseClient(l_url)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    args = _build_parser().parse_args(argv)
    try:
        if args.cmd == "translate":
            p_cfg = resolve_provider_config(
                provider=args.provider,
                model=args.model,
                api_key=args.api_key,
                base_url=args.base_url,
            )
            split_over = 0 if args.single_pass else args.auto_split_over
            t_cfg = resolve_translation_config(
                source_lang=args.source_lang,
                batch_size=args.batch_size,
                concurrency=args.concurrency,
                ocr_mode=args.ocr,
                auto_glossary=not args.no_auto_glossary,
                auto_split_over=split_over,
                max_chapter_pages=args.max_chapter_pages,
            )
            res = translate_pdf_end_to_end(
                args.input_pdf,
                args.out,
                provider_cfg=p_cfg,
                cfg=t_cfg,
                pages=args.pages,
                user_glossary_path=args.glossary,
                work_dir=args.work_dir,
                overwrite=args.overwrite,
                render_qa_pages=args.render_qa_pages,
                license_key=args.license_key,
                license_api_url=args.license_api_url,
                log_fn=None if args.quiet else (lambda msg: print(msg, file=sys.stderr, flush=True)),
            )
            print(json.dumps({
                "output_pdf": str(res.output_pdf),
                "audit_md": str(res.audit_md),
                "translated_segments": f"{res.translated_segments}/{res.total_segments}",
                "failed_segments": res.failed_segments,
                "structural_gate": res.structural_gate,
                "untranslated_in_pdf": res.untranslated_in_pdf,
                "elapsed_sec": res.elapsed_sec,
                "llm_usage": res.llm_usage,
            }, ensure_ascii=False, indent=2))
            return 0 if res.structural_gate else 1

        if args.cmd == "extract":
            ocr_mode = resolve_ocr_mode(args.input_pdf.expanduser().resolve(), args.ocr, pages=args.pages)
            translate_pdf = load_core_translate_pdf()
            translate_pdf(
                args.input_pdf, None,
                target_language="vi", source_language=args.source_lang,
                pages=args.pages, engine="handoff", emit_segments=args.out, ocr=ocr_mode,
            )
            print(f"[extract] OK -> {args.out}")
            return 0

        if args.cmd == "glossary":
            p_cfg, l_key, r_client = _make_remote_settings(args)
            r_client.open_session(l_key)
            meta = build_or_load_book_meta(
                args.input_pdf.expanduser().resolve(),
                meta_cache_path=args.out.expanduser().resolve(),
                remote_client=r_client,
                license_key=l_key,
                provider_cfg=p_cfg,
                user_glossary_path=args.glossary,
                auto_glossary=True,
                force_refresh=args.force,
            )
            print(f"[glossary] OK ({len(meta.terms)} thuat ngu) -> {args.out}")
            return 0

        if args.cmd == "translate-segments":
            p_cfg, l_key, r_client = _make_remote_settings(args)
            r_client.open_session(l_key)
            t_cfg = resolve_translation_config(batch_size=args.batch_size, concurrency=args.concurrency)
            meta_raw = args.meta.expanduser().resolve()
            if meta_raw.suffix.lower() == ".json" and "terms" in meta_raw.read_text(encoding="utf-8"):
                meta = BookMeta.from_dict(json.loads(meta_raw.read_text(encoding="utf-8")))
            else:
                meta = load_glossary_file(meta_raw)
            stats = translate_segments_file(
                args.segments_jsonl,
                args.out,
                book_meta=meta,
                remote_client=r_client,
                license_key=l_key,
                provider_cfg=p_cfg,
                cfg=t_cfg,
            )
            print(json.dumps(stats, ensure_ascii=False))
            return 0

        if args.cmd == "rebuild":
            ocr_mode = resolve_ocr_mode(args.input_pdf.expanduser().resolve(), args.ocr, pages=args.pages)
            translate_pdf = load_core_translate_pdf()
            res = translate_pdf(
                args.input_pdf, args.out,
                target_language="vi", source_language=args.source_lang,
                pages=args.pages, engine="handoff", segments=args.segments,
                ocr=ocr_mode, bilingual="off", overwrite=args.overwrite,
            )
            print(f"[rebuild] OK -> {res.path} (untranslated={res.untranslated})")
            return 0

        if args.cmd == "split":
            manifest = split_pdf_book(args.input_pdf.expanduser().resolve(), args.out.expanduser().resolve(), max_chapter_pages=args.max_chapter_pages)
            print(json.dumps({"parts": manifest["total_parts"], "tier": manifest["tier"], "out_dir": str(args.out)}, ensure_ascii=False))
            return 0

        if args.cmd == "merge":
            if args.manifest is not None:
                parts, titles, expected = resolve_manifest_parts(args.manifest, args.translated_dir)
            else:
                parts = list(args.part_pdfs or [])
                titles = None
                expected = None
            rep_mg = merge_pdf_chapters(
                parts, args.out, titles=titles, expected_total_pages=expected, overwrite=args.overwrite
            )
            print(json.dumps(rep_mg, ensure_ascii=False, indent=2))
            return 0

        if args.cmd == "audit":
            import pymupdf

            src_p = args.source_pdf.expanduser().resolve()
            dst_p = args.output_pdf.expanduser().resolve()
            with pymupdf.open(str(src_p)) as d:
                sel = {p + 1 for p in parse_page_selection(args.pages, len(d))}
            rep = audit_pdf(src_p, dst_p, selected_pages=sel, render_dir=args.render_dir)
            base = args.out or dst_p.with_suffix("")
            write_audit_reports(rep, json_path=Path(f"{base}.audit.json"), md_path=Path(f"{base}.audit.md"))
            print(json.dumps({"structural_gate": rep["structural_gate"], "selected_pages_with_vi": rep["selected_pages_with_vi"]}, ensure_ascii=False))
            return 0 if rep["structural_gate"] else 1

        if args.cmd == "doctor":
            rep_dr = run_doctor(
                live_ping=args.live,
                provider=args.provider,
                model=args.model,
                api_key=args.api_key,
                base_url=args.base_url,
                license_key=args.license_key,
                license_api_url=args.license_api_url,
            )
            print(json.dumps(rep_dr, ensure_ascii=False, indent=2))
            return 0 if rep_dr["ready"] else 1

        if args.cmd == "setup":
            rep_st = run_setup(
                provider=args.provider,
                api_key=args.api_key,
                model=args.model,
                base_url=args.base_url,
                license_key=args.license_key,
                license_api_url=args.license_api_url,
                fetch_assets=args.fetch_assets,
                live_ping=args.live,
            )
            print(json.dumps(rep_st, ensure_ascii=False, indent=2))
            return 0 if rep_st["doctor"]["ready"] else 1

        if args.cmd == "buy":
            _, api_url = resolve_license_config(license_api_url=args.license_api_url, require_key=False)
            lic_cli = LicenseClient(api_url)
            order = lic_cli.create_order(buyer_contact=args.contact)
            order_code = int(order["orderCode"])
            payment_code = str(order["paymentCode"])
            qr_path = REPO_ROOT / "assets" / "momo-qr.jpg"
            payload = {
                "orderCode": order_code,
                "paymentCode": payment_code,
                "amountVnd": order["amountVnd"],
                "momoAccountNo": order["momoAccountNo"],
                "momoAccountName": order["momoAccountName"],
                "transferMemo": order["transferMemo"],
                "qrImagePath": str(qr_path) if qr_path.is_file() else None,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            if args.confirm:
                lic_cli.confirm_transfer(order_code, payment_code)
                print("[buy] Đã báo Đọc Dạo xác nhận chuyển khoản qua Telegram.", file=sys.stderr)
            if args.wait:
                print(f"[buy] Đang chờ duyệt đơn #{order_code} ({payment_code})...", file=sys.stderr, flush=True)
                issued_key = lic_cli.wait_for_activation(order_code, payment_code, timeout_sec=args.timeout)
                upsert_env_file(
                    REPO_ROOT / ".env",
                    {"DOCDAO_LICENSE_KEY": issued_key, "DOCDAO_API_URL": api_url},
                    template_path=REPO_ROOT / ".env.example",
                )
                print(json.dumps({"activated": True, "licenseKey": issued_key}, ensure_ascii=False))
            return 0

        if args.cmd == "activate":
            l_key, api_url = resolve_license_config(
                license_key=args.key, license_api_url=args.license_api_url, require_key=True
            )
            session = LicenseClient(api_url).open_session(l_key)
            upsert_env_file(
                REPO_ROOT / ".env",
                {"DOCDAO_LICENSE_KEY": l_key, "DOCDAO_API_URL": api_url},
                template_path=REPO_ROOT / ".env.example",
            )
            print(json.dumps({
                "activated": True,
                "mode": session.mode,
                "keyMasked": session.key_masked,
                "devices": f"{session.devices_used}/{session.max_devices}",
                "engineVersion": session.engine_version,
            }, ensure_ascii=False, indent=2))
            return 0
    except (ConfigError, LicenseError, FileNotFoundError, FileExistsError, ValueError, RuntimeError) as exc:
        print(f"[Lỗi] {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
