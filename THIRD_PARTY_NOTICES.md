# Third-party notices

The `pdf2zh/` directory is a preservation-focused core fork derived from [PDFMathTranslate](https://github.com/PDFMathTranslate/PDFMathTranslate) version 1.9.11. It retains the PDF parsing, formula handling, layout detection, rendering, and cache code used by this project and is licensed under the GNU Affero General Public License version 3 ([LICENSE](LICENSE)).

The core uses [BabelDOC](https://github.com/funstory-ai/BabelDOC) version 0.2.33 for pinned layout-model and font assets. BabelDOC is licensed under the GNU Affero General Public License version 3.

The bundled fonts in `app/fonts/` (`Be Vietnam Pro` and `JetBrains Mono`) are licensed under the SIL Open Font License 1.1 (see `app/fonts/*-OFL.txt`).

In the default `docdao-pdf` workflow, document segments are translated via the user's directly configured Google Gemini or OpenAI-compatible LLM API endpoint (via `.env`), subject to that API provider's terms of service.
