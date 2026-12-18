"""Client for Doc Dao 500k MoMo license checkout, verification, and Server-Side Translation/QA Engine."""

from __future__ import annotations

import hashlib
import os
import platform
import random
import re
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from docdao_pdf.config import ConfigError, ProviderConfig, load_dotenv

DEFAULT_DOCDAO_API_URL = "https://docdao.pages.dev"
_LICENSE_KEY_RE = re.compile(r"^DDPF-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$")
_RETRYABLE_ENGINE_STATUS = frozenset({429, 502, 503, 504})


class LicenseError(RuntimeError):
    """Raised when license key is missing, invalid, revoked, device-capped, or unreachable."""


class RemoteLLMAuthError(LicenseError):
    """Raised immediately when customer's Gemini/OpenAI API key is rejected upstream (HTTP 422 LLM_AUTH_ERROR)."""


class RemoteBatchTruncatedError(LicenseError):
    """Raised when upstream LLM hits token limit so caller can split the batch in half."""


class RemoteRateLimitError(LicenseError):
    """Raised when upstream LLM rate limits persist after server/client retries."""


class RemoteEngineError(LicenseError):
    """Raised on upstream LLM or server engine errors."""


@dataclass(frozen=True)
class LicenseSession:
    """Verified Doc Dao license metadata returned by the remote server-engine session check."""

    engine_version: str
    mode: str
    key_masked: str
    buyer_contact: str
    devices_used: int
    max_devices: int


def get_device_identity() -> tuple[str, str]:
    """Build deterministic hashed machine fingerprint (no raw MAC sent) and short label."""
    seed = f"{socket.gethostname()}|{platform.system()}|{platform.machine()}|{uuid.getnode()}"
    device_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]
    label = f"{platform.system()}-{platform.machine()}"[:80]
    return device_id, label


def resolve_license_config(
    *,
    license_key: str | None = None,
    api_url: str | None = None,
    env_file: Path | str | None = None,
    require_key: bool = True,
) -> tuple[str, str]:
    """Resolve `(DOCDAO_LICENSE_KEY, DOCDAO_API_URL)` from CLI args, env, and `.env`."""
    load_dotenv(env_file)
    url = (api_url or os.environ.get("DOCDAO_API_URL") or DEFAULT_DOCDAO_API_URL).strip().rstrip("/")
    key = (license_key or os.environ.get("DOCDAO_LICENSE_KEY") or "").strip().upper()
    if require_key and not key:
        raise LicenseError(
            "Thiếu mã bản quyền DOCDAO_LICENSE_KEY. "
            "Chạy `.venv/bin/docdao-pdf buy --wait` để thanh toán 500k qua MoMo (0358495217) và nhận Key tự động, "
            "hoặc nạp Key đã có bằng `.venv/bin/docdao-pdf activate <DDPF-XXXX-XXXX-XXXX>`."
        )
    if key and not _LICENSE_KEY_RE.match(key):
        raise LicenseError(f"Mã DOCDAO_LICENSE_KEY không đúng định dạng DDPF-XXXX-XXXX-XXXX: {key!r}")
    return key, url


