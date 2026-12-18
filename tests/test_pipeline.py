"""End-to-end integration tests for extract -> server glossary -> server translate+QA -> rebuild -> audit."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pymupdf

from docdao_pdf.batch_translator import translate_segments_file
from docdao_pdf.config import TranslationConfig, resolve_provider_config
from docdao_pdf.glossary import BookMeta
from docdao_pdf.license_client import LicenseSession, RemoteBatchTruncatedError
from docdao_pdf.pipeline import translate_pdf_end_to_end

REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_LICENSE = "DDPF-2345-6789-ABCD"


def _test_provider_cfg():
    return resolve_provider_config(provider="gemini", api_key="test-key-for-pipeline")


def _test_session():
    return LicenseSession(
        engine_version="2026.12.18",
        mode="server-engine",
        key_masked="DDPF...ABCD",
        buyer_contact="test@docdao.vn",
        devices_used=1,
        max_devices=2,
    )


class PipelineIntegrationTests(unittest.TestCase):
    def test_end_to_end_pipeline_with_mocked_remote_and_real_audit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_pdf = root / "sample.pdf"
            out_dir = root / "out"
            font_path = REPO_ROOT / "app" / "fonts" / "BeVietnamPro-Regular.ttf"

            doc = pymupdf.open()
            doc.new_page().insert_text((72, 72), "Consciousness is a central mystery in modern philosophy.")
            doc.save(src_pdf)
            doc.close()

            def fake_extract(input_pdf, _out, **kwargs):
                emit = Path(kwargs["emit_segments"])
                emit.parent.mkdir(parents=True, exist_ok=True)
                emit.write_text(
                    json.dumps({"src": "Consciousness is a <s1>central</s1> mystery in modern philosophy."}) + "\n",
                    encoding="utf-8",
                )
                return SimpleNamespace(path=None, untranslated=0, reasons={})

            def fake_rebuild(input_pdf, out_dir_arg, **kwargs):
                seg_path = Path(kwargs["segments"])
                rows = [json.loads(line) for line in seg_path.read_text(encoding="utf-8").splitlines() if line.strip()]
                dst_text = rows[0]["dst"].replace("<s1>", "").replace("</s1>", "")
                out_pdf = Path(out_dir_arg) / f"{Path(input_pdf).stem}-vi.pdf"
                out_doc = pymupdf.open()
                pg = out_doc.new_page()
                pg.insert_font(fontname="vi", fontfile=str(font_path))
                pg.insert_text((72, 72), dst_text, fontname="vi")
                out_doc.save(out_pdf)
                out_doc.close()
                emit = Path(kwargs["emit_segments"])
                emit.write_text("", encoding="utf-8")
                return SimpleNamespace(path=out_pdf, untranslated=0, reasons={})

            fake_remote = MagicMock()
            fake_remote.api_url = "https://docdao.pages.dev"
            fake_remote.open_session.return_value = _test_session()
            fake_remote.extract_glossary.return_value = {
                "title": "Bí Ẩn Ý Thức",
                "author": "Tác Giả",
                "domain": "Triết học",
                "tone": "Học thuật",
                "extra_rules": ["Giữ đúng nghĩa"],
                "terms": {"Consciousness": "Ý thức"},
            }
            fake_remote.translate_batch.return_value = (
                {"Consciousness is a <s1>central</s1> mystery in modern philosophy.": "Ý thức là một bí ẩn <s1>trung tâm</s1> trong triết học hiện đại."},
                [],
            )
            fake_remote.get_usage.return_value = {
                "api_calls": 2,
                "prompt_tokens": 500,
                "output_tokens": 120,
                "total_tokens": 620,
            }

            cfg = TranslationConfig(batch_size=5, concurrency=1, max_retries=2, ocr_mode="off", auto_glossary=True)
            res = translate_pdf_end_to_end(
                src_pdf,
                out_dir,
                provider_cfg=_test_provider_cfg(),
                cfg=cfg,
                license_key=TEST_LICENSE,
                remote_client=fake_remote,
                extract_fn=fake_extract,
                rebuild_fn=fake_rebuild,
            )

            self.assertTrue(res.output_pdf.is_file())
            self.assertTrue(res.audit_json.is_file())
            self.assertTrue(res.audit_md.is_file())
            self.assertTrue(res.structural_gate)
            self.assertEqual(res.translated_segments, 1)
            self.assertEqual(res.failed_segments, 0)
            self.assertEqual(res.llm_usage.get("total_tokens"), 620)
            self.assertIn("620", res.audit_md.read_text(encoding="utf-8"))
            fake_remote.open_session.assert_called_once_with(TEST_LICENSE)
            fake_remote.extract_glossary.assert_called_once()
            fake_remote.translate_batch.assert_called_once()

    def test_real_bundled_pdf2zh_core_extract_and_rebuild_smoke(self) -> None:
        """Exercise the real bundled pdf2zh layout engine + font rendering end-to-end."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_pdf = root / "real_smoke.pdf"
            out_dir = root / "out"

            doc = pymupdf.open()
            page = doc.new_page()
            page.insert_text(
                (72, 100),
                "Artificial intelligence raises deep philosophical questions about human consciousness and logical reasoning.",
                fontsize=12,
            )
            doc.save(src_pdf)
            doc.close()

            fake_remote = MagicMock()
            fake_remote.api_url = "https://docdao.pages.dev"
            fake_remote.open_session.return_value = _test_session()
            fake_remote.translate_batch.side_effect = (
                lambda *_a, items, **_kw: (
                    {s: "Trí tuệ nhân tạo đặt ra những câu hỏi triết học sâu sắc về ý thức con người và lập luận logic." for s in items},
                    [],
                )
            )
            fake_remote.get_usage.return_value = {"api_calls": 1, "prompt_tokens": 20, "output_tokens": 20, "total_tokens": 40}

            cfg = TranslationConfig(batch_size=5, concurrency=1, max_retries=1, ocr_mode="off", auto_glossary=False)
            res = translate_pdf_end_to_end(
                src_pdf,
                out_dir,
                provider_cfg=_test_provider_cfg(),
                cfg=cfg,
                license_key=TEST_LICENSE,
                remote_client=fake_remote,
            )

            self.assertTrue(res.output_pdf.is_file())
            self.assertTrue(res.structural_gate)
            with pymupdf.open(res.output_pdf) as out_doc:
                self.assertEqual(len(out_doc), 1)
                self.assertIn("Trí tuệ nhân tạo", out_doc[0].get_text())

    def test_fail_fast_when_output_exists_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_pdf = root / "book.pdf"
            out_dir = root / "out"
            out_dir.mkdir()
            (out_dir / "book-vi.pdf").write_bytes(b"%PDF-1.4\n")
            d = pymupdf.open()
            d.new_page().insert_text((72, 72), "Hello")
            d.save(src_pdf)
            d.close()

            fake_remote = MagicMock()
            cfg = TranslationConfig(ocr_mode="off")
            with self.assertRaises(FileExistsError):
                translate_pdf_end_to_end(
                    src_pdf,
                    out_dir,
                    provider_cfg=_test_provider_cfg(),
                    cfg=cfg,
                    license_key=TEST_LICENSE,
                    remote_client=fake_remote,
                    overwrite=False,
                )
            fake_remote.open_session.assert_not_called()

    def test_adaptive_batch_halving_recovers_from_truncation_and_clears_stale_failures(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            segs = root / "segments.jsonl"
            trans = root / "translations.jsonl"
            failed = root / "failed_segments.jsonl"
            failed.write_text('{"src": "stale", "reason": "old"}\n', encoding="utf-8")
            segs.write_text(
                "\n".join(
                    json.dumps({"src": f"Philosophy sentence {i} explores human reason carefully."})
                    for i in range(1, 5)
                )
                + "\n",
                encoding="utf-8",
            )

            class SplitAwareRemote:
                def translate_batch(self, _lic, _pcfg, *, items, **_kw):
                    if len(items) > 2:
                        raise RemoteBatchTruncatedError("too many tokens in batch")
                    return {s: f"Câu triết học khám phá lý trí con người một cách rõ ràng ({i})." for i, s in enumerate(items, 1)}, []

            cfg = TranslationConfig(batch_size=4, concurrency=1, max_retries=1)
            progress_events: list[tuple[int, int]] = []
            stats = translate_segments_file(
                segs,
                trans,
                book_meta=BookMeta(title="Demo"),
                remote_client=SplitAwareRemote(),  # type: ignore[arg-type]
                license_key=TEST_LICENSE,
                provider_cfg=_test_provider_cfg(),
                cfg=cfg,
                failed_jsonl=failed,
                on_batch_done=lambda d, t: progress_events.append((d, t)),
            )
            self.assertEqual(stats, {"total": 4, "translated": 4, "failed": 0})
            self.assertFalse(failed.exists())
            self.assertTrue(progress_events and progress_events[-1] == (4, 4))

    def test_catchup_skips_already_failed_segments_without_rebilling(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_pdf = root / "catchup.pdf"
            out_dir = root / "out"
            font_path = REPO_ROOT / "app" / "fonts" / "BeVietnamPro-Regular.ttf"

            d = pymupdf.open()
            d.new_page().insert_text((72, 72), "Consciousness research continues.")
            d.save(src_pdf)
            d.close()

            def fake_extract(_src, _out, **kwargs):
                emit = Path(kwargs["emit_segments"])
                rows = [{"src": "Good <b0></b0> line."}, {"src": "Broken tag <b0></b0> line."}]
                emit.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
                return SimpleNamespace(path=None, untranslated=0, reasons={})

            rebuild_calls = 0

            def fake_rebuild(input_pdf, out_dir_arg, **kwargs):
                nonlocal rebuild_calls
                rebuild_calls += 1
                out_pdf = Path(out_dir_arg) / f"{Path(input_pdf).stem}-vi.pdf"
                od = pymupdf.open()
                pg = od.new_page()
                pg.insert_font(fontname="vi", fontfile=str(font_path))
                pg.insert_text((72, 72), "Dòng tốt đã dịch xong.", fontname="vi")
                od.save(out_pdf)
                od.close()
                Path(kwargs["emit_segments"]).write_text(
                    json.dumps({"src": "Broken tag <b0></b0> line."}) + "\n", encoding="utf-8"
                )
                return SimpleNamespace(path=out_pdf, untranslated=1, reasons={"FormulaPlaceholderError": 1})

            class SelectiveRemote:
                api_url = "https://docdao.pages.dev"

                def __init__(self) -> None:
                    self.calls = 0

                def open_session(self, _k):
                    return _test_session()

                def get_usage(self):
                    return {"api_calls": self.calls, "prompt_tokens": 100, "output_tokens": 30, "total_tokens": 130}

                def translate_batch(self, _lic, _pcfg, *, items, **_kw):
                    self.calls += 1
                    passed = {}
                    failed = []
                    for s in items:
                        if "Good" in s:
                            passed[s] = "Dòng <b0></b0> chuẩn."
                        else:
                            failed.append({"src": s, "reason": "Không đạt chuẩn kiểm định QA."})
                    return passed, failed

            remote = SelectiveRemote()
            cfg = TranslationConfig(batch_size=5, concurrency=1, max_retries=1, ocr_mode="off", auto_glossary=False)
            res = translate_pdf_end_to_end(
                src_pdf,
                out_dir,
                provider_cfg=_test_provider_cfg(),
                cfg=cfg,
                license_key=TEST_LICENSE,
                remote_client=remote,  # type: ignore[arg-type]
                extract_fn=fake_extract,
                rebuild_fn=fake_rebuild,
            )
            self.assertEqual(rebuild_calls, 1)
            self.assertEqual(res.translated_segments, 1)
            self.assertEqual(res.failed_segments, 1)
            self.assertEqual(remote.calls, 1)

    def test_auto_split_thick_book_builds_global_glossary_splits_and_merges(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_pdf = root / "thick_book.pdf"
            out_dir = root / "out"
            font_path = REPO_ROOT / "app" / "fonts" / "BeVietnamPro-Regular.ttf"

            doc = pymupdf.open()
            for pg in range(1, 7):
                page = doc.new_page()
                page.insert_text((72, 72), f"Page {pg}: Reason and consciousness develop systematically across chapters.")
            doc.set_toc([[1, "Part 1 Foundations", 1], [1, "Part 2 Applications", 4]])
            doc.save(src_pdf)
            doc.close()

            def fake_extract(part_pdf, _out, **kwargs):
                emit = Path(kwargs["emit_segments"])
                emit.parent.mkdir(parents=True, exist_ok=True)
                emit.write_text(
                    json.dumps({"src": f"Content from {Path(part_pdf).stem} on consciousness."}) + "\n",
                    encoding="utf-8",
                )
                return SimpleNamespace(path=None, untranslated=0, reasons={})

            def fake_rebuild(part_pdf, out_dir_arg, **kwargs):
                out_pdf = Path(out_dir_arg) / f"{Path(part_pdf).stem}-vi.pdf"
                with pymupdf.open(str(part_pdf)) as sdoc:
                    page_cnt = len(sdoc)
                od = pymupdf.open()
                for idx in range(page_cnt):
                    pg = od.new_page()
                    pg.insert_font(fontname="vi", fontfile=str(font_path))
                    pg.insert_text((72, 72), f"Bản dịch {Path(part_pdf).stem} trang {idx + 1}.", fontname="vi")
                od.save(out_pdf)
                od.close()
                Path(kwargs["emit_segments"]).write_text("", encoding="utf-8")
                return SimpleNamespace(path=out_pdf, untranslated=0, reasons={})

            class AutoSplitRemote:
                api_url = "https://docdao.pages.dev"

                def __init__(self) -> None:
                    self.glossary_calls = 0
                    self.batch_calls = 0

                def open_session(self, _k):
                    return _test_session()

                def get_usage(self):
                    return {"api_calls": self.glossary_calls + self.batch_calls, "prompt_tokens": 300, "output_tokens": 90, "total_tokens": 390}

                def extract_glossary(self, *_a, **_kw):
                    self.glossary_calls += 1
                    return {
                        "title": "Sách Dày Thử Nghiệm",
                        "author": "Tác giả",
                        "domain": "Triết học",
                        "tone": "Học thuật",
                        "extra_rules": ["Nhất quán thuật ngữ"],
                        "terms": {"consciousness": "ý thức"},
                    }

                def translate_batch(self, *_a, items, **_kw):
                    self.batch_calls += 1
                    return {s: f"Nội dung {i} đã dịch về ý thức chuẩn xác." for i, s in enumerate(items, 1)}, []

            remote = AutoSplitRemote()
            cfg = TranslationConfig(
                batch_size=5,
                concurrency=1,
                ocr_mode="off",
                auto_glossary=True,
                auto_split_over=3,
                max_chapter_pages=3,
            )
            res = translate_pdf_end_to_end(
                src_pdf,
                out_dir,
                provider_cfg=_test_provider_cfg(),
                cfg=cfg,
                license_key=TEST_LICENSE,
                remote_client=remote,  # type: ignore[arg-type]
                extract_fn=fake_extract,
                rebuild_fn=fake_rebuild,
            )
            self.assertEqual(remote.glossary_calls, 1)
            self.assertEqual(remote.batch_calls, 2)
            self.assertTrue(res.output_pdf.is_file())
            self.assertTrue(res.structural_gate)
            with pymupdf.open(res.output_pdf) as merged:
                self.assertEqual(len(merged), 6)
                self.assertEqual(len(merged.get_toc()), 2)
