from concurrent.futures import Future
import io
import json
from threading import Event
import time
from urllib.parse import parse_qs, urlparse
from urllib.request import Request
import wave

import numpy as np
import pytest

from valorant_translator import config, pipeline
from valorant_translator.audio.segmenter import SpeechChunk
from valorant_translator.models.cloud import (CloudASR, CloudClient, CloudTranslation,
                                              ready_engine_settings)
from valorant_translator.models.online import JsonRequest, OnlineError, RequestRejected
from valorant_translator.models.providers import default_model_manager
from valorant_translator.recognition.whisper import Recognition
from valorant_translator.ui.texts import tr


def online_settings():
    settings = config.Settings(
        cloud_url="http://localhost:8000", cloud_access_token="test-access-token",
        cloud_refresh_token="test-refresh-token",
    )
    assert settings.select_speed_mode("extreme")
    return settings


def test_preset_consent_and_legacy_config(monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", path)
    path.write_text('{"whisper_model":"medium","fast_mode":false}', encoding="utf-8")
    loaded = config.Settings.load()
    assert loaded.speed_mode == "balanced"
    assert loaded.whisper_model == "medium" and not loaded.fast_mode
    assert loaded.asr_provider == config.LOCAL_ASR
    assert loaded.select_speed_mode("balanced")
    assert (loaded.whisper_model, loaded.fast_mode) == ("medium", True)

    loaded.asr_correction = loaded.official_lines = loaded.game_terms = False
    assert loaded.select_speed_mode("precise")
    assert (loaded.whisper_model, loaded.fast_mode) == ("medium", False)
    assert loaded.asr_correction and loaded.official_lines and loaded.game_terms

    settings = online_settings()
    settings.save()
    assert config.Settings.load() == settings
    assert settings.cloud_access_token not in repr(settings)
    assert settings.cloud_refresh_token not in repr(settings)
    path.write_text('{"speed_mode":"extreme","asr_provider":"azure_speech",'
                    '"azure_speech_key":"old","whisper_model":"base"}', encoding="utf-8")
    recovered = config.Settings.load()
    assert recovered.speed_mode == "balanced"
    assert recovered.whisper_model == "base"
    assert recovered.asr_provider == config.LOCAL_ASR
    assert recovered.translation_model == config.LOCAL_TRANSLATION
    assert "azure_" not in path.read_text()

    settings.speed_mode = "balanced"
    manager = default_model_manager(lambda _: None, lambda _: None)
    with pytest.raises(ValueError, match="极速"):
        manager.create_asr(settings)
    with pytest.raises(ValueError, match="极速"):
        manager.create_translation(settings)


@pytest.mark.parametrize("model", ["tiny", "base"])
def test_model_choice_survives_each_preset_and_reload(model, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    settings = config.Settings.load()
    assert settings.whisper_model == "tiny"
    settings.whisper_model = model
    settings.asr_correction = settings.official_lines = settings.game_terms = False

    for mode in ("precise", "extreme", "balanced", "precise"):
        settings.select_speed_mode(mode)
        settings.save()
        settings = config.Settings.load()
        assert settings.whisper_model == model
        assert settings.speed_mode == mode
        if mode == "precise":
            assert settings.asr_provider == config.LOCAL_ASR
            assert settings.translation_model == config.LOCAL_TRANSLATION
            assert not settings.fast_mode
            assert settings.asr_correction and settings.official_lines and settings.game_terms


def test_cloud_entitlement_fallback_preserves_model_choice(monkeypatch):
    settings = online_settings()
    settings.whisper_model = "base"
    client = CloudClient(settings)
    monkeypatch.setattr(client, "entitlement", lambda **_: {"online_allowed": False})
    blocked = []
    local = ready_engine_settings(settings, client, blocked.append, lambda _: None)

    assert blocked == ["quota_exhausted"]
    assert (local.speed_mode, local.whisper_model) == ("balanced", "base")
    assert (settings.speed_mode, settings.whisper_model) == ("extreme", "base")


def test_cloud_contracts_and_token_refresh(monkeypatch):
    captured = []

    def reply(_client, request, **_kwargs):
        captured.append(request)
        path = urlparse(request.full_url).path
        if path == "/v1/auth/refresh":
            assert json.loads(request.data) == {"refresh_token": "test-refresh-token"}
            return {"access_token": "new-access", "refresh_token": "new-refresh"}
        if request.get_header("Authorization") == "Bearer test-access-token":
            raise RequestRejected(401)
        if path == "/v1/speech":
            language = parse_qs(urlparse(request.full_url).query)["language"][0]
            return {"text": "Reloading.", "language": "zh" if language == "zh" else "en"}
        return {"text": "我在换弹。"}

    monkeypatch.setattr(JsonRequest, "__call__", reply)
    settings = online_settings()
    saved = []
    client = CloudClient(settings, save_session=lambda: saved.append(settings.cloud_refresh_token))
    speech, translator = CloudASR(client), CloudTranslation(client)
    audio = np.array([0.0, 0.5, -0.5], dtype=np.float32)
    assert speech.transcribe(audio, "auto") == Recognition("Reloading.", "en", None)
    assert speech.transcribe_chinese_callout(audio).language == "zh"
    assert translator.translate("Reloading.", "en") == "我在换弹。"
    assert saved == ["new-refresh"]

    first, refresh, retry, chinese, translation = captured
    assert first.full_url == retry.full_url == "http://localhost:8000/v1/speech?language=auto&provider=domestic"
    assert chinese.full_url.endswith("?language=zh&provider=domestic")
    assert refresh.get_header("Authorization") is None
    assert translation.get_header("Authorization") == "Bearer new-access"
    assert json.loads(translation.data) == {"text": "Reloading.", "source": "en", "target": "zh",
                                            "provider": "domestic"}
    assert retry.get_header("Content-type") == "audio/wav"
    with wave.open(io.BytesIO(retry.data)) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) == (1, 2, 16000, 3)


def test_cloud_provider_choice_is_sent(monkeypatch, tmp_path):
    captured = []

    def reply(_client, request, **_kwargs):
        captured.append(request)
        if urlparse(request.full_url).path == "/v1/speech":
            return {"text": "Hello.", "language": "en"}
        return {"text": "你好。"}

    monkeypatch.setattr(JsonRequest, "__call__", reply)
    settings = online_settings()
    assert settings.online_provider == "domestic"
    settings.online_provider = "foreign"
    client = CloudClient(settings)
    assert CloudASR(client).transcribe(np.array([0.0, 0.5], dtype=np.float32), "auto") == Recognition(
        "Hello.", "en", None)
    assert CloudTranslation(client).translate("Hello.", "en", "zh") == "你好。"
    speech, translation = captured
    assert speech.full_url == "http://localhost:8000/v1/speech?language=auto&provider=foreign"
    assert json.loads(translation.data) == {"text": "Hello.", "source": "en", "target": "zh",
                                            "provider": "foreign"}
    settings.online_provider = "bogus"
    assert CloudClient(settings)._provider() == "domestic"
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    (tmp_path / "config.json").write_text('{"online_provider":"bogus"}', encoding="utf-8")
    assert config.Settings.load().online_provider == "domestic"


def test_deadline_returns_despite_blocking_reader_and_does_not_queue_another_request():
    client = JsonRequest(.05)
    release = Event()
    requests = []

    class Response(io.BytesIO):
        def read(self, *args):
            release.wait(3)
            return super().read(*args)

    class Opener:
        def open(self, request, *, timeout):
            requests.append((request, timeout))
            return Response(b"{}")

    client._opener = Opener()
    request = Request("https://example.invalid")
    try:
        start = time.monotonic()
        with pytest.raises(OnlineError, match="deadline exceeded"):
            client(request)
        assert time.monotonic() - start < .5
        with pytest.raises(OnlineError, match="previous request"):
            client(request)
        assert requests == [(request, .05)]
    finally:
        release.set()
        pending: Future = client._pending
        assert pending.result(timeout=1) == {}


def test_pipeline_delivers_online_and_same_utterance_local_fallback(monkeypatch, caplog):
    using_cloud = True
    auth_headers = []

    def reply(_client, request, **_kwargs):
        if request.full_url.endswith("/v1/entitlement"):
            return {"trial_remaining_ms": 5000, "subscribed": False, "online_allowed": True}
        auth_headers.append(request.get_header("Authorization"))
        if not using_cloud:
            raise OnlineError("deadline exceeded")
        if "/v1/speech" in request.full_url:
            return {"language": "en", "text": "Wait near the other garage until I reload."}
        return {"text": "在另一个车库附近等我换弹。"}

    class Capture:
        def __init__(self, *_):
            pass

        def start(self):
            pass

        def stop(self):
            pass

    class LocalASR:
        device = "cpu"

        def transcribe(self, _audio, _language):
            return Recognition("There is fresh smoke beside the garage door.", "en", .9)

    class LocalMT:
        device = "cpu"

        def translate(self, _text, _source, _target="zh"):
            return "车库门旁边有新烟。"

    monkeypatch.setattr(JsonRequest, "__call__", reply)
    monkeypatch.setattr(pipeline, "AudioCapture", Capture)
    settings = online_settings()
    client = CloudClient(settings)
    manager = default_model_manager(lambda _: LocalASR(), lambda _: LocalMT(), cloud_client=client)
    results, statuses, runtimes, modes = [], [], [], []
    done = Event()

    def received(result):
        results.append(result)
        done.set()

    worker = pipeline.Pipeline(settings, statuses.append, lambda _: None, received,
                               on_runtime=runtimes.append, models=manager, cloud_client=client, on_effective_mode=modes.append)
    worker.start()
    try:
        for using_cloud in (True, False):
            done.clear()
            now = time.monotonic()
            worker.enqueue(SpeechChunk(np.ones(8000, np.float32), now - .5, now))
            assert done.wait(3), statuses
        assert [item.chinese for item in results] == ["在另一个车库附近等我换弹。", "车库门旁边有新烟。"]
        assert results[0].confidence is None
        route = tr("engine.route_online")
        assert any(f"识别 {route} · 翻译 {route}" in item for item in runtimes)
        assert "识别 CPU · 翻译 CPU" in runtimes[-1]
        assert modes[-1] == "local_fallback"
        assert statuses.count(tr("engine.fallback_asr")) == 1
        assert statuses.count(tr("engine.fallback_translation")) == 0
        assert len(auth_headers) == 3
        assert not any(key in caplog.text + "".join(statuses) for key in auth_headers)
    finally:
        worker.stop()


@pytest.mark.parametrize("signed_in", [False, True])
def test_preflight_blocks_upload_and_uses_both_local_factories(monkeypatch, signed_in):
    class Capture:
        def __init__(self, *_):
            pass

        def start(self):
            pass

        def stop(self):
            pass

    class Local:
        device = "cpu"

    def reply(_client, request, **_kwargs):
        assert request.full_url.endswith("/v1/entitlement")
        return {"trial_remaining_ms": 0, "subscribed": False, "online_allowed": False}

    monkeypatch.setattr(JsonRequest, "__call__", reply)
    monkeypatch.setattr(pipeline, "AudioCapture", Capture)
    settings = online_settings()
    if not signed_in:
        settings.cloud_access_token = settings.cloud_refresh_token = ""
    blocked, modes = [], []
    created = Event()

    def local_translation(local_settings):
        assert local_settings.translation_model == config.LOCAL_TRANSLATION
        created.set()
        return Local()

    manager = default_model_manager(lambda _: Local(), local_translation)
    worker = pipeline.Pipeline(settings, lambda _: None, lambda _: None, lambda _: None,
                               models=manager, on_cloud_blocked=blocked.append, on_effective_mode=modes.append)
    worker.start()
    try:
        assert created.wait(2)
    finally:
        worker.stop()
    assert blocked == ["quota_exhausted" if signed_in else "unauthenticated"]
    assert modes == ["local_fallback"]


def test_stopped_cloud_client_does_not_send_audio_or_text(monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("an inactive session attempted an online request")

    monkeypatch.setattr(JsonRequest, "__call__", unexpected)
    client = CloudClient(online_settings())
    client.disable_online()
    with pytest.raises(OnlineError, match="unavailable"):
        client.transcribe(np.ones(1600, np.float32), "en")
    with pytest.raises(OnlineError, match="unavailable"):
        client.translate("Reload.", "en", "zh")


def test_saved_placeholder_migrates_without_reusing_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    assert config.Settings.load().cloud_url == "https://samefreq.cn"
    for base in ("https://cloud.samefreq.example", "https://cloud.samefreq.example/",
                 "https://custom.example", "http://localhost:8000"):
        settings = online_settings()
        settings.cloud_url = base
        settings.save()
        loaded = config.Settings.load()
        if base.startswith("https://cloud.samefreq.example"):
            assert loaded.cloud_url == "https://samefreq.cn"
            assert not loaded.cloud_access_token and not loaded.cloud_refresh_token
        else:
            assert loaded.cloud_url == base
            assert loaded.cloud_access_token == settings.cloud_access_token
            assert loaded.cloud_refresh_token == settings.cloud_refresh_token
        assert loaded.speed_mode == settings.speed_mode
        assert not loaded.tts_enabled
        loaded.save()
        assert config.Settings.load() == loaded


@pytest.mark.parametrize("base", ["http://samefreq.cn", "http://localhost.example",
                                  "http://localhost@samefreq.cn", "https://samefreq.cn?x=1"])
def test_invalid_cloud_origin_rejected_before_transport(base):
    from valorant_translator.models.cloud import CloudError

    client = CloudClient(config.Settings(cloud_url=base))
    with pytest.raises(CloudError, match="unavailable"):
        client._url("/auth/login")


def test_default_cloud_routes(monkeypatch):
    calls = []

    def send(_client, request, **kwargs):
        calls.append((request.get_method(), request.full_url))
        return next(responses)

    session = {"access_token": "test-access", "refresh_token": "test-refresh"}
    responses = iter((session, session, {"trial_remaining_ms": 18000000, "subscribed": False,
                                        "online_allowed": True}, [], {"text": "换弹。"},
                      {"text": "Reload.", "language": "en"}))
    monkeypatch.setattr(JsonRequest, "__call__", send)
    settings = config.Settings()
    assert settings.speed_mode == "balanced"
    client = CloudClient(settings)
    client.register("test@example.invalid", "fixture")
    client.login("test@example.invalid", "fixture")
    assert client.entitlement()["online_allowed"]
    assert client.plans() == []
    settings.select_speed_mode("extreme")
    assert CloudTranslation(client).translate("Reload.", "en") == "换弹。"
    assert CloudASR(client).transcribe(np.zeros(1600), "en").text == "Reload."
    assert calls == [
        ("POST", "https://samefreq.cn/v1/auth/register"),
        ("POST", "https://samefreq.cn/v1/auth/login"),
        ("GET", "https://samefreq.cn/v1/entitlement"),
        ("GET", "https://samefreq.cn/v1/plans"),
        ("POST", "https://samefreq.cn/v1/translate"),
        ("POST", "https://samefreq.cn/v1/speech?language=en&provider=domestic"),
    ]
