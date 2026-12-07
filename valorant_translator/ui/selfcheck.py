"""Read-only probes for the runtime details page."""
from dataclasses import dataclass
from pathlib import Path

from valorant_translator.config import Settings, get_model_dir
from valorant_translator.models.download import M2M_FILES, WHISPER_FILES, model_ready
from valorant_translator.recognition.whisper import cuda_compute_types


@dataclass(frozen=True)
class Selection:
    model_dir: str
    whisper_size: str
    capture_id: str
    microphone_id: str
    compute_device: str


def run(selection: Selection, default_model_dir: Path, enumerate_devices, torch_version_ok):
    """Return fixed item/status codes. Paths, devices and exceptions stay here."""
    def check(probe, yes, no, failed="error"):
        try:
            return yes if probe() else no
        except Exception:
            return failed

    def files_ready(folder, required):
        root = get_model_dir(Settings(model_dir=selection.model_dir), default=default_model_dir)
        return model_ready(root / folder, required)

    whisper = check(lambda: files_ready(f"whisper-{selection.whisper_size}", WHISPER_FILES), "ready", "missing")
    m2m = check(lambda: files_ready("m2m100_418M", M2M_FILES), "ready", "missing")
    capture = microphone = "not_set"
    if selection.capture_id or selection.microphone_id:
        try:
            devices = tuple(enumerate_devices())
        except Exception:
            capture = "error" if selection.capture_id else "not_set"
            microphone = "error" if selection.microphone_id else "not_set"
        else:
            if selection.capture_id:
                capture = check(lambda: any(device.id == selection.capture_id for device in devices),
                                "ready", "missing")
            if selection.microphone_id:
                microphone = check(lambda: any(
                    device.id == selection.microphone_id and not device.loopback for device in devices
                ), "ready", "missing")

    torch = check(torch_version_ok, "compatible", "version_unconfirmed")
    cuda = "cuda_not_selected"
    if selection.compute_device == "cuda":
        cuda = check(cuda_compute_types, "cuda_detected", "cuda_not_detected", "not_checked")
    return (
        ("whisper", whisper), ("m2m", m2m), ("capture", capture),
        ("microphone", microphone), ("torch", torch), ("cuda", cuda),
    )
