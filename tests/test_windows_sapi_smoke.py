"""Exercise Windows SAPI5 synthesis to files on the Windows CI runner."""

import struct
import subprocess
import sys
import wave

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows SAPI5")
def test_windows_sapi_synthesizes_two_pcm_files(tmp_path, capsys):
    script = tmp_path / "synthesize.ps1"
    script.write_text(
        r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$voice = New-Object -ComObject SAPI.SpVoice
$voices = $voice.GetVoices()
if ($voices.Count -lt 1) { throw 'SAPI5 returned no installed voices.' }
Write-Output ("SAPI5 voice count: {0}" -f $voices.Count)

$sentences = @('The first test sentence is ready.', 'A blue bird flies over the river.')
for ($i = 0; $i -lt $sentences.Count; $i++) {
    $stream = New-Object -ComObject SAPI.SpFileStream
    $stream.Format.Type = 22 # SAFT22kHz16BitMono
    $stream.Open((Join-Path $PSScriptRoot ("speech-{0}.wav" -f $i)), 3, $false)
    try {
        $voice.AudioOutputStream = $stream
        Write-Output ("SAPI5 request {0}: {1}" -f ($i + 1), $sentences[$i])
        [void]$voice.Speak($sentences[$i], 0)
    } finally {
        $stream.Close()
    }
}
""",
        encoding="ascii",
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script)],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(f"SAPI5 timed out after 45 seconds. stdout={exc.stdout!r}, stderr={exc.stderr!r}")

    evidence = result.stdout + result.stderr
    assert result.returncode == 0, f"SAPI5 exited with {result.returncode}\n{evidence}"
    pcm_outputs = []
    for index in range(2):
        path = tmp_path / f"speech-{index}.wav"
        assert path.is_file(), f"Missing {path.name}\n{evidence}"
        with wave.open(str(path), "rb") as audio:
            assert audio.getcomptype() == "NONE"
            assert audio.getsampwidth() == 2
            frames = audio.getnframes()
            duration = frames / audio.getframerate()
            assert 0.2 <= duration <= 15, f"{path.name}: {duration:.2f}s"
            pcm = audio.readframes(frames)
            assert len(pcm) == frames * audio.getnchannels() * 2
        samples = [sample for (sample,) in struct.iter_unpack("<h", pcm)]
        assert max(samples) - min(samples) >= 32, f"{path.name}: no varying PCM signal"
        pcm_outputs.append(pcm)
        evidence += f"{path.name}: {duration:.2f}s, {frames} PCM frames\n"

    assert pcm_outputs[0] != pcm_outputs[1]
    with capsys.disabled():
        print(evidence, end="")
