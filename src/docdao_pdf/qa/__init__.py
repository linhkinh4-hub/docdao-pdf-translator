"""PDF structural, layout-bounds, and mojibake post-build audit helpers."""

from __future__ import annotations

from docdao_pdf.qa.pdf_audit import audit_pdf, write_audit_reports

__all__ = [
    "audit_pdf",
    "write_audit_reports",
]
