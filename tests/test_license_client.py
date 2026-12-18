"""Tests for 500k MoMo license client, checkout polling, and Server Engine RPC calls."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from docdao_pdf.config import resolve_provider_config
from docdao_pdf.license_client import (
    LicenseClient,
    LicenseError,
    RemoteBatchTruncatedError,
    RemoteLLMAuthError,
    get_device_identity,
    resolve_license_config,
)


class LicenseClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self._env_backup = dict(os.environ)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env_backup)

    def test_device_identity_and_resolve_license_config(self) -> None:
        dev_id, label = get_device_identity()
        self.assertEqual(len(dev_id), 32)
        self.assertTrue(label)

        os.environ.pop("DOCDAO_LICENSE_KEY", None)
        with tempfile.TemporaryDirectory() as td:
            empty_env = Path(td) / ".env"
            empty_env.write_text("LLM_PROVIDER=gemini\n", encoding="utf-8")
            with self.assertRaises(LicenseError):
                resolve_license_config(env_file=empty_env, require_key=True)
            with self.assertRaises(LicenseError):
                resolve_license_config(license_key="BAD-KEY", env_file=empty_env)

            k, url = resolve_license_config(
                license_key="ddpf-ab12-cd34-ef56", api_url="https://docdao.pages.dev/", env_file=empty_env
            )
            self.assertEqual(k, "DDPF-AB12-CD34-EF56")
            self.assertEqual(url, "https://docdao.pages.dev")

    def test_buy_wait_and_open_session_server_engine_without_pack(self) -> None:
        sess = MagicMock()

        def mk_resp(status: int, payload: dict):
            r = MagicMock(status_code=status)
            r.json.return_value = payload
            return r

        sess.request.side_effect = [
            mk_resp(200, {"ok": True, "orderCode": 12345, "paymentCode": "DD11223344", "amountVnd": 500_000, "momoAccountNo": "0358495217"}),
            mk_resp(200, {"ok": True, "orderCode": 12345, "status": "PENDING"}),
            mk_resp(200, {"ok": True, "orderCode": 12345, "status": "PAID", "licenseKey": "DDPF-ABCD-EFGH-2345"}),
            mk_resp(
                200,
                {
                    "ok": True,
                    "mode": "server-engine",
                    "engineVersion": "2026.12.18",
                    "license": {"keyMasked": "DDPF...2345", "buyerContact": "a@b.vn", "devicesUsed": 1, "maxDevices": 2},
                },
            ),
        ]

        client = LicenseClient("https://docdao.pages.dev", session=sess)
        order = client.create_order(buyer_contact="a@b.vn")
        self.assertEqual(order["paymentCode"], "DD11223344")

        issued = client.wait_for_activation(12345, "DD11223344", timeout_sec=10, poll_interval=0.01)
        self.assertEqual(issued, "DDPF-ABCD-EFGH-2345")

        session_info = client.open_session(issued)
        self.assertEqual(session_info.mode, "server-engine")
        self.assertEqual(session_info.engine_version, "2026.12.18")
        self.assertEqual(session_info.devices_used, 1)

    @patch("docdao_pdf.license_client.time.sleep", return_value=None)
    def test_health_glossary_and_translate_batch_with_retry_and_usage(self, _sleep) -> None:
        sess = MagicMock()
        p_cfg = resolve_provider_config(provider="gemini", api_key="test-gemini-key")

        def mk_resp(status: int, payload: dict):
            r = MagicMock(status_code=status)
            r.json.return_value = payload
            return r

        sess.request.side_effect = [
            mk_resp(200, {"ok": True, "latencyMs": 120, "usage": {"api_calls": 1, "prompt_tokens": 10, "output_tokens": 5, "total_tokens": 15}}),
            mk_resp(200, {"ok": True, "bookMeta": {"title": "Triết Học", "terms": {"qualia": "cảm tính chất"}}, "usage": {"api_calls": 1, "prompt_tokens": 100, "output_tokens": 40, "total_tokens": 140}}),
            mk_resp(429, {"ok": False, "error": "LLM_RATE_LIMIT", "message": "Rate limited"}),
            mk_resp(200, {"ok": True, "translations": {"Hello": "Xin chào"}, "failures": [], "usage": {"api_calls": 1, "prompt_tokens": 50, "output_tokens": 20, "total_tokens": 70}}),
        ]

        client = LicenseClient("https://docdao.pages.dev", session=sess)
        h = client.health_check_llm("DDPF-2345-6789-ABCD", p_cfg)
        self.assertTrue(h["ok"])

        meta = client.extract_glossary(
            "DDPF-2345-6789-ABCD",
            p_cfg,
            filename="demo.pdf",
            pdf_meta={},
            toc_lines=[],
            sample_text="Qualia text",
        )
        self.assertEqual(meta["title"], "Triết Học")

        trans, fails = client.translate_batch(
            "DDPF-2345-6789-ABCD",
            p_cfg,
            items=["Hello"],
            context_before=[],
            context_after=[],
            book_meta=meta,
        )
        self.assertEqual(trans, {"Hello": "Xin chào"})
        self.assertEqual(fails, [])
        self.assertEqual(client.get_usage()["total_tokens"], 225)
        self.assertEqual(client.get_usage()["api_calls"], 3)

    def test_remote_errors_fail_fast_on_device_cap_auth_and_truncation(self) -> None:
        p_cfg = resolve_provider_config(provider="gemini", api_key="bad-key")

        sess = MagicMock()
        r_cap = MagicMock(status_code=403)
        r_cap.json.return_value = {"ok": False, "error": "DEVICE_LIMIT_EXCEEDED", "message": "Đủ 2/2 máy"}
        sess.request.return_value = r_cap
        with self.assertRaises(LicenseError):
            LicenseClient("https://docdao.pages.dev", session=sess).open_session("DDPF-2345-6789-ABCD")

        sess2 = MagicMock()
        r_auth = MagicMock(status_code=422)
        r_auth.json.return_value = {"ok": False, "error": "LLM_AUTH_ERROR", "message": "Bad Gemini key"}
        sess2.request.return_value = r_auth
        with self.assertRaises(RemoteLLMAuthError):
            LicenseClient("https://docdao.pages.dev", session=sess2).translate_batch(
                "DDPF-2345-6789-ABCD", p_cfg, items=["A"], context_before=[], context_after=[], book_meta={}
            )
        self.assertEqual(sess2.request.call_count, 1)

        sess3 = MagicMock()
        r_trunc = MagicMock(status_code=422)
        r_trunc.json.return_value = {"ok": False, "error": "BATCH_TRUNCATED", "message": "MAX_TOKENS"}
        sess3.request.return_value = r_trunc
        with self.assertRaises(RemoteBatchTruncatedError):
            LicenseClient("https://docdao.pages.dev", session=sess3).translate_batch(
                "DDPF-2345-6789-ABCD", p_cfg, items=["A", "B"], context_before=[], context_after=[], book_meta={}
            )
        self.assertEqual(sess3.request.call_count, 1)
