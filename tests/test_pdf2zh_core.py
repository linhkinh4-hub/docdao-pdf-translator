"""Smoke tests verifying bundled pdf2zh core contract and PDF structural audit."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

from docdao_pdf.qa.pdf_audit import audit_pdf, write_audit_reports

REPO_ROOT = Path(__file__).resolve().parents[1]


class BundledCoreTests(unittest.TestCase):
    def test_bundled_pdf2zh_core_and_fonts_present(self) -> None:
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        import pdf2zh
        from scripts.translate_pdf import _require_core

        _require_core()
        self.assertEqual(pdf2zh.__version__, "1.9.11")
        self.assertTrue((REPO_ROOT / "app" / "fonts" / "BeVietnamPro-Regular.ttf").is_file())

    def test_cli_help_succeeds(self) -> None:
        from docdao_pdf.cli import _build_parser

        help_text = _build_parser().format_help()
        self.assertIn("translate", help_text)
        self.assertIn("buy", help_text)
        self.assertIn("activate", help_text)
        self.assertIn("split", help_text)

    def test_audit_pdf_detects_clean_vietnamese_and_forbidden_markers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src.pdf"
            dst_ok = root / "dst_ok.pdf"
            dst_bad = root / "dst_bad.pdf"
            font_path = REPO_ROOT / "app" / "fonts" / "BeVietnamPro-Regular.ttf"

            d_src = pymupdf.open()
            d_src.new_page().insert_text((72, 72), "Philosophy of consciousness")
            d_src.save(src)
            d_src.close()

            d_ok = pymupdf.open()
            p_ok = d_ok.new_page()
            p_ok.insert_font(fontname="vi", fontfile=str(font_path))
            p_ok.insert_text((72, 72), "Triết học về ý thức", fontname="vi")
            d_ok.save(dst_ok)
            d_ok.close()

            rep_ok = audit_pdf(src, dst_ok, render_dir=root / "renders")
            self.assertTrue(rep_ok["structural_gate"])
            self.assertEqual(rep_ok["selected_pages_with_vi"], 1)
            self.assertTrue((root / "renders" / "page_0001_vi.png").is_file())
            write_audit_reports(rep_ok, json_path=root / "rep.json", md_path=root / "rep.md")
            self.assertTrue((root / "rep.md").is_file())

            d_bad = pymupdf.open()
            d_bad.new_page().insert_text((72, 72), "Broken marker <b0></b0>")
            d_bad.save(dst_bad)
            d_bad.close()
            rep_bad = audit_pdf(src, dst_bad)
            self.assertFalse(rep_bad["structural_gate"])
            self.assertIn("<b0>", rep_bad["pages"][0]["forbidden_markers"])

            # Untranslated prose output must NOT pass structural_gate silently
            dst_untranslated = root / "dst_en.pdf"
            d_en = pymupdf.open()
            d_en.new_page().insert_text((72, 72), "Philosophy of consciousness remains untranslated.")
            d_en.save(dst_untranslated)
            d_en.close()
            rep_en = audit_pdf(src, dst_untranslated)
            self.assertTrue(rep_en["no_vietnamese_output"])
            self.assertFalse(rep_en["structural_gate"])

    def test_doctor_reports_bundled_core_and_fonts(self) -> None:
        from docdao_pdf.doctor import run_doctor

        rep = run_doctor(live_ping=False, provider="gemini", api_key="dummy-key-for-test", license_key="DDPF-2345-6789-ABCD")
        self.assertTrue(rep["bundled_core"]["ok"])
        self.assertTrue(rep["bundled_fonts_ok"])
        self.assertEqual(rep["missing_dependencies"], [])
        self.assertTrue(rep["llm"]["configured"])
        self.assertEqual(rep["llm"]["api_key_masked"], "dumm...test")
        self.assertTrue(rep["license"]["configured"])
        self.assertEqual(rep["license"]["key_masked"], "DDPF...ABCD")

    def test_no_proprietary_prompt_or_wordlist_or_direct_llm_in_public_repo(self) -> None:
        forbidden_files = (
            "src/docdao_pdf/prompts.py",
            "src/docdao_pdf/llm_client.py",
            "src/docdao_pdf/qa/calque_rules.py",
            "src/docdao_pdf/qa/orthography.py",
            "src/docdao_pdf/qa/orthography_lists.py",
            "src/docdao_pdf/qa/segment_qa.py",
            "tests/pack_fixture.py",
        )
        for rel in forbidden_files:
            self.assertFalse((REPO_ROOT / rel).exists(), f"Server-only file must not exist in Public repo: {rel}")

        proprietary_and_bypass_markers = (
            "CHUẨN BIÊN DỊCH XUẤT BẢN ĐỌC DẠO",
            "hiến pháp bên trong",
            "học thuyết vui vẻ",
            "máy ảnh tối",
            "sắc xuất",
            "ý chí sức mạnh",
            "cái mà",
            ":generateContent",
            "/chat/completions",
            "x-goog-api-key",
        )
        for py_file in (REPO_ROOT / "src" / "docdao_pdf").rglob("*.py"):
            txt = py_file.read_text(encoding="utf-8")
            for marker in proprietary_and_bypass_markers:
                if marker == "/chat/completions" and py_file.name == "config.py":
                    continue
                self.assertNotIn(marker, txt, f"Proprietary or direct-LLM marker leaked in Public src: {py_file.name}")

    def test_antigravity_onboarding_and_setup_files_present(self) -> None:
        required = (
            "AGENTS.md",
            ".agents/skills/docdao-pdf-translate/SKILL.md",
            "COMMERCIAL_LICENSE.md",
            "assets/momo-qr.jpg",
            "setup.sh",
            "setup.ps1",
            ".env.example",
            "examples/sample_glossary.yaml",
            "input/.gitkeep",
        )
        for rel in required:
            self.assertTrue((REPO_ROOT / rel).is_file(), f"Missing onboarding file: {rel}")
