from contextlib import contextmanager
import threading
import time
from unittest.mock import Mock

import numpy as np

from valorant_translator.audio import capture
from valorant_translator.audio.tts import TTSBroadcast, Voice


def test_fifo_broadcast_discards_loopback_recorded_during_speech():
    # Include duplicates and a backlog bigger than the recognition/translation queues.
    texts = ["A 点有两个。", "Rotate to B."] * 65
    voices = (Voice("zh-token", "Chinese", ("zh-CN",)), Voice("en-token", "English", ("en-US",)))
    spoken = []
    playback_started = threading.Event()
    allow_playback_to_finish = threading.Event()
    playback_finished = threading.Event()
    recording_started = threading.Event()
    return_old_recording = threading.Event()
    clean_recording_delivered = threading.Event()
    audio = []
    settings = {}

    class Engine:
        def say(self, text):
            self.current = text
            playback_started.set()

        def isBusy(self):
            return self.current is not None

        def iterate(self):
            if self.current is not None and allow_playback_to_finish.is_set():
                spoken.append((self.current, settings.copy()))
                self.current = None
                if len(spoken) == len(texts):
                    playback_finished.set()

        current = None
        getProperty = Mock(return_value=voices)
        connect = Mock()
        startLoop = Mock()
        endLoop = Mock()
        stop = Mock()
        setProperty = settings.__setitem__

    engine = Engine()

    class MockBroadcast(TTSBroadcast):
        def _run(self):
            self._serve(engine)

    on_voices = Mock()
    broadcast = MockBroadcast(on_voices)

    def got_audio(frames, _):
        audio.append(frames)
        clean_recording_delivered.set()
        recorder.stop()

    recorder = capture.AudioCapture("mock-loopback", got_audio, Mock(), Mock())
    recorder.playback_guard = broadcast.guard

    class Loopback:
        opens = 0

        @contextmanager
        def recorder(self, *, samplerate, blocksize):
            self.opens += 1
            stale = self.opens == 1

            def record(*, numframes):
                if stale:
                    recording_started.set()
                    assert return_old_recording.wait(8)
                return np.full(numframes, 1.0 if stale else 0.25, dtype=np.float32)

            yield Mock(record=record)

    loopback = Loopback()
    thread = threading.Thread(target=recorder._record, args=(loopback, capture.SAMPLE_RATE), daemon=True)
    thread.start()
    broadcast.start()
    try:
        assert recording_started.wait(3)
        for index, text in enumerate(texts):
            broadcast.enqueue(text, "", 165, 40, "en" if index % 2 else "zh")
        assert playback_started.wait(3)
        assert broadcast.guard.capture_generation() is None
        assert not audio
        allow_playback_to_finish.set()
        assert playback_finished.wait(5)
        # The original read returns after the whole playback and the guard
        # tail. Its old generation must still be rejected before ASR sees it.
        deadline = time.monotonic() + 2
        while broadcast.guard.capture_generation() is None:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return_old_recording.set()
        assert clean_recording_delivered.wait(3)
    finally:
        allow_playback_to_finish.set()
        return_old_recording.set()
        broadcast.close()
        recorder.stop()
        thread.join(timeout=3)

    on_voices.assert_called_once_with(voices)
    assert spoken == [(text, {"voice": voices[index % 2].id, "rate": 165, "volume": 0.4})
                      for index, text in enumerate(texts)]
    assert loopback.opens == 2
    assert len(audio) == 1
    np.testing.assert_array_equal(audio[0], np.full(capture.SAMPLE_RATE // 10, 0.25))


def test_settings_preview_and_live_captions_use_tts(qapp, monkeypatch, tmp_path):
    from valorant_translator import config
    from valorant_translator.pipeline import SubtitleResult
    from valorant_translator.ui import app as ui

    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(ui, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(ui, "list_devices", lambda: [])
    monkeypatch.setattr(ui, "load_channel", lambda: {})
    monkeypatch.setattr(ui.MainWindow, "_start_hotkey", lambda self: None)
    monkeypatch.setattr(TTSBroadcast, "start", lambda self: None)

    window = ui.MainWindow()
    window._set_tts_voices(())
    controls = window.tts_settings
    assert controls.voice.count() == 0
    assert controls.voice.placeholderText() == "无可用语音"
    assert not controls.enabled.isEnabled() and not controls.preview.isEnabled()
    enqueue = Mock()
    monkeypatch.setattr(window._tts, "enqueue", enqueue)
    try:
        window._set_tts_voices((Voice("zh", "Chinese", ("zh-CN",)), Voice("en", "English", ("en-US",))))
        window._trace_token = token = object()
        english = SubtitleResult("撤退", "Fall back", "zh", 0.1, 0.1, 0.2, target_language="en")
        assert not window.settings.tts_enabled and not controls.enabled.isChecked()
        window._receive_live_result(token, english)
        enqueue.assert_not_called()
        assert window.overlay.entries[-1].translated == "Fall back"

        controls.rate.setValue(190)
        controls.volume.setValue(35)
        controls.preview.click()
        enqueue.assert_called_once_with("正在测试语音播报。", "zh", 190, 35, "zh")
        assert not controls.enabled.isChecked()

        controls.enabled.click()
        window._receive_live_result(object(), english)
        window._receive_live_result(token, english)
        assert window.overlay.entries[-1].translated == "Fall back"
        assert enqueue.call_count == 2
        enqueue.assert_called_with("Fall back", "", 190, 35, "en")

        saved = config.Settings.load()
        assert saved.tts_enabled and saved.tts_rate == 190 and saved.tts_volume == 35

        controls.enabled.click()
        window._receive_live_result(token, SubtitleResult(
            "马上撤退", "Fall back now", "zh", 0.1, 0.1, 0.2, target_language="en",
        ))
        assert window.overlay.entries[-1].translated == "Fall back now"
        assert enqueue.call_count == 2
        assert not config.Settings.load().tts_enabled
    finally:
        window.close()
