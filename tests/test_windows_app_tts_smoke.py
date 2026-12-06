"""Exercise the application's broadcast queue with the real Windows driver."""

import queue
import sys
import threading
import wave
from types import SimpleNamespace

import pytest

from valorant_translator.audio.tts import TTSBroadcast


@pytest.mark.skipif(sys.platform != "win32", reason="requires the Windows pyttsx3 driver")
def test_live_translation_drains_real_sapi_queue_after_disabling(tmp_path, monkeypatch, capsys):
    import pyttsx3
    from comtypes.client import CreateObject

    from valorant_translator.ui.app import MainWindow

    output = tmp_path / "broadcast.wav"
    events = queue.Queue()
    release_queue = threading.Event()
    init = pyttsx3.init

    def route_driver_to_file(driver_name):
        assert driver_name == "sapi5"
        engine = init(driver_name)
        stream = CreateObject("SAPI.SpFileStream")
        stream.Format.Type = 22  # SAFT22kHz16BitMono
        stream.Open(str(output), 3, True)
        engine.proxy._driver._tts.AudioOutputStream = stream

        say = engine.say
        end_loop = engine.endLoop

        def label_utterance(text):
            say(text, name=text)

        def finish_file():
            try:
                end_loop()
            finally:
                engine.say = say
                engine.endLoop = end_loop
                stream.Close()

        # Keep the real say and event pump. Add correlation labels and direct
        # this driver's output to a file instead of the default audio device.
        engine.say = label_utterance
        engine.endLoop = finish_file
        engine.connect("finished-utterance", lambda name, completed: events.put(("finished", (name, completed))))
        engine.connect("error", lambda name, exception: events.put(("error", (name, repr(exception)))))
        return engine

    monkeypatch.setattr(pyttsx3, "init", route_driver_to_file)

    def on_voices(voices):
        events.put(("voices", voices))
        if voices and not release_queue.wait(20):
            raise TimeoutError("Timed out waiting to enqueue the test translations")

    def next_event(kind):
        try:
            actual, payload = events.get(timeout=15)
        except queue.Empty:
            pytest.fail(f"Timed out waiting for SAPI5 event {kind!r}; see worker logs")
        assert actual == kind, (actual, payload)
        return payload

    broadcast = TTSBroadcast(on_voices)
    token = object()
    settings = SimpleNamespace(tts_enabled=True, tts_voice_id="", tts_rate=175, tts_volume=50)
    # Exercise the real live-result handler while leaving visual updates out.
    window = SimpleNamespace(
        _trace_token=token, _tts=broadcast, settings=settings,
        _result=lambda _: None, _live_caption_timer=SimpleNamespace(start=lambda _: None),
        _refresh_live_status=lambda: None,
    )

    def deliver(text, language):
        result = SimpleNamespace(chinese=text, target_language=language)
        MainWindow._receive_live_result(window, token, result)

    broadcast.start()
    try:
        voices = next_event("voices")
        assert voices, "Application could not enumerate SAPI5 voices; see worker logs"
        chinese = [voice for voice in voices if any(
            locale.replace("_", "-").lower().split("-")[0] == "zh" for locale in voice.languages
        )]
        language = "zh" if chinese else "en"
        sentences = ("第一句播报测试。", "第二句来自应用队列。") if chinese else (
            "The first translation is ready.", "This is the second queued translation.",
        )
        with capsys.disabled():
            print("Application SAPI5 Chinese voices:", [voice.name for voice in chinese] or "none")
            print(f"Application SAPI5 test language: {language}")
        for sentence in sentences:
            deliver(sentence, language)
        settings.tts_enabled = False
        deliver("This translation arrived after disabling speech.", language)
        assert broadcast._jobs.qsize() == len(sentences)
        release_queue.set()
        completed = [next_event("finished") for _ in sentences]
        assert completed == [(sentence, True) for sentence in sentences]
    finally:
        release_queue.set()
        broadcast.close()

    assert not broadcast._thread.is_alive(), "Broadcast worker did not shut down"
    assert events.empty(), "Unexpected extra driver event"
    with wave.open(str(output), "rb") as audio:
        assert audio.getnframes() > 0
    with capsys.disabled():
        print(f"Application SAPI5 completed in order: {completed!r}")
