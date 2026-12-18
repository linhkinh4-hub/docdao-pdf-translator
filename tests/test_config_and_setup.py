"""Tests for `.env` loading, provider config resolution, and non-interactive setup."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from docdao_pdf.config import ConfigError, load_dotenv, resolve_provider_config
from docdao_pdf.setup_cmd import run_setup, upsert_env_file


class ConfigAndSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._env_backup = dict(os.environ)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env_backup)

    def test_load_dotenv_and_resolve_gemini_config(self) -> None:
        for k in ("LLM_PROVIDER", "GEMINI_API_KEY", "GEMINI_MODEL"):
            os.environ.pop(k, None)
        with tempfile.TemporaryDirectory() as td:
            env_fp = Path(td) / ".env"
            env_fp.write_text(
                'LLM_PROVIDER=gemini\nGEMINI_API_KEY="test-key-123"\nGEMINI_MODEL=gemini-2.5-flash\n',
                encoding="utf-8",
            )
            load_dotenv(env_fp)
            cfg = resolve_provider_config(env_file=env_fp)
            self.assertEqual(cfg.provider, "gemini")
            self.assertEqual(cfg.api_key, "test-key-123")
            self.assertEqual(cfg.model, "gemini-2.5-flash")

    def test_missing_api_key_raises_clear_error(self) -> None:
        os.environ.pop("OPENAI_API_KEY", None)
        with tempfile.TemporaryDirectory() as td:
            empty_env = Path(td) / ".env"
            empty_env.write_text("LLM_PROVIDER=openai\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                resolve_provider_config(provider="openai", env_file=empty_env)

    def test_openai_url_normalization(self) -> None:
        cfg = resolve_provider_config(
            provider="openai",
            api_key="sk-test",
            base_url="https://api.example.com/v1/chat/completions",
        )
        self.assertEqual(cfg.base_url, "https://api.example.com/v1")

    def test_upsert_env_file_and_non_interactive_setup(self) -> None:
        for k in ("LLM_PROVIDER", "GEMINI_API_KEY", "GEMINI_MODEL", "DOCDAO_LICENSE_KEY", "DOCDAO_API_URL"):
            os.environ.pop(k, None)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tmpl = root / ".env.example"
            tmpl.write_text("# Comment kept\nLLM_PROVIDER=gemini\nGEMINI_API_KEY=\nBATCH_SIZE=12\n", encoding="utf-8")
            env_fp = root / ".env"

            written = upsert_env_file(env_fp, {"GEMINI_API_KEY": "my-secret"}, template_path=tmpl)
            text = written.read_text(encoding="utf-8")
            self.assertIn("# Comment kept", text)
            self.assertIn("GEMINI_API_KEY=my-secret", text)
            self.assertIn("BATCH_SIZE=12", text)

            res = run_setup(
                provider="gemini",
                api_key="setup-key-abc",
                license_key="DDPF-2345-6789-ABCD",
                license_api_url="https://docdao.pages.dev",
                env_path=env_fp,
                live_ping=False,
            )
            self.assertEqual(res["provider"], "gemini")
            self.assertTrue(res["doctor"]["llm"]["configured"])
            self.assertTrue(res["doctor"]["license"]["configured"])
            self.assertIn("DDPF-2345-6789-ABCD", env_fp.read_text(encoding="utf-8"))
