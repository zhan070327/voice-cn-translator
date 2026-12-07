from unittest.mock import Mock

from valorant_translator.audio.capture import AudioDevice
from valorant_translator.ui import selfcheck


def test_file_readiness_and_device_selection(tmp_path, monkeypatch):
    cuda = Mock(return_value={"float16"})
    monkeypatch.setattr(selfcheck, "cuda_compute_types", cuda)
    whisper = tmp_path / "whisper-small"
    whisper.mkdir()
    for file in selfcheck.WHISPER_FILES:
        (whisper / file).write_bytes(b"fixture")

    devices = Mock(return_value=[AudioDevice("device-a", "private device", True)])
    selected = selfcheck.Selection(str(tmp_path), "small", "device-a", "device-a", "auto")
    assert dict(selfcheck.run(selected, tmp_path, devices, lambda: True)) == {
        "whisper": "ready", "m2m": "missing", "capture": "ready",
        "microphone": "missing", "torch": "compatible", "cuda": "cuda_not_selected",
    }
    devices.assert_called_once_with()
    cuda.assert_not_called()

    devices.reset_mock()
    selected = selfcheck.Selection("", "base", "", "", "cuda")
    statuses = dict(selfcheck.run(selected, tmp_path, devices, lambda: False))
    assert (statuses["capture"], statuses["microphone"], statuses["torch"], statuses["cuda"]) == (
        "not_set", "not_set", "version_unconfirmed", "cuda_detected",
    )
    devices.assert_not_called()
    cuda.assert_called_once_with()


def test_probe_errors_are_isolated_and_redacted(tmp_path, monkeypatch):
    secret = "sensitive-path/secret-device/token"
    model = Mock(side_effect=[OSError(secret), True])
    monkeypatch.setattr(selfcheck, "model_ready", model)
    monkeypatch.setattr(selfcheck, "cuda_compute_types", Mock(side_effect=ImportError(secret)))

    selected = selfcheck.Selection("", "tiny", "private-id", "", "cuda")
    statuses = selfcheck.run(selected, tmp_path, Mock(side_effect=RuntimeError(secret)), lambda: True)
    assert dict(statuses) == {
        "whisper": "error", "m2m": "ready", "capture": "error",
        "microphone": "not_set", "torch": "compatible", "cuda": "not_checked",
    }
    assert secret not in repr(statuses)
