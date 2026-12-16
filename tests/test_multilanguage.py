"""0.4.0 multi-language: pair glossaries, target language, UI language.

No torch, no PySide6, no network in this file. The pipeline tests use the
same scripted ASR/MT pattern as test_b7_architecture.py; every mock MT
reply is labelled ``[MOCK-MT]`` — it only proves routing, never real
translation quality. Real ja→zh / ko→zh quality still needs a manual
check on a Windows machine with the models installed.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pytest
from opencc import OpenCC

from valorant_translator import pipeline
from valorant_translator.audio.segmenter import SpeechChunk
from valorant_translator.config import Settings
from valorant_translator.languages import DEFAULT_LANGUAGES
from valorant_translator.models.cloud import CloudASR, CloudTranslation
from valorant_translator.models.providers import ModelManager
from valorant_translator.recognition.whisper import Recognition
from valorant_translator.translation.enhancement import GameEnhancer
from valorant_translator.translation.game_catalog import GameCatalog
from valorant_translator.translation.glossary import (
    Glossary,
    _PAIR_CACHE,
    clear_pair_glossary_cache,
    pair_glossary,
)
from valorant_translator.translation.m2m import LocalM2M
from valorant_translator.ui import texts

I18N_DIR = Path(__file__).parent.parent / "assets" / "i18n"


def test_pair_glossaries_load_lazily_and_only_the_requested_pair():
    clear_pair_glossary_cache()
    try:
        assert not _PAIR_CACHE
        ja = pair_glossary("ja", "zh")
        assert ja is not None and ja.pair == ("ja", "zh")
        assert ("ja", "zh") in _PAIR_CACHE
        assert ("ko", "zh") not in _PAIR_CACHE
        assert pair_glossary("ja", "zh") is ja
        assert pair_glossary("ms", "zh") is None
        assert pair_glossary("de", "zh") is None
    finally:
        clear_pair_glossary_cache()


def test_pair_glossaries_have_enough_real_terms():
    for source in ("ja", "ko"):
        data = pair_glossary(source, "zh").data
        total = (len(data["exact_phrases"]) + len(data.get("target_replacements", {}))
                 + len(data.get("rules", [])))
        assert total >= 80, f"{source}→zh has only {total} terms"


def test_pair_glossaries_do_not_appear_as_games():
    names = GameCatalog().names()
    assert "ja_zh" not in names and "ko_zh" not in names


def test_pair_glossaries_are_isolated():
    ja = pair_glossary("ja", "zh")
    ko = pair_glossary("ko", "zh")
    en = Glossary()
    assert ja.callout_pair("ラッシュA") == "快攻 A。"
    assert ko.callout_pair("ラッシュA") is None
    assert ja.callout_pair("러쉬A") is None
    assert ko.callout_pair("러쉬A") == "快攻 A。"
    assert en.callout("ラッシュA") is None
    assert ja.callout_pair("rotate B") is None
    assert ko.callout_pair("rotate B") is None
    assert en.callout("rotate B") == "转点去 B。"
    assert pair_glossary("en", "zh") is None


@pytest.mark.parametrize("spoken,expected", [
    ("ラッシュA", "快攻 A。"),
    ("ジェット", "捷风。"),
    ("ヴァンダル", "狂徒。"),
    ("Aメイン", "A 大。"),
    ("ミッド", "中路。"),
    ("Aメインに2人", "A 大两个。"),
    ("Aに2人います", "A 点两个。"),
    ("ミッドに1人", "中路一个。"),
    ("Bメインに3人", "B 大三个。"),
    ("スパイク設置した", "下包了。"),
    ("ウルトある", "我有大招。"),
])
def test_callout_pair_japanese(spoken, expected):
    assert pair_glossary("ja", "zh").callout_pair(spoken) == expected


@pytest.mark.parametrize("spoken,expected", [
    ("러쉬A", "快攻 A。"),
    ("제트", "捷风。"),
    ("밴달", "狂徒。"),
    ("A메인", "A 大。"),
    ("미드", "中路。"),
    ("A메인에 2명", "A 大两个。"),
    ("A에 2명 있어", "A 点两个。"),
    ("미드에 1명", "中路一个。"),
    ("B메인에 3명", "B 大三个。"),
    ("스파이크 설치했어", "下包了。"),
    ("궁 있어", "我有大招。"),
])
def test_callout_pair_korean(spoken, expected):
    assert pair_glossary("ko", "zh").callout_pair(spoken) == expected


def test_postprocess_pair_fixes_leftover_terms():
    ja = pair_glossary("ja", "zh")
    assert ja.postprocess_pair("ヴァンダルで敵を倒した", "ヴァンダルで敵を倒した") == "狂徒で敵を倒した"
    # Longest first: オペレーター must not become 冥驹レーター via its prefix オペ.
    assert ja.postprocess_pair("オペレーターを持っている", "") == "冥驹を持っている"
    ko = pair_glossary("ko", "zh")
    assert ko.postprocess_pair("밴달로 적을 처치했어", "") == "狂徒로 적을 처치했어"
    assert ko.postprocess_pair("오퍼레이터를 들고 있어", "") == "冥驹를 들고 있어"


def test_enhancer_dispatches_to_pair_glossary_and_en_zh_is_untouched():
    settings = Settings()
    ja_engine = GameEnhancer("valorant", pair_glossary("ja", "zh"))
    assert ja_engine.match("ラッシュA", "ja", "zh", settings, filter_speech=False).translation == "快攻 A。"
    match = ja_engine.match("ジェット", "ja", "zh", settings, filter_speech=False)
    assert match.translation == "捷风。"
    assert match.rules.startswith("pair_callout:")
    ko_engine = GameEnhancer("valorant", pair_glossary("ko", "zh"))
    assert ko_engine.match("러쉬A", "ko", "zh", settings, filter_speech=False).translation == "快攻 A。"
    en_engine = GameEnhancer("valorant", Glossary())
    assert en_engine.match("rotate B", "en", "zh", settings, filter_speech=False).translation == "转点去 B。"
    assert en_engine.match("ラッシュA", "ja", "zh", settings, filter_speech=False).translation is None


def _run_pipeline(monkeypatch, settings, script):
    """Run the live pipeline with scripted ASR; MT replies are mock strings."""
    calls = []
    queue = list(script)

    class ASR:
        device = "cpu"

        def transcribe(self, audio, language):
            text, lang = queue.pop(0)
            calls.append(("asr", lang))
            return Recognition(text, lang, .99)

    class MT:
        device = "cpu"

        def translate(self, text, source, target="zh"):
            calls.append(("mt", text, source, target))
            return "[MOCK-MT] 模拟翻译"

    class Capture:
        def __init__(self, *_):
            pass

        def start(self):
            pass

        def stop(self):
            pass

    monkeypatch.setattr(pipeline, "AudioCapture", Capture)
    models = ModelManager()
    models.register_asr("test_asr", lambda _: ASR())
    models.register_translation("test_mt", lambda _: MT())
    results = []
    worker = pipeline.Pipeline(settings, lambda _: None, lambda _: None, results.append,
                               models=models)
    worker.start()
    try:
        for _ in script:
            now = time.monotonic()
            worker.enqueue(SpeechChunk(np.ones(8000, np.float32), now - .5, now))
        deadline = time.monotonic() + 3
        while len(results) < len(script) and time.monotonic() < deadline:
            time.sleep(.01)
        return results, calls
    finally:
        worker.stop()


def test_pipeline_routes_japanese_through_the_pair_glossary(monkeypatch):
    settings = Settings(language="auto", target_language="zh", asr_provider="test_asr",
                        translation_model="test_mt", game="valorant", max_task_age=10)
    results, calls = _run_pipeline(monkeypatch, settings, [
        ("ラッシュA", "ja"), ("ミッドに敵がいる", "ja"),
    ])
    assert [item.chinese for item in results] == ["快攻 A。", "[MOCK-MT] 模拟翻译"]
    assert all(item.target_language == "zh" for item in results)
    # The exact phrase never reaches the model; the free sentence does,
    # with the right source and target.
    assert ("mt", "ラッシュA", "ja", "zh") not in calls
    assert ("mt", "ミッドに敵がいる", "ja", "zh") in calls


def test_pipeline_routes_korean_through_the_pair_glossary(monkeypatch):
    settings = Settings(language="auto", target_language="zh", asr_provider="test_asr",
                        translation_model="test_mt", game="valorant", max_task_age=10)
    results, calls = _run_pipeline(monkeypatch, settings, [("러쉬A", "ko")])
    assert [item.chinese for item in results] == ["快攻 A。"]
    assert ("mt", "러쉬A", "ko", "zh") not in calls


def test_pipeline_unsupported_pair_falls_back_to_bare_model(monkeypatch):
    settings = Settings(language="auto", target_language="zh", asr_provider="test_asr",
                        translation_model="test_mt", game="valorant", max_task_age=10)
    results, calls = _run_pipeline(monkeypatch, settings, [("rush A", "ms")])
    assert [item.chinese for item in results] == ["[MOCK-MT] 模拟翻译"]
    assert ("mt", "rush A", "ms", "zh") in calls


def test_pipeline_same_language_returns_source_without_the_model(monkeypatch):
    settings = Settings(language="auto", target_language="ja", asr_provider="test_asr",
                        translation_model="test_mt", game="valorant", max_task_age=10)
    results, calls = _run_pipeline(monkeypatch, settings, [("ラッシュA", "ja")])
    assert [item.chinese for item in results] == ["ラッシュA"]
    assert not [call for call in calls if call[0] == "mt"]


def test_target_language_and_model_survive_speed_mode_and_reload(tmp_path, monkeypatch):
    from valorant_translator import config

    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    settings = Settings(target_language="en", whisper_model="base", ui_language="en")
    settings.save()
    reloaded = Settings.load()
    assert reloaded.target_language == "en"
    assert reloaded.ui_language == "en"
    assert reloaded.whisper_model == "base"
    assert settings.select_speed_mode("precise")
    assert settings.target_language == "en"
    assert settings.whisper_model == "base"


def test_same_language_returns_source_without_the_model():
    translator = LocalM2M.__new__(LocalM2M)
    translator.converter = OpenCC("t2s")
    # No tokenizer/model attributes: the same-language branch must return
    # before touching them.
    assert translator.translate("ラッシュA", "ja", "ja") == "ラッシュA"
    assert translator.translate("去B點集合", "zh", "zh") == "去B点集合"


def test_ui_language_switches_copy_and_english_covers_every_key():
    zh = json.loads((I18N_DIR / "zh_CN.json").read_text(encoding="utf-8"))
    en = json.loads((I18N_DIR / "en.json").read_text(encoding="utf-8"))
    missing = sorted(set(zh) - set(en))
    assert not missing, f"en.json is missing keys: {missing[:10]}"
    try:
        assert texts.set_language("en") == "en"
        assert texts.tr("app.0001") == "同频 SameFreq"
        assert texts.tr("app.target_language") == "Subtitle language"
        assert texts.tr("app.ui_language") == "Interface language"
    finally:
        texts.set_language("zh")
    assert texts.tr("app.0001") == "同频 SameFreq"


def test_cloud_passes_language_and_target_through():
    class FakeCloudClient:
        def __init__(self):
            self.calls = []

        def translate(self, text, source, target):
            self.calls.append(("translate", text, source, target))
            return {"text": "[MOCK-CLOUD] 模拟翻译"}

        def transcribe(self, audio, language):
            self.calls.append(("transcribe", language))
            return {"text": "ラッシュA", "language": language}

    client = FakeCloudClient()
    translation = CloudTranslation(client)
    assert translation.translate("ラッシュA", "ja", "zh") == "[MOCK-CLOUD] 模拟翻译"
    assert ("translate", "ラッシュA", "ja", "zh") in client.calls
    asr = CloudASR(client)
    result = asr.transcribe(b"\x00\x00", "ko")
    assert (result.text, result.language) == ("ラッシュA", "ko")
    assert ("transcribe", "ko") in client.calls


def test_no_german_french_spanish_support():
    for code in ("de", "fr", "es"):
        assert code not in DEFAULT_LANGUAGES.names()
        assert code not in DEFAULT_LANGUAGES.translation_names()
        assert pair_glossary(code, "zh") is None
