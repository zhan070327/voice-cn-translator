"""Offline SAPI5 playback for finished translations and settings previews."""
from __future__ import annotations

import logging
import queue
import sys
import threading
from dataclasses import dataclass

from valorant_translator.audio.capture import PlaybackGuard

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    languages: tuple[str, ...]


def preferred_voice(voices: tuple[Voice, ...], language: str) -> str:
    for voice in voices:
        if any(locale.replace("_", "-").split("-")[0].lower() == language for locale in voice.languages):
            return voice.id
    return voices[0].id if voices else ""


@dataclass(frozen=True)
class Utterance:
    text: str
    voice_id: str
    rate: int
    volume: int
    language: str


class TTSBroadcast:
    def __init__(self, on_voices):
        self.guard = PlaybackGuard()
        self._on_voices = on_voices
        self._jobs: queue.SimpleQueue[Utterance | None] = queue.SimpleQueue()
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._run, name="tts-broadcast", daemon=True)

    def start(self):
        self._thread.start()

    def enqueue(self, text: str, voice_id: str, rate: int, volume: int, language: str = ""):
        if text.strip() and not self._closed.is_set():
            self._jobs.put(Utterance(text, voice_id, rate, volume, language))

    def close(self):
        self._closed.set()
        self._jobs.put(None)
        if self._thread.is_alive():
            self._thread.join(timeout=1)

    def _run(self):
        try:
            if sys.platform == "win32":
                self._run_sapi()
        except Exception:
            LOG.exception("SAPI5 speech playback is unavailable")
        finally:
            if not self._closed.is_set():
                self._closed.set()
                self._on_voices(())

    def _run_sapi(self):
        import pythoncom
        import pyttsx3

        # SAPI's COM objects and event pump stay on this worker.
        pythoncom.CoInitialize()
        try:
            self._serve(pyttsx3.init("sapi5"))
        finally:
            pythoncom.CoUninitialize()

    def _serve(self, engine):
        voices = tuple(Voice(voice.id, voice.name, tuple(voice.languages or ()))
                       for voice in engine.getProperty("voices"))
        if not voices or self._closed.is_set():
            return
        voice_ids = {voice.id for voice in voices}

        error = None

        def failed(name, exception):
            nonlocal error
            error = exception

        engine.connect("error", failed)
        engine.startLoop(False)
        try:
            engine.iterate()
            if error is not None:
                raise error
            self._on_voices(voices)
            while not self._closed.is_set():
                job = self._jobs.get()
                if job is None or self._closed.is_set():
                    break
                error = None
                voice_id = job.voice_id if job.voice_id in voice_ids else preferred_voice(voices, job.language)
                engine.setProperty("voice", voice_id)
                engine.setProperty("rate", job.rate)
                engine.setProperty("volume", job.volume / 100)
                if error is not None:
                    raise error
                # Close the gate before handing text to SAPI. Its EndStream
                # event clears isBusy, and the guard then covers the output tail.
                with self.guard.speaking():
                    try:
                        engine.say(job.text)
                        while engine.isBusy() and error is None and not self._closed.wait(0.01):
                            engine.iterate()
                        if error is not None:
                            raise error
                    finally:
                        if engine.isBusy():
                            engine.stop()
        finally:
            engine.endLoop()
