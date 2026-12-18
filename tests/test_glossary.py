"""Tests for glossary loading (YAML/JSON/TXT/CSV), PDF preview, and merging."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import pymupdf

from docdao_pdf.config import resolve_provider_config
from docdao_pdf.glossary import BookMeta, build_or_load_book_meta, load_glossary_file, merge_book_meta


class GlossaryTests(unittest.TestCase):
    def test_load_yaml_txt_and_csv_glossaries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            yp = root / "g.yaml"
            yp.write_text('domain: "Triết học"\nterms:\n  "bad faith": "ngụy tín"\n', encoding="utf-8")
            ym = load_glossary_file(yp)
            self.assertEqual(ym.domain, "Triết học")
            self.assertEqual(ym.terms["bad faith"], "ngụy tín")

            tp = root / "g.txt"
            tp.write_text("PRESERVE: API\nTRANSLATE: supervenience -> tính siêu phụ thuộc\nqualia = cảm tính chất\n", encoding="utf-8")
            tm = load_glossary_file(tp)
            self.assertEqual(tm.terms["API"], "API")
            self.assertEqual(tm.terms["supervenience"], "tính siêu phụ thuộc")
            self.assertEqual(tm.terms["qualia"], "cảm tính chất")

            cp = root / "g.csv"
            cp.write_text("src,vi\nwill to power,ý chí quyền lực\n", encoding="utf-8")
            cm = load_glossary_file(cp)
            self.assertEqual(cm.terms["will to power"], "ý chí quyền lực")

    def test_auto_glossary_merges_user_overrides_and_caches(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pdf_p = root / "demo.pdf"
            doc = pymupdf.open()
            doc.new_page().insert_text((72, 72), "Chapter 1: Consciousness and Qualia in Philosophy")
            doc.save(pdf_p)
            doc.close()

            user_g = root / "user.json"
            user_g.write_text(json.dumps({"terms": {"Qualia": "Cảm tính chất (chuẩn)"}}, ensure_ascii=False), encoding="utf-8")

            fake_remote = MagicMock()
            fake_remote.extract_glossary.return_value = {
                "title": "Ý Thức Và Cảm Tính Chất",
                "author": "Tác giả A",
                "domain": "Triết học Tâm thức",
                "tone": "Học thuật sáng rõ",
                "extra_rules": ["Không dùng đại từ robot"],
                "terms": {"Qualia": "Cảm tính", "Consciousness": "Ý thức"},
            }
            p_cfg = resolve_provider_config(provider="gemini", api_key="k1")
            cache_p = root / "book_meta.json"
            meta = build_or_load_book_meta(
                pdf_p,
                meta_cache_path=cache_p,
                remote_client=fake_remote,
                license_key="DDPF-2345-6789-ABCD",
                provider_cfg=p_cfg,
                user_glossary_path=user_g,
            )
            self.assertEqual(meta.terms["Consciousness"], "Ý thức")
            self.assertEqual(meta.terms["Qualia"], "Cảm tính chất (chuẩn)")
            self.assertTrue(cache_p.is_file())

            # Second call hits cache without calling remote server again
            fake_remote.extract_glossary.reset_mock()
            meta2 = build_or_load_book_meta(
                pdf_p,
                meta_cache_path=cache_p,
                remote_client=fake_remote,
                license_key="DDPF-2345-6789-ABCD",
                provider_cfg=p_cfg,
            )
            self.assertEqual(meta2.title, "Ý Thức Và Cảm Tính Chất")
            fake_remote.extract_glossary.assert_not_called()

    def test_merge_book_meta_preserves_auto_when_user_omits_fields(self) -> None:
        auto = BookMeta(title="Tựa Chuẩn", author="Kant", domain="Triết học", terms={"a": "1"})
        user = BookMeta(title="Tài liệu PDF", terms={"b": "2"})
        merged = merge_book_meta(auto, user)
        self.assertEqual(merged.title, "Tựa Chuẩn")
        self.assertEqual(merged.terms, {"a": "1", "b": "2"})
