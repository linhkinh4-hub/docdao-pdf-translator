"""Tests for 100%-page-conserving PDF book splitter and scan OCR auto-detection."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pymupdf

from docdao_pdf.preclean import inspect_pdf_scan_status, parse_page_selection
from docdao_pdf.splitter import (
    assert_page_conservation,
    merge_pdf_chapters,
    resolve_manifest_parts,
    split_pdf_book,
)


class SplitterAndPrecleanTests(unittest.TestCase):
    def test_split_pdf_book_uses_bookmarks_and_conserves_all_pages(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "book.pdf"
            doc = pymupdf.open()
            for p in range(1, 7):
                page = doc.new_page()
                page.insert_text((72, 72), f"Page {p}: Substantial scholarly content on logic and reason.")
            doc.set_toc([[1, "Chapter 1", 1], [1, "Chapter 2", 4]])
            doc.save(src)
            doc.close()

            out_dir = root / "split_out"
            manifest = split_pdf_book(src, out_dir)
            self.assertEqual(manifest["tier"], "tier0_bookmarks")
            self.assertEqual(manifest["total_pages"], 6)
            self.assertEqual(manifest["total_parts"], 2)
            assert_page_conservation(manifest["parts"], 6)

            reopened_pages = 0
            for part in manifest["parts"]:
                with pymupdf.open(out_dir / part["file"]) as pd:
                    reopened_pages += len(pd)
            self.assertEqual(reopened_pages, 6)

    def test_inspect_pdf_scan_status_distinguishes_text_vs_image_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            text_pdf = root / "text.pdf"
            d1 = pymupdf.open()
            d1.new_page().insert_text((72, 72), "This digital PDF has plenty of extractable prose text across the entire page body so OCR is unnecessary." * 2)
            d1.save(text_pdf)
            d1.close()
            self.assertFalse(inspect_pdf_scan_status(text_pdf)["needs_ocr"])

            scan_pdf = root / "scan.pdf"
            d2 = pymupdf.open()
            pg = d2.new_page(width=300, height=200)
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 200), False)
            pix.clear_with(245)
            pg.insert_image(pg.rect, pixmap=pix)
            d2.save(scan_pdf)
            d2.close()
            self.assertTrue(inspect_pdf_scan_status(scan_pdf)["needs_ocr"])

    def test_merge_pdf_chapters_from_manifest_preserves_pages_and_blocks_partial_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "book.pdf"
            doc = pymupdf.open()
            for p in range(1, 5):
                doc.new_page().insert_text((72, 72), f"Page {p}")
            doc.set_toc([[1, "Ch 1", 1], [1, "Ch 2", 3]])
            doc.save(src)
            doc.close()

            split_dir = root / "split"
            manifest = split_pdf_book(src, split_dir)
            vi_dir = root / "vi_parts"
            vi_dir.mkdir()
            first_stem = Path(manifest["parts"][0]["file"]).stem
            (vi_dir / f"{first_stem}-vi.pdf").write_bytes((split_dir / manifest["parts"][0]["file"]).read_bytes())

            # Missing chapter 2 inside translated_dir must NOT silently fall back to untranslated source
            with self.assertRaises(FileNotFoundError):
                resolve_manifest_parts(split_dir / "split_manifest.json", translated_dir=vi_dir)

            second_stem = Path(manifest["parts"][1]["file"]).stem
            (vi_dir / f"{second_stem}-vi.pdf").write_bytes((split_dir / manifest["parts"][1]["file"]).read_bytes())
            parts, titles, expected = resolve_manifest_parts(split_dir / "split_manifest.json", translated_dir=vi_dir)
            merged_out = root / "merged-vi.pdf"
            rep = merge_pdf_chapters(parts, merged_out, titles=titles, expected_total_pages=expected)
            self.assertEqual(rep["total_pages"], 4)
            self.assertEqual(rep["total_parts"], 2)
            with pymupdf.open(merged_out) as mdoc:
                self.assertEqual(len(mdoc), 4)
                self.assertEqual(len(mdoc.get_toc()), 2)

    def test_parse_page_selection_rejects_invalid_and_reversed_ranges(self) -> None:
        self.assertEqual(parse_page_selection("1, 3-4", 5), [0, 2, 3])
        with self.assertRaises(ValueError):
            parse_page_selection("5-2", 10)
        with self.assertRaises(ValueError):
            parse_page_selection("0-3", 10)
        with self.assertRaises(ValueError):
            parse_page_selection("abc", 10)
