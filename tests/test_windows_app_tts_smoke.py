"""Compare direct SAPI5 dispatch with the application's broadcast queue."""

import queue
import struct
import sys
import threading
import time
import wave
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from valorant_translator.audio.tts import TTSBroadcast


def inspect_pcm(path):
    try:
        with wave.open(str(path), "rb") as audio:
            frames = audio.getnframes()
            width = audio.getsampwidth()
            pcm = audio.readframes(frames)
        if width != 2:
            return {"frames": frames, "bytes": len(pcm), "unexpected_sample_width": width}
        samples = [sample for (sample,) in struct.iter_unpack("<h", pcm)]
        return {
            "frames": frames, "bytes": len(pcm),
            "non_silent": bool(samples) and max(samples) - min(samples) >= 32,
        }
    except (OSError, EOFError, ValueError, wave.Error, struct.error) as exc:
        return {"read_error": repr(exc)}


@pytest.mark.skipif(sys.platform != "win32", reason="requires the Windows pyttsx3 driver")
def test_live_translation_drains_real_sapi_queue_after_disabling(tmp_path, monkeypatch, capsys):
    import pyttsx3

    from valorant_translator.ui.app import MainWindow

    sentences = ("The first translation is ready.", "This is the second queued translation.")
    events = queue.Queue()
    release_queue = threading.Event()
    trace = []
    pcm = {}
    init = pyttsx3.init

    def observe(engine, arm):
        for topic in ("started-utterance", "finished-utterance", "error"):
            def record(topic=topic, **payload):
                trace.append((arm, topic, payload))
                if arm == "B" and topic != "started-utterance":
                    events.put((topic, payload))
            engine.connect(topic, record)

    @contextmanager
    def file_output(engine, arm):
        from comtypes.client import CreateObject

        path = tmp_path / f"{arm}.wav"
        stream = CreateObject("SAPI.SpFileStream")
        stream.Format.Type = 22  # SAFT22kHz16BitMono
        stream.Open(str(path), 3, True)
        try:
            engine.proxy._driver._tts.AudioOutputStream = stream
            yield
        finally:
            try:
                stream.Close()
            finally:
                pcm[arm] = inspect_pcm(path)

    def direct_control(voice_id):
        # Use a fresh engine on the same application COM worker so a timed-out
        # control cannot leave queued commands or callbacks in the B engine.
        from pyttsx3.engine import Engine

        engine = Engine("sapi5")
        observe(engine, "A")
        with file_output(engine, "A"):
            engine.startLoop(False)
            try:
                engine.iterate()
                engine.setProperty("voice", voice_id)
                engine.setProperty("rate", 175)
                engine.setProperty("volume", 0.5)
                engine.say(sentences[0], name=sentences[0])
                deadline = time.monotonic() + 15
                while engine.isBusy() and time.monotonic() < deadline:
                    engine.iterate()
                    time.sleep(0.01)
                trace.append(("A", "busy_at_deadline", engine.isBusy()))
            finally:
                engine.endLoop()

    def route_driver_to_file(driver_name):
        assert driver_name == "sapi5"
        engine = init(driver_name)
        voices = engine.getProperty("voices")
        if voices:
            voice_id = next((voice.id for voice in voices if any(
                language.replace("_", "-").lower().split("-")[0] == "en"
                for language in voice.languages
            )), voices[0].id)
            trace.append(("A/B", "voice_id", voice_id))
            try:
                direct_control(voice_id)
            except Exception as exc:
                trace.append(("A", "control_error", repr(exc)))
        observe(engine, "B")
        return engine

    class FileBroadcast(TTSBroadcast):
        def _serve(self, engine):
            with file_output(engine, "B"):
                say = engine.say

                def label_utterance(text):
                    trace.append(("B", "queue_dispatched", text))
                    say(text, name=text)

                engine.say = label_utterance
                try:
                    super()._serve(engine)
                finally:
                    engine.say = say

    monkeypatch.setattr(pyttsx3, "init", route_driver_to_file)

    def on_voices(voices):
        events.put(("voices", voices))
        if voices and not release_queue.wait(20):
            raise TimeoutError("Timed out waiting to enqueue the test translations")

    def next_event(kind, timeout=15):
        try:
            actual, payload = events.get(timeout=timeout)
        except queue.Empty:
            pytest.fail(f"Timed out waiting for SAPI5 event {kind!r}")
        assert actual == kind, (actual, payload)
        return payload

    broadcast = FileBroadcast(on_voices)
    token = object()
    settings = SimpleNamespace(tts_enabled=True, tts_voice_id="", tts_rate=175, tts_volume=50)
    window = SimpleNamespace(
        _trace_token=token, _tts=broadcast, settings=settings,
        _result=lambda _: None, _live_caption_timer=SimpleNamespace(start=lambda _: None),
        _refresh_live_status=lambda: None,
    )

    def deliver(text):
        result = SimpleNamespace(chinese=text, target_language="en")
        MainWindow._receive_live_result(window, token, result)

    broadcast.start()
    try:
        voices = next_event("voices", timeout=25)
        assert voices, "Application could not enumerate SAPI5 voices"
        chinese = [voice.name for voice in voices if any(
            locale.replace("_", "-").lower().split("-")[0] == "zh" for locale in voice.languages
        )]
        trace.append(("B", "Chinese voices (enumeration only)", chinese))
        for sentence in sentences:
            deliver(sentence)
        settings.tts_enabled = False
        deliver("This translation arrived after disabling speech.")
        depth = broadcast._jobs.qsize()
        trace.append(("B", "queue_depth_after_disabled_delivery", depth))
        assert depth == len(sentences)
        release_queue.set()
        completed = [next_event("finished-utterance") for _ in sentences]
        assert completed == [{"name": sentence, "completed": True} for sentence in sentences]
    finally:
        release_queue.set()
        broadcast.close()
        with capsys.disabled():
            print("SAPI5 diagnostic: raw EndStream not independently subscribed; driver callbacks below")
            for entry in trace:
                print("SAPI5 diagnostic:", repr(entry))
            for arm in ("A", "B"):
                print("SAPI5 diagnostic:", arm, "closed WAV", pcm.get(arm, "no close/read evidence"))
            print("SAPI5 diagnostic: broadcast worker alive", broadcast._thread.is_alive())

    assert not broadcast._thread.is_alive(), "Broadcast worker did not shut down"
    assert events.empty(), "Unexpected extra driver event"
    assert [payload for arm, topic, payload in trace if arm == "B" and topic == "queue_dispatched"] == list(sentences)
    assert [payload for arm, topic, payload in trace if arm == "A" and topic == "finished-utterance"] == [
        {"name": sentences[0], "completed": True}
    ]
    assert not [(arm, topic, payload) for arm, topic, payload in trace if topic in ("error", "control_error")]
    assert all(pcm.get(arm, {}).get("non_silent") for arm in ("A", "B")), pcm