class LicenseClient:
    """Thread-safe REST client talking to Doc Dao Cloudflare Worker checkout & Server Translation/QA Engine."""

    def __init__(
        self,
        api_url: str = DEFAULT_DOCDAO_API_URL,
        *,
        timeout_sec: int = 150,
        session: requests.Session | None = None,
    ) -> None:
        self.api_url = api_url.strip().rstrip("/")
        self.timeout_sec = timeout_sec
        self._injected_session = session
        self._local = threading.local()
        self._usage_lock = threading.Lock()
        self._usage: dict[str, int] = {
            "api_calls": 0,
            "prompt_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }

    def _session(self) -> requests.Session:
        if self._injected_session is not None:
            return self._injected_session
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            self._local.session = sess
        return sess

    def get_usage(self) -> dict[str, int]:
        """Return cumulative upstream LLM calls and token counts reported by Doc Dao Server Engine."""
        with self._usage_lock:
            return dict(self._usage)

    def _record_usage(self, usage: Any) -> None:
        if not isinstance(usage, dict):
            return
        with self._usage_lock:
            self._usage["api_calls"] += max(0, int(usage.get("api_calls") or 0))
            self._usage["prompt_tokens"] += max(0, int(usage.get("prompt_tokens") or 0))
            self._usage["output_tokens"] += max(0, int(usage.get("output_tokens") or 0))
            self._usage["total_tokens"] += max(0, int(usage.get("total_tokens") or 0))

    def _request_json(self, method: str, path: str, *, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.api_url}{path}"
        try:
            resp = self._session().request(method, url, json=json_body, timeout=self.timeout_sec)
        except requests.RequestException as exc:
            raise LicenseError(f"Không kết nối được máy chủ bản quyền Đọc Dạo ({self.api_url}): {exc}") from exc
        try:
            data = resp.json()
        except ValueError as exc:
            raise LicenseError(f"Phản hồi máy chủ bản quyền không hợp lệ (HTTP {resp.status_code}).") from exc
        if not isinstance(data, dict):
            raise LicenseError("Dữ liệu bản quyền không hợp lệ.")
        if resp.status_code >= 400 or data.get("ok") is False:
            msg = str(data.get("message") or data.get("error") or f"HTTP {resp.status_code}")
            raise LicenseError(msg)
        return data

    def fetch_pricing(self) -> dict[str, Any]:
        """Fetch current price (500k VND), MoMo account info, and max devices."""
        return self._request_json("GET", "/api/pdf-license/pricing")

    def create_order(self, *, buyer_contact: str = "") -> dict[str, Any]:
        """Create a new 500k MoMo license order and notify Doc Dao Telegram admin."""
        return self._request_json("POST", "/api/pdf-license/orders", json_body={"buyerContact": buyer_contact})

    def confirm_transfer(self, order_code: int, payment_code: str) -> dict[str, Any]:
        """Notify Doc Dao Telegram admin that the buyer completed the 500k MoMo transfer."""
        return self._request_json(
            "POST",
            f"/api/pdf-license/orders/{order_code}/confirm",
            json_body={"paymentCode": payment_code},
        )

    def poll_order(self, order_code: int, payment_code: str) -> dict[str, Any]:
        """Check whether order has been approved and retrieve issued `licenseKey`."""
        return self._request_json("GET", f"/api/pdf-license/orders/{order_code}?paymentCode={payment_code}")

    def wait_for_activation(
        self,
        order_code: int,
        payment_code: str,
        *,
        timeout_sec: int = 600,
        poll_interval: float = 4.0,
    ) -> str:
        """Poll until order status becomes PAID and return the issued license key."""
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            res = self.poll_order(order_code, payment_code)
            status = str(res.get("status") or "").upper()
            if status == "PAID" and res.get("licenseKey"):
                return str(res["licenseKey"])
            if status == "CANCELLED":
                raise LicenseError("Đơn hàng đã bị hủy. Vui lòng tạo mã mới nếu cần.")
            time.sleep(poll_interval)
        raise LicenseError(
            f"Hết thời gian chờ ({timeout_sec}s) duyệt đơn #{order_code}. "
            f"Khi nhận được Key từ Đọc Dạo, chạy: `.venv/bin/docdao-pdf activate <KEY>`."
        )

    def open_session(self, license_key: str) -> LicenseSession:
        """Verify license key & 2-device cap against Doc Dao Server Engine."""
        key = license_key.strip().upper()
        if not _LICENSE_KEY_RE.match(key):
            raise ConfigError(f"Mã DOCDAO_LICENSE_KEY không đúng định dạng: {key!r}")
        dev_id, dev_label = get_device_identity()
        data = self._request_json(
            "POST",
            "/api/pdf-license/session",
            json_body={"licenseKey": key, "deviceId": dev_id, "deviceLabel": dev_label},
        )
        lic = data.get("license") or {}
        return LicenseSession(
            engine_version=str(data.get("engineVersion") or "unknown"),
            mode=str(data.get("mode") or "server-engine"),
            key_masked=str(lic.get("keyMasked") or ""),
            buyer_contact=str(lic.get("buyerContact") or ""),
            devices_used=int(lic.get("devicesUsed") or 1),
            max_devices=int(lic.get("maxDevices") or 2),
        )

    @staticmethod
    def _llm_payload(provider_cfg: ProviderConfig) -> dict[str, Any]:
        return {
            "provider": provider_cfg.provider,
            "apiKey": provider_cfg.api_key,
            "model": provider_cfg.model,
            "baseUrl": provider_cfg.base_url,
            "timeoutSec": provider_cfg.timeout_sec,
        }

    def _post_engine(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        url = f"{self.api_url}{path}"
        last_exc: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                resp = self._session().request("POST", url, json=payload, timeout=self.timeout_sec)
            except requests.RequestException as exc:
                last_exc = RemoteEngineError(f"Lỗi kết nối máy chủ Đọc Dạo ({self.api_url}): {exc}")
                if attempt < max_attempts:
                    time.sleep(min(20.0, (1.8 ** attempt) + random.uniform(0.1, 0.5)))
                    continue
                raise last_exc from exc

            try:
                data = resp.json()
            except ValueError as exc:
                last_exc = RemoteEngineError(f"Phản hồi máy chủ Đọc Dạo không phải JSON (HTTP {resp.status_code}).")
                if resp.status_code in _RETRYABLE_ENGINE_STATUS and attempt < max_attempts:
                    time.sleep(min(25.0, (2.0 ** attempt) + random.uniform(0.1, 0.6)))
                    continue
                raise last_exc from exc

            if not isinstance(data, dict):
                raise RemoteEngineError("Dữ liệu trả về từ máy chủ Đọc Dạo không hợp lệ.")

            if resp.status_code < 400 and data.get("ok") is not False:
                return data

            err_code = str(data.get("error") or "")
            msg = str(data.get("message") or err_code or f"HTTP {resp.status_code}")

            if resp.status_code in (401, 403):
                raise LicenseError(msg)
            if err_code == "LLM_AUTH_ERROR":
                raise RemoteLLMAuthError(msg)
            if err_code == "BATCH_TRUNCATED":
                raise RemoteBatchTruncatedError(msg)
            if resp.status_code == 429 or err_code == "LLM_RATE_LIMIT":
                last_exc = RemoteRateLimitError(msg)
                if attempt < max_attempts:
                    time.sleep(min(35.0, (2.4 ** attempt) + random.uniform(0.2, 1.0)))
                    continue
                raise last_exc
            if resp.status_code in _RETRYABLE_ENGINE_STATUS or err_code == "LLM_UPSTREAM_ERROR":
                last_exc = RemoteEngineError(msg)
                if attempt < max_attempts:
                    time.sleep(min(20.0, (1.6 ** attempt) + random.uniform(0.1, 0.5)))
                    continue
                raise last_exc
            raise RemoteEngineError(msg)

        raise last_exc or RemoteEngineError("Yêu cầu máy chủ Đọc Dạo thất bại.")

    def health_check_llm(self, license_key: str, provider_cfg: ProviderConfig) -> dict[str, Any]:
        """Verify customer's license AND upstream LLM API key via Doc Dao Server Engine."""
        key = license_key.strip().upper()
        if not _LICENSE_KEY_RE.match(key):
            raise ConfigError(f"Mã DOCDAO_LICENSE_KEY không đúng định dạng: {key!r}")
        dev_id, dev_label = get_device_identity()
        data = self._post_engine(
            "/api/pdf-license/health-llm",
            {
                "licenseKey": key,
                "deviceId": dev_id,
                "deviceLabel": dev_label,
                "llm": self._llm_payload(provider_cfg),
            },
            max_attempts=2,
        )
        self._record_usage(data.get("usage"))
        return data

    def extract_glossary(
        self,
        license_key: str,
        provider_cfg: ProviderConfig,
        *,
        filename: str,
        pdf_meta: dict[str, Any],
        toc_lines: list[str],
        sample_text: str,
        existing_terms: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Run proprietary Doc Dao glossary extraction on the licensed server."""
        key = license_key.strip().upper()
        if not _LICENSE_KEY_RE.match(key):
            raise ConfigError(f"Mã DOCDAO_LICENSE_KEY không đúng định dạng: {key!r}")
        dev_id, dev_label = get_device_identity()
        data = self._post_engine(
            "/api/pdf-license/glossary",
            {
                "licenseKey": key,
                "deviceId": dev_id,
                "deviceLabel": dev_label,
                "llm": self._llm_payload(provider_cfg),
                "filename": filename,
                "pdfMeta": pdf_meta,
                "tocLines": toc_lines[:40],
                "sampleText": sample_text[:5500],
                "existingTerms": dict(existing_terms or {}),
            },
        )
        self._record_usage(data.get("usage"))
        return dict(data.get("bookMeta") or {})

    def translate_batch(
        self,
        license_key: str,
        provider_cfg: ProviderConfig,
        *,
        items: list[str],
        context_before: list[str],
        context_after: list[str],
        book_meta: dict[str, Any],
        max_retries: int = 2,
        min_length_ratio: float = 0.35,
        max_length_ratio: float = 2.40,
    ) -> tuple[dict[str, str], list[dict[str, str]]]:
        """Translate and QA-verify one batch of segments on Doc Dao's licensed server."""
        key = license_key.strip().upper()
        if not _LICENSE_KEY_RE.match(key):
            raise ConfigError(f"Mã DOCDAO_LICENSE_KEY không đúng định dạng: {key!r}")
        dev_id, dev_label = get_device_identity()
        data = self._post_engine(
            "/api/pdf-license/translate-batch",
            {
                "licenseKey": key,
                "deviceId": dev_id,
                "deviceLabel": dev_label,
                "llm": self._llm_payload(provider_cfg),
                "items": [{"src": s} for s in items],
                "contextBefore": context_before[-2:],
                "contextAfter": context_after[:2],
                "bookMeta": book_meta,
                "maxRetries": max_retries,
                "minLengthRatio": min_length_ratio,
                "maxLengthRatio": max_length_ratio,
            },
        )
        self._record_usage(data.get("usage"))
        raw_trans = data.get("translations") or {}
        translations = {str(k): str(v) for k, v in raw_trans.items() if isinstance(v, str)}
        raw_fails = data.get("failures") or []
        failures = [
            {"src": str(f.get("src") or ""), "reason": str(f.get("reason") or "QA error")}
            for f in raw_fails
            if isinstance(f, dict) and f.get("src")
        ]
        return translations, failures
