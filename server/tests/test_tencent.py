"""Tencent Cloud provider tests: TC3 signature, provider selection, ASR/TMT calls.

The TC3 canonical-request test reproduces the official worked example from
https://cloud.tencent.com/document/api/213/30654 byte for byte.
"""
from contextlib import contextmanager
from base64 import b64decode
from io import BytesIO
import hashlib
import hmac
import json
import secrets
import wave

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import httpx
import pytest

from server.app import create_app
from server.settings import Plan, Settings
from server.store import TRIAL_MS
from server.tencent import _canonical_request, tc3_authorization

EMAIL = "tester@example.invalid"
PASSWORD = "only-a-test-password"
PLAN = Plan("monthly", "Test fixture plan", 321)
TENCENT_ID = "AKIDEXAMPLETEST"
TENCENT_KEY = "SECRETEXAMPLETEST"
AZURE_KEY = "azure-test-key"


def _verify_tc3(request, secret_id, secret_key):
    """Recompute the TC3 signature from the request actually sent."""
    headers = request.headers
    auth = headers.get("Authorization", "")
    assert auth.startswith("TC3-HMAC-SHA256 Credential=")
    rest = auth[len("TC3-HMAC-SHA256 "):]
    parts = dict(item.split("=", 1) for item in rest.split(", "))
    credential = parts["Credential"]
    assert credential.startswith(secret_id + "/")
    scope = credential[len(secret_id) + 1:]
    date, service, _ = scope.split("/")
    assert parts["SignedHeaders"] == "content-type;host;x-tc-action"
    timestamp = headers["X-TC-Timestamp"]
    body = request.content
    hashed_payload = hashlib.sha256(body).hexdigest()
    canonical_headers = (
        f"content-type:{headers['Content-Type']}\n"
        f"host:{request.url.host}\n"
        f"x-tc-action:{headers['X-TC-Action'].lower()}\n"
    )
    canonical_request = ("POST\n/\n\n" + canonical_headers + "\n"
                         + parts["SignedHeaders"] + "\n" + hashed_payload)
    hashed_canonical = hashlib.sha256(canonical_request.encode()).hexdigest()
    string_to_sign = f"TC3-HMAC-SHA256\n{timestamp}\n{scope}\n{hashed_canonical}"
    secret_date = hmac.new(("TC3" + secret_key).encode(), date.encode(), hashlib.sha256).digest()
    secret_service = hmac.new(secret_date, service.encode(), hashlib.sha256).digest()
    secret_signing = hmac.new(secret_service, b"tc3_request", hashlib.sha256).digest()
    expected = hmac.new(secret_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()
    assert parts["Signature"] == expected


def test_tc3_canonical_request_matches_official_example():
    # Worked example from cloud.tencent.com/document/api/213/30654.
    payload = {"Limit": 1, "Filters": [{"Values": ["\u672a\u547d\u540d"], "Name": "instance-name"}]}
    body = json.dumps(payload).encode("utf-8")
    assert hashlib.sha256(body).hexdigest() == (
        "35e9c5b0e3ae67532d3c9f17ead6c90222632e5b1ff7f6e89887f1398934f064")
    canonical = _canonical_request("cvm.tencentcloudapi.com", "DescribeInstances",
                                   hashlib.sha256(body).hexdigest())
    assert hashlib.sha256(canonical.encode("utf-8")).hexdigest() == (
        "7019a55be8395899b900fb5564e4200d984910f34794a27cb3fb7d10ff6a1e84")


def test_tc3_authorization_header_shape():
    headers, body = tc3_authorization("AKIDEXAMPLE", "SECRETEXAMPLE", "tmt",
                                      "tmt.tencentcloudapi.com", "TextTranslate", "2018-03-21",
                                      {"SourceText": "hi", "Source": "en", "Target": "zh", "ProjectId": 0},
                                      "ap-guangzhou", timestamp=1700000000)
    assert headers["Authorization"].startswith(
        "TC3-HMAC-SHA256 Credential=AKIDEXAMPLE/2023-11-14/tmt/tc3_request, "
        "SignedHeaders=content-type;host;x-tc-action, Signature=")
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    assert headers["X-TC-Action"] == "TextTranslate"
    assert headers["X-TC-Version"] == "2018-03-21"
    assert headers["X-TC-Timestamp"] == "1700000000"
    assert headers["X-TC-Region"] == "ap-guangzhou"
    assert json.loads(body)["SourceText"] == "hi"


@pytest.fixture(scope="module")
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_settings(tmp_path, key, *, azure=True, tencent=True):
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
    public = key.public_key().public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    values = dict(
        JWT_SECRET=secrets.token_hex(32), PUBLIC_BASE_URL="https://payments.example.invalid",
        WECHAT_APP_ID="wx-test", WECHAT_MERCHANT_ID="merchant-test",
        WECHAT_MERCHANT_SERIAL="merchant-serial", WECHAT_MERCHANT_PRIVATE_KEY=private,
        WECHAT_API_V3_KEY=secrets.token_hex(16), WECHAT_PLATFORM_SERIAL="platform-serial",
        WECHAT_PLATFORM_PUBLIC_KEY=public, ALIPAY_APP_ID="ali-test", ALIPAY_SELLER_ID="seller-test",
        ALIPAY_APP_PRIVATE_KEY=private, ALIPAY_PUBLIC_KEY=public,
    )
    if azure:
        values.update(AZURE_SPEECH_KEY=AZURE_KEY, AZURE_SPEECH_RESOURCE="example",
                      AZURE_TRANSLATOR_KEY=AZURE_KEY, AZURE_TRANSLATOR_REGION="chinaeast2")
    return Settings(tmp_path / f"samefreq-{secrets.token_hex(4)}.sqlite3", values, {"monthly": PLAN},
                    tencent_secret_id=TENCENT_ID if tencent else "",
                    tencent_secret_key=TENCENT_KEY if tencent else "",
                    auth_per_minute=50, text_ms_per_character=1000)


def make_gateway():
    calls = []

    def reply(request):
        calls.append(request)
        host = request.url.host
        if host == "asr.tencentcloudapi.com":
            _verify_tc3(request, TENCENT_ID, TENCENT_KEY)
            assert request.headers["X-TC-Action"] == "SentenceRecognition"
            assert request.headers["X-TC-Version"] == "2019-06-14"
            assert "X-TC-Region" not in request.headers
            body = json.loads(request.content)
            assert body["SourceType"] == 1 and body["VoiceFormat"] == "wav"
            assert body["ProjectId"] == 0 and body["SubServiceType"] == 2
            assert b64decode(body["Data"])
            assert body["DataLen"] > 0
            engine = body["EngSerViceType"]
            text = {"16k_en": "Reloading.", "16k_zh": "正在换弹。",
                    "16k_zh-PY": "正在换弹。", "16k_ja": "リロード中。",
                    "16k_ko": "재장전 중."}.get(engine, "Test.")
            return httpx.Response(200, json={"Response": {"Result": text, "AudioDuration": 1500,
                                                         "RequestId": "tencent-test"}})
        if host == "tmt.tencentcloudapi.com":
            _verify_tc3(request, TENCENT_ID, TENCENT_KEY)
            assert request.headers["X-TC-Action"] == "TextTranslate"
            assert request.headers["X-TC-Version"] == "2018-03-21"
            assert request.headers["X-TC-Region"] == "ap-guangzhou"
            body = json.loads(request.content)
            assert body["ProjectId"] == 0
            return httpx.Response(200, json={"Response": {"TargetText": "换弹。", "Source": "en",
                                                         "Target": "zh", "RequestId": "tencent-test"}})
        if host == "example.cognitiveservices.azure.cn":
            assert request.headers["Ocp-Apim-Subscription-Key"] == AZURE_KEY
            return httpx.Response(200, json={"phrases": [{"text": "Reloading.", "locale": "en-US"}]})
        if host == "api.translator.azure.cn":
            assert request.headers["Ocp-Apim-Subscription-Key"] == AZURE_KEY
            return httpx.Response(200, json=[{"translations": [{"text": "换弹。"}]}])
        raise AssertionError(f"Unexpected upstream host {host}")

    return httpx.MockTransport(reply), calls


@contextmanager
def running_client(tmp_path, key, *, azure=True, tencent=True):
    cfg = make_settings(tmp_path, key, azure=azure, tencent=tencent)
    transport, calls = make_gateway()
    with TestClient(create_app(cfg, transport=transport)) as http:
        yield http, cfg, calls


def register(http):
    res = http.post("/v1/auth/register", json={"email": EMAIL, "password": PASSWORD})
    assert res.status_code == 201, res.text
    return res.json()


def auth_headers(tokens):
    return {"Authorization": "Bearer " + tokens["access_token"]}


def wav(frames=1600):
    output = BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\0\0" * frames)
    return output.getvalue()


def speech(http, auth, language="auto", provider=None):
    url = f"/v1/speech?language={language}"
    if provider is not None:
        url += f"&provider={provider}"
    return http.post(url, content=wav(), headers=dict(auth, **{"Content-Type": "audio/wav"}))


def translate(http, auth, provider=None):
    body = {"text": "reload", "source": "en", "target": "zh"}
    if provider is not None:
        body["provider"] = provider
    return http.post("/v1/translate", headers=auth, json=body)


def entitlement(http, auth):
    res = http.get("/v1/entitlement", headers=auth)
    assert res.status_code == 200
    return res.json()


def test_domestic_uses_tencent_foreign_uses_azure(tmp_path, key):
    with running_client(tmp_path, key, azure=True, tencent=True) as (http, cfg, calls):
        auth = auth_headers(register(http))
        res = speech(http, auth, "en")
        assert res.json() == {"text": "Reloading.", "language": "en"}
        assert "tencent" not in res.text and "azure" not in res.text.lower()
        res = translate(http, auth)
        assert res.json() == {"text": "换弹。"}
        assert "tencent" not in res.text and "azure" not in res.text.lower()
        assert {c.url.host for c in calls} == {"asr.tencentcloudapi.com", "tmt.tencentcloudapi.com"}
        calls.clear()
        res = speech(http, auth, "en", provider="foreign")
        assert res.json() == {"text": "Reloading.", "language": "en"}
        res = translate(http, auth, provider="foreign")
        assert res.json() == {"text": "换弹。"}
        assert {c.url.host for c in calls} == {"example.cognitiveservices.azure.cn",
                                               "api.translator.azure.cn"}


def test_auto_language_detected_from_script(tmp_path, key):
    with running_client(tmp_path, key, azure=True, tencent=True) as (http, cfg, calls):
        auth = auth_headers(register(http))
        res = speech(http, auth, "auto")
        assert res.json() == {"text": "正在换弹。", "language": "zh"}
        res = speech(http, auth, "ja")
        assert res.json() == {"text": "リロード中。", "language": "ja"}
        res = speech(http, auth, "ko")
        assert res.json() == {"text": "재장전 중.", "language": "ko"}


def test_fallback_to_configured_provider(tmp_path, key):
    # Only Azure configured: the domestic default still works through Azure.
    with running_client(tmp_path, key, azure=True, tencent=False) as (http, cfg, calls):
        auth = auth_headers(register(http))
        assert speech(http, auth, "en").json() == {"text": "Reloading.", "language": "en"}
        assert translate(http, auth).json() == {"text": "换弹。"}
        assert {c.url.host for c in calls} == {"example.cognitiveservices.azure.cn",
                                               "api.translator.azure.cn"}
    # Only Tencent configured: an explicit foreign request falls back to Tencent.
    with running_client(tmp_path, key, azure=False, tencent=True) as (http, cfg, calls):
        auth = auth_headers(register(http))
        assert speech(http, auth, "en", provider="foreign").json() == {"text": "Reloading.", "language": "en"}
        assert translate(http, auth, provider="foreign").json() == {"text": "换弹。"}
        assert {c.url.host for c in calls} == {"asr.tencentcloudapi.com", "tmt.tencentcloudapi.com"}


def test_tamil_falls_back_to_azure(tmp_path, key):
    with running_client(tmp_path, key, azure=True, tencent=True) as (http, cfg, calls):
        auth = auth_headers(register(http))
        res = speech(http, auth, "ta")
        assert res.json() == {"text": "Reloading.", "language": "ta"}
        assert {c.url.host for c in calls} == {"example.cognitiveservices.azure.cn"}


def test_no_provider_returns_unavailable_without_charging(tmp_path, key):
    with running_client(tmp_path, key, azure=False, tencent=False) as (http, cfg, calls):
        auth = auth_headers(register(http))
        assert entitlement(http, auth)["trial_remaining_ms"] == TRIAL_MS
        res = speech(http, auth, "en")
        assert res.status_code == 503 and res.json() == {"code": "unavailable"}
        res = translate(http, auth)
        assert res.status_code == 503 and res.json() == {"code": "unavailable"}
        assert calls == []
        assert entitlement(http, auth)["trial_remaining_ms"] == TRIAL_MS


def test_invalid_provider_rejected(tmp_path, key):
    with running_client(tmp_path, key, azure=True, tencent=True) as (http, cfg, calls):
        auth = auth_headers(register(http))
        assert speech(http, auth, "en", provider="azure").status_code == 422
        assert translate(http, auth, provider="tencent").status_code == 422


def test_settings_rejects_partial_provider_keys(monkeypatch, tmp_path, key):
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
    public = key.public_key().public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    base = dict(
        JWT_SECRET=secrets.token_hex(32), PUBLIC_BASE_URL="https://payments.example.invalid",
        WECHAT_APP_ID="wx-test", WECHAT_MERCHANT_ID="merchant-test",
        WECHAT_MERCHANT_SERIAL="merchant-serial", WECHAT_MERCHANT_PRIVATE_KEY=private,
        WECHAT_API_V3_KEY=secrets.token_hex(16), WECHAT_PLATFORM_SERIAL="platform-serial",
        WECHAT_PLATFORM_PUBLIC_KEY=public, ALIPAY_APP_ID="ali-test", ALIPAY_SELLER_ID="seller-test",
        ALIPAY_APP_PRIVATE_KEY=private, ALIPAY_PUBLIC_KEY=public,
    )
    for name, value in base.items():
        monkeypatch.setenv(name, value)
    cfg = Settings.from_env()
    assert not cfg.azure_configured and not cfg.tencent_configured
    monkeypatch.setenv("TENCENT_SECRET_ID", "x")
    with pytest.raises(ValueError, match="TENCENT_SECRET_ID"):
        Settings.from_env()
    monkeypatch.delenv("TENCENT_SECRET_ID")
    monkeypatch.setenv("AZURE_SPEECH_KEY", "x")
    with pytest.raises(ValueError, match="Azure"):
        Settings.from_env()
    monkeypatch.delenv("AZURE_SPEECH_KEY")
    monkeypatch.setenv("TENCENT_SECRET_ID", "x")
    monkeypatch.setenv("TENCENT_SECRET_KEY", "y")
    cfg = Settings.from_env()
    assert cfg.tencent_configured and not cfg.azure_configured
