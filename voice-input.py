#!/usr/bin/env python3
# Muse Speaker - voice input mode.
#
# "Hey Muse" (local wake word) -> record one utterance -> transcribe it
# locally with faster-whisper -> deliver the text to your Muse with
# `musegadget send-user-msg`. No realtime voice call is involved, so this
# works even on Muse accounts where voice calls are not enabled.
# Replies come back as chat messages, not speech.
#
# Environment (run.sh exports these from ~/.config/muse-speaker/config.env):
#   WAKE_SENSITIVITY    low | default | high   (default: default)
#   WHISPER_MODEL       faster-whisper model   (default: small)
#   VOICE_RMS_THRESHOLD speech level threshold (default: 500)
import os
import shutil
import subprocess
import sys
import time
import warnings

warnings.filterwarnings("ignore")

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16000
CHUNK_FRAMES = 1600  # 100 ms at 16 kHz
CHUNK_S = CHUNK_FRAMES / SAMPLE_RATE

WAKE_SENSITIVITY = os.environ.get("WAKE_SENSITIVITY", "default")
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")
RMS_THRESHOLD = float(os.environ.get("VOICE_RMS_THRESHOLD", "500"))
SILENCE_END_S = 1.2        # stop recording after this much trailing silence
NO_SPEECH_TIMEOUT_S = 5.0  # give up when nothing is said after the wake word
MAX_RECORD_S = 30.0


def log(message):
    print(f"[voice-input] {message}", flush=True)


def rms_of(pcm_bytes):
    samples = np.frombuffer(pcm_bytes, dtype=np.int16)
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))


def find_musegadget():
    candidates = [
        shutil.which("musegadget"),
        os.path.expanduser(
            "~/.local/share/muse-speaker/muse-gadget-sdk"
            "/linux/.venv-wakeword/bin/musegadget"),
        "/opt/musegadget/venv/bin/musegadget",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def record_utterance(stream):
    """Read from the open stream until trailing silence. Returns float32
    mono samples at 16 kHz, or None when nothing was said."""
    frames = []
    heard_speech = False
    silence_s = 0.0
    started = time.monotonic()
    while time.monotonic() - started < MAX_RECORD_S:
        data, _overflowed = stream.read(CHUNK_FRAMES)
        pcm = bytes(data)
        frames.append(pcm)
        if rms_of(pcm) >= RMS_THRESHOLD:
            heard_speech = True
            silence_s = 0.0
        else:
            silence_s += CHUNK_S
        if not heard_speech and time.monotonic() - started >= NO_SPEECH_TIMEOUT_S:
            return None
        if heard_speech and silence_s >= SILENCE_END_S:
            break
    if not heard_speech:
        return None
    audio = np.frombuffer(b"".join(frames), dtype=np.int16)
    return audio.astype(np.float32) / 32768.0


def main():
    from musegadget.wakeword import WakeWordDetector
    from faster_whisper import WhisperModel

    musegadget = find_musegadget()
    if musegadget is None:
        log("musegadget command not found; cannot deliver messages.")
        return 1

    log(f"loading whisper model '{WHISPER_MODEL}' (the first run downloads it)...")
    model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
    detector = WakeWordDetector(sensitivity=WAKE_SENSITIVITY)
    log("listening for 'Hey Muse'...")

    with sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1,
                           dtype="int16", blocksize=CHUNK_FRAMES) as stream:
        while True:
            data, _overflowed = stream.read(CHUNK_FRAMES)
            if not detector.feed(bytes(data)):
                continue
            log("wake word detected; recording...")
            detector.reset()
            audio = record_utterance(stream)
            if audio is None:
                log("no speech heard; back to listening.")
                continue
            try:
                segments, _info = model.transcribe(audio, language="ja", beam_size=1)
                text = "".join(segment.text for segment in segments).strip()
            except Exception as exc:  # keep the listener alive
                log(f"transcription failed: {exc}")
                continue
            if not text:
                log("empty transcription; back to listening.")
                continue
            log(f"sending: {text}")
            try:
                subprocess.run([musegadget, "send-user-msg", text],
                               timeout=30, check=False)
            except Exception as exc:
                log(f"send failed: {exc}")
            log("listening for 'Hey Muse'...")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
