"""Tencent Cloud adapters. Tencent credentials and raw upstream errors stay on the VM.

Domestic provider: ASR via SentenceRecognition (one-sentence recognition, fits the
short voice segments the client sends) and translation via TMT TextTranslate.
Authentication is TC3-HMAC-SHA256, implemented here with the standard library so
no extra dependency is needed. Endpoint, action and version values follow the
official Tencent Cloud docs:
- ASR: https://cloud.tencent.com/document/api/1093/35646
- TMT: https://cloud.tencent.com/document/api/551/15619
- TC3 signature: https://cloud.tencent.com/document/api/213/30654
"""
from base64 import b64encode
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import time

import httpx

from .azure import SPEECH_LOCALES, UpstreamError

LOG = logging.getLogger(__name__)

ASR_SERVICE = "asr"
ASR_HOST = "asr.tencentcloudapi.com"
ASR_VERSION = "2019-06-14"
TMT_SERVICE = "tmt"
TMT_HOST = "tmt.tencentcloudapi.com"
TMT_VERSION = "2018-03-21"
CONTENT_TYPE = "application/json; charset=utf-8"

# SentenceRecognition engines, one per app language code. There is no
# cross-language auto-detect engine, so "auto" uses 16k_zh-PY (Chinese +
# English + Cantonese) and the result script is used to report a language.
ASR_ENGINES = {
    "zh": "16k_zh", "en": "16k_en", "ja": "16k_ja", "ko": "16k_ko",
    "vi": "16k_vi", "ms": "16k_ms", "id": "16k_id", "tl": "16k_fil",
    "th": "16k_th", "hi": "16k_hi",
}
AUTO_ENGINE = "16k_zh-PY"
# TMT language codes differ from app codes only for Filipino.
TMT_LANGUAGES = {"tl": "fil"}
# SentenceRecognition accepts at most 3 MB of base64 audio.
MAX_ASR_BASE64_BYTES = 3 * 1024 * 1024


def _hmac(key, msg):
    return hmac.new(key, msg, hashlib.sha256).digest()


def _canonical_request(host, action, hashed_payload):
    """Canonical request string, exactly as the TC3 doc defines it."""
    canonical_headers = (
        f"content-type:{CONTENT_TYPE}\n"
        f"host:{host}\n"
        f"x-tc-action:{action.lower()}\n"
    )
    return (
        "POST\n/\n\n"
        + canonical_headers
        + "\n"
        + "content-type;host;x-tc-action"
        + "\n"
        + hashed_payload
    )


def tc3_authorization(secret_id, secret_key, service, host, action, version,
                      payload, region=None, timestamp=None):
    """Build the TC3-HMAC-SHA256 Authorization header and the headers to send.

    Returns (headers, body_bytes). The body bytes are exactly the payload that
    was signed, so callers must send them unchanged.
    """
    timestamp = int(time.time()) if timestamp is None else timestamp
    date = datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d")
    # Default json.dumps (ensure_ascii=True) reproduces the official worked
    # example byte for byte; the escaped form is valid JSON and parses the same.
    body = json.dumps(payload).encode("utf-8")
    hashed_payload = hashlib.sha256(body).hexdigest()
    canonical_request = _canonical_request(host, action, hashed_payload)
    credential_scope = f"{date}/{service}/tc3_request"
    hashed_canonical = hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
    string_to_sign = f"TC3-HMAC-SHA256\n{timestamp}\n{credential_scope}\n{hashed_canonical}"
    secret_date = _hmac(("TC3" + secret_key).encode("utf-8"), date.encode("utf-8"))
    secret_service = _hmac(secret_date, service.encode("utf-8"))
    secret_signing = _hmac(secret_service, b"tc3_request")
    signature = hmac.new(secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    authorization = (
        f"TC3-HMAC-SHA256 Credential={secret_id}/{credential_scope}, "
        f"SignedHeaders=content-type;host;x-tc-action, Signature={signature}"
    )
    headers = {
        "Authorization": authorization,
        "Content-Type": CONTENT_TYPE,
        "Host": host,
        "X-TC-Action": action,
        "X-TC-Timestamp": str(timestamp),
        "X-TC-Version": version,
    }
    if region:
        headers["X-TC-Region"] = region
    return headers, body


def _detect_language(text):
    """Best-effort script detection for auto-detected speech."""
    kana = hangul = cjk = False
    for char in text:
        point = ord(char)
        if 0x3040 <= point <= 0x30FF:
            kana = True
        elif 0xAC00 <= point <= 0xD7A3:
            hangul = True
        elif 0x4E00 <= point <= 0x9FFF:
            cjk = True
    if kana:
        return "ja"
    if hangul:
        return "ko"
    if cjk:
        return "zh"
    return "en"


class Tencent:
    """Tencent Cloud ASR (SentenceRecognition) + TMT translation."""

    asr_languages = frozenset(ASR_ENGINES) | {"auto"}

    def __init__(self, settings, client):
        self.client = client
        self.timeout = settings.upstream_timeout
        self.secret_id = settings.tencent_secret_id
        self.secret_key = settings.tencent_secret_key
        self.region = settings.tencent_region

    async def _post(self, stage, service, host, action, version, payload, region):
        headers, body = tc3_authorization(
            self.secret_id, self.secret_key, service, host, action, version, payload, region)
        try:
            response = await self.client.post(f"https://{host}/", headers=headers,
                                              content=body, timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            LOG.warning("Tencent %s failed with HTTP %s", stage, exc.response.status_code)
            raise UpstreamError from None
        except (httpx.RequestError, ValueError):
            LOG.warning("Tencent %s request failed", stage)
            raise UpstreamError from None
        try:
            inner = data["Response"]
        except (KeyError, AttributeError, TypeError):
            raise UpstreamError from None
        if not isinstance(inner, dict) or "Error" in inner:
            if isinstance(inner, dict):
                LOG.warning("Tencent %s failed with %s", stage, inner["Error"].get("Code"))
            raise UpstreamError
        return inner

    async def transcribe(self, audio, language):
        engine = ASR_ENGINES.get(language) if language != "auto" else AUTO_ENGINE
        if engine is None:
            raise UpstreamError
        encoded = b64encode(audio).decode("ascii")
        if len(encoded) > MAX_ASR_BASE64_BYTES:
            LOG.warning("Tencent speech audio exceeds the 3 MB limit")
            raise UpstreamError
        payload = {
            "SubServiceType": 2,
            "ProjectId": 0,
            "EngSerViceType": engine,
            "VoiceFormat": "wav",
            "SourceType": 1,
            "Data": encoded,
            "DataLen": len(audio),
        }
        result = await self._post("speech", ASR_SERVICE, ASR_HOST, "SentenceRecognition",
                                  ASR_VERSION, payload, None)
        text = (result.get("Result") or "").strip()
        code = language if language != "auto" else (_detect_language(text) if text else "en")
        return {"text": text if any(c.isalnum() for c in text) else "", "language": code}

    async def translate(self, text, source, target):
        payload = {
            "SourceText": text,
            "Source": TMT_LANGUAGES.get(source, source),
            "Target": TMT_LANGUAGES.get(target, target),
            "ProjectId": 0,
        }
        result = await self._post("translation", TMT_SERVICE, TMT_HOST, "TextTranslate",
                                  TMT_VERSION, payload, self.region)
        translated = (result.get("TargetText") or "").strip()
        if translated:
            return {"text": translated}
        raise UpstreamError
