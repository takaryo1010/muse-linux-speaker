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
#   WAKE_DETECTOR       custom | sdk | both    (default: both)
#                       which wake word detector(s) listen for "Hey
#                       Muse". "custom" is a detector trained locally
#                       on synthetic Japanese TTS samples of the phrase
#                       (the SDK detector was trained on English voices
#                       and under-fires on Japanese-style pronunciation);
#                       "both" fires when either detector does, keeping
#                       the SDK path as a safety net.
#   WAKE_MODEL_DIR      custom detector model dir
#                       (default: ~/.local/share/muse-speaker/wake-model)
#   WHISPER_MODEL       faster-whisper model   (default: small)
#   VOICE_RMS_THRESHOLD speech level threshold (default: 500)
#   ACK_MODE            voice | beep | off     (default: voice)
#                       acknowledgement played right after the wake word,
#                       so the speaker knows they were heard and can start
#                       talking. "voice" speaks a short reply with Open
#                       JTalk when available and falls back to a chime.
#   RETRY_MODE          voice | beep | off     (default: voice)
#                       prompt played when nothing was heard or the
#                       transcription came back empty; one retry is then
#                       recorded without the wake word.
#   THINKING_SOUND      on | off               (default: on)
#                       soft tick repeated while Whisper transcribes.
import collections
import glob
import os
import shutil
import subprocess
import sys
import threading
import time
import warnings
import wave

warnings.filterwarnings("ignore")

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16000
CHUNK_FRAMES = 1600  # 100 ms at 16 kHz
CHUNK_S = CHUNK_FRAMES / SAMPLE_RATE

WAKE_SENSITIVITY = os.environ.get("WAKE_SENSITIVITY", "default")
# Gain applied only to the audio fed to the wake word detector (the
# recording sent to Whisper is untouched). Measured on real recordings:
# boosting helped a quiet internal mic but hurt a loud external mic
# (clipping distortion), so the default is unity; tune per setup.
WAKE_GAIN = float(os.environ.get("WAKE_GAIN", "1.0"))
WAKE_DETECTOR = os.environ.get("WAKE_DETECTOR", "both").lower()
WAKE_MODEL_DIR = os.environ.get(
    "WAKE_MODEL_DIR",
    os.path.expanduser("~/.local/share/muse-speaker/wake-model"))
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small")
RMS_THRESHOLD = float(os.environ.get("VOICE_RMS_THRESHOLD", "500"))
SILENCE_END_S = 0.5        # stop recording after this much trailing silence
NO_SPEECH_TIMEOUT_S = 5.0  # give up when nothing is said after the wake word
MAX_RECORD_S = 30.0

ACK_MODE = os.environ.get("ACK_MODE", "voice")
ACK_TEXT = "はい"
ACK_CACHE = os.path.expanduser("~/.local/share/muse-speaker/ack-voice.wav")

RETRY_MODE = os.environ.get("RETRY_MODE", "voice")
RETRY_TEXT = "すみません、もう一度お願いします"
RETRY_CACHE = os.path.expanduser("~/.local/share/muse-speaker/ack-retry.wav")

THINKING_SOUND = os.environ.get("THINKING_SOUND", "on") == "on"


def log(message):
    print(f"[voice-input] {message}", flush=True)


def rms_of(pcm_bytes):
    samples = np.frombuffer(pcm_bytes, dtype=np.int16)
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))


def make_chime():
    """Two soft sine tones, generated locally; no assets or TTS needed."""
    parts = []
    for freq, dur in ((880.0, 0.09), (1318.5, 0.13)):
        t = np.arange(int(SAMPLE_RATE * dur)) / SAMPLE_RATE
        tone = np.sin(2 * np.pi * freq * t) * np.hanning(t.size)
        parts.append(tone)
    samples = np.concatenate(parts) * 0.35
    return (samples * 32767).astype(np.int16)


def read_wav_mono16(path):
    """Read a WAV file as int16 mono samples at SAMPLE_RATE, or None."""
    try:
        with wave.open(path, "rb") as wf:
            rate = wf.getframerate()
            channels = wf.getnchannels()
            if wf.getsampwidth() != 2:
                return None
            frames = wf.readframes(wf.getnframes())
    except Exception:
        return None
    samples = np.frombuffer(frames, dtype=np.int16).astype(np.float64)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if rate != SAMPLE_RATE and samples.size:
        x_old = np.linspace(0.0, 1.0, samples.size)
        x_new = np.linspace(0.0, 1.0, int(samples.size * SAMPLE_RATE / rate))
        samples = np.interp(x_new, x_old, samples)
    return samples.astype(np.int16)


def synthesize_voice(text, cache_path):
    """Speak text once with Open JTalk and cache the WAV. Returns int16
    samples, or None when Open JTalk (dictionary + voice) is unavailable."""
    if os.path.isfile(cache_path):
        cached = read_wav_mono16(cache_path)
        if cached is not None and cached.size:
            return cached
    open_jtalk = shutil.which("open_jtalk")
    dic = "/var/lib/mecab/dic/open-jtalk/naist-jdic"
    voices = sorted(glob.glob("/usr/share/hts-voice/**/*.htsvoice",
                               recursive=True))
    voices += sorted(glob.glob(os.path.expanduser(
        "~/.local/share/muse-speaker/hts-voice/**/*.htsvoice"),
        recursive=True))
    if not open_jtalk or not os.path.isdir(dic) or not voices:
        return None
    # Prefer a female voice (tohoku-f01 / mei) when one is installed;
    # the stock nitech voice is a deep male voice.
    female = [v for v in voices if "tohoku" in v or "mei" in v]
    neutral = [v for v in female if "neutral" in v or "normal" in v]
    voice = neutral[0] if neutral else (female[0] if female
                                         else voices[0])
    pitch = os.environ.get("SPEAK_PITCH")
    if pitch is None:
        pitch = "0" if female else "4"
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        subprocess.run(
            [open_jtalk, "-x", dic, "-m", voice,
             "-fm", pitch, "-ow", cache_path],
            input=text.encode("utf-8"), timeout=20, check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return read_wav_mono16(cache_path)
    except Exception:
        return None


def prepare_ack():
    """Build the acknowledgement samples to play after the wake word."""
    if ACK_MODE == "off":
        return None
    if ACK_MODE == "voice":
        samples = synthesize_voice(ACK_TEXT, ACK_CACHE)
        if samples is not None and samples.size:
            log("ack sound: voice")
            return samples
        log("ack sound: voice unavailable, using chime")
    return make_chime()


def make_retry_chime():
    """Two descending tones: distinct from the wake ack chime."""
    parts = []
    for freq, dur in ((659.3, 0.10), (440.0, 0.16)):
        t = np.arange(int(SAMPLE_RATE * dur)) / SAMPLE_RATE
        tone = np.sin(2 * np.pi * freq * t) * np.hanning(t.size)
        parts.append(tone)
    samples = np.concatenate(parts) * 0.35
    return (samples * 32767).astype(np.int16)


def prepare_retry():
    """Build the 'please say that again' prompt samples."""
    if RETRY_MODE == "off":
        return None
    if RETRY_MODE == "voice":
        samples = synthesize_voice(RETRY_TEXT, RETRY_CACHE)
        if samples is not None and samples.size:
            log("retry prompt: voice")
            return samples
        log("retry prompt: voice unavailable, using chime")
    return make_retry_chime()


def play_sound(samples):
    """Play int16 mono samples. Returns False on failure; never raises."""
    try:
        with sd.RawOutputStream(samplerate=SAMPLE_RATE, channels=1,
                                dtype="int16") as out:
            out.write(samples.tobytes())
        return True
    except Exception:
        return False


def make_tick():
    t = np.arange(int(SAMPLE_RATE * 0.06)) / SAMPLE_RATE
    tone = np.sin(2 * np.pi * 660.0 * t) * np.hanning(t.size)
    return (tone * 0.12 * 32767).astype(np.int16)


TICK = make_tick()


def transcribe(model, audio):
    """Transcribe with faster-whisper, ticking softly while it works so
    the speaker can hear that the PC is thinking, not stuck."""
    stop = threading.Event()

    def ticker():
        if stop.wait(1.2):
            return
        while not stop.is_set():
            play_sound(TICK)
            if stop.wait(2.0):
                return

    thread = None
    if THINKING_SOUND:
        thread = threading.Thread(target=ticker, daemon=True)
        thread.start()
    try:
        segments, _info = model.transcribe(
            audio, language="ja", beam_size=1, vad_filter=True,
            without_timestamps=True, condition_on_previous_text=False,
            initial_prompt="これはMuseへの音声入力です。")
        return "".join(segment.text for segment in segments).strip()
    finally:
        stop.set()
        if thread is not None:
            thread.join(timeout=1.0)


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


def record_utterance(stream, ambient_rms=0.0):
    """Read from the open stream until trailing silence. Returns float32
    mono samples at 16 kHz, or None when nothing was said.

    The speech threshold adapts to the room: a fixed floor misreads a
    noisy room (fan, TV) as nonstop speech and every recording runs to
    the maximum length, so use at least 3x the ambient level measured
    just before the wake word."""
    threshold = max(RMS_THRESHOLD, ambient_rms * 3.0)
    frames = []
    heard_speech = False
    silence_s = 0.0
    started = time.monotonic()
    while time.monotonic() - started < MAX_RECORD_S:
        data, _overflowed = stream.read(CHUNK_FRAMES)
        pcm = bytes(data)
        frames.append(pcm)
        if rms_of(pcm) >= threshold:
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


# ---------------------------------------------------------------------------
# Custom wake word detector (WAKE_DETECTOR=custom / both)
#
# Trained ONLY on synthetic Japanese TTS samples (Open JTalk renderings of
# "hei myuuzu" across 5 voices x pitch x speed, plus hard confusables and
# ordinary sentences as negatives) - no recordings of the user. Frontend is
# openWakeWord's melspectrogram + speech-embedding ONNX models with the
# same streaming buffering as openwakeword.utils.AudioFeatures; needs only
# numpy + onnxruntime. Two-stage cascade: a small CNN head proposes, and a
# logistic verifier trained only on the phrase vs. its hardest confusables
# confirms. Firing rule over the last 3 classification steps (~80 ms
# apart): the CNN is above its threshold in at least 2 of them and the
# verifier is above its threshold in at least 1. Model files live in
# WAKE_MODEL_DIR (installed from the repo's wake-model/ directory).
# Interface mirrors musegadget.wakeword.WakeWordDetector.
from collections import deque

SR = 16000
STEP_SAMPLES = 1280           # frontend advances in 80 ms steps
N_FEATURES = 16               # embeddings per classifier window
REFRACTORY_SAMPLES = 8000     # 0.5 s muted after reset()


class CustomWakeWordDetector:
    def __init__(self, model_dir, threshold=None):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        self._mel = ort.InferenceSession(
            os.path.join(model_dir, "melspectrogram.onnx"),
            sess_options=opts, providers=["CPUExecutionProvider"])
        self._emb = ort.InferenceSession(
            os.path.join(model_dir, "embedding_model.onnx"),
            sess_options=opts, providers=["CPUExecutionProvider"])
        head = np.load(os.path.join(model_dir, "wake_head.npz"))
        self._mean = head["mean"]
        self._scale = head["scale"]
        self._kind = str(head["kind"]) if "kind" in head else "lr"
        if self._kind == "mlp":
            self._W1 = head["W1"]; self._b1 = head["b1"]
            self._W2 = head["W2"]; self._b2 = head["b2"]
        elif self._kind == "cnn":
            self._W1 = head["W1"]; self._b1 = head["b1"]
            self._W2 = head["W2"]; self._b2 = head["b2"]
            self._Wfc = head["Wfc"]; self._bfc = head["bfc"]
        else:
            self._coef = head["coef"]
            self._intercept = float(head["intercept"])
        self.threshold = float(head["threshold"]) if threshold is None else threshold
        ver_path = os.path.join(model_dir, "wake_verifier.npz")
        self._ver = None
        self.verifier_threshold = 0.5
        if os.path.exists(ver_path):
            v = np.load(ver_path)
            self._ver = (v["mean"], v["scale"], v["coef"],
                         float(v["intercept"]))
            if "threshold" in v:
                self.verifier_threshold = float(v["threshold"])
        self._init_buffers()
        self._latched = False
        self._refractory = 0
        self._win = deque(maxlen=3)

    # --- frontend (mirrors openwakeword AudioFeatures streaming) ---
    def _mel_spec(self, x):
        x = np.asarray(x, dtype=np.int16)[None, :].astype(np.float32)
        spec = np.squeeze(self._mel.run(None, {"input": x})[0])
        return spec / 10.0 + 2.0

    def _embeddings_batch(self, x):
        spec = self._mel_spec(x)
        windows = []
        for i in range(0, spec.shape[0], 8):
            w = spec[i:i + 76]
            if w.shape[0] == 76:
                windows.append(w)
        if not windows:
            return np.zeros((0, 96), dtype=np.float32)
        batch = np.expand_dims(np.array(windows), axis=-1).astype(np.float32)
        return self._emb.run(None, {"input_1": batch})[0].squeeze()

    def _init_buffers(self):
        self._raw = deque(maxlen=SR * 10)
        self._mel_buf = np.ones((76, 32))
        self._feat = self._embeddings_batch(np.zeros(160000, dtype=np.int16))
        self._acc = 0

    def _update_features(self, samples):
        self._raw.extend(samples.tolist())
        self._acc += len(samples)
        new_feats = 0
        if self._acc >= STEP_SAMPLES:
            n = self._acc
            segment = list(self._raw)[-n - 480:]
            self._mel_buf = np.vstack((self._mel_buf, self._mel_spec(segment)))
            if self._mel_buf.shape[0] > 970:
                self._mel_buf = self._mel_buf[-970:, :]
            for i in np.arange(n // STEP_SAMPLES - 1, -1, -1):
                ndx = -8 * i
                ndx = ndx if ndx != 0 else len(self._mel_buf)
                win = self._mel_buf[-76 + ndx:ndx].astype(np.float32)
                if win.shape[0] == 76:
                    emb = self._emb.run(
                        None, {"input_1": win[None, :, :, None]})[0].squeeze()
                    self._feat = np.vstack((self._feat, emb))
                    new_feats += 1
            if self._feat.shape[0] > 120:
                self._feat = self._feat[-120:, :]
            self._acc = 0
        return new_feats


    @staticmethod
    def _conv1d(x, W, b):
        ksz = W.shape[2]
        pad = ksz // 2
        xp = np.pad(x, ((0, 0), (pad, pad)))
        out = np.zeros((W.shape[0], x.shape[1]), dtype=np.float32)
        for k in range(ksz):
            out += W[:, :, k] @ xp[:, k:k + x.shape[1]]
        return out + b[:, None]

    # --- classifier head ---
    def _prob(self):
        if self._feat.shape[0] < N_FEATURES:
            return 0.0
        feats = self._feat[-N_FEATURES:].reshape(-1).astype(np.float32)
        z = (feats - self._mean) / self._scale
        if self._kind == "cnn":
            seq = z.reshape(N_FEATURES, 96).T.astype(np.float32)  # (96, T)
            h = np.maximum(self._conv1d(seq, self._W1, self._b1), 0.0)
            h = np.maximum(self._conv1d(h, self._W2, self._b2), 0.0)
            logit = float(h.max(axis=1) @ self._Wfc[0] + float(self._bfc[0]))
            return 1.0 / (1.0 + np.exp(-logit))
        if self._kind == "mlp":
            h = np.maximum(z @ self._W1 + self._b1, 0.0)
            logit = float((h @ self._W2 + self._b2)[0])
        else:
            logit = float(z @ self._coef + self._intercept)
        return 1.0 / (1.0 + np.exp(-logit))

    def _verifier_prob(self):
        if self._ver is None or self._feat.shape[0] < N_FEATURES:
            return 1.0
        mean, scale, coef, intercept = self._ver
        feats = self._feat[-N_FEATURES:].reshape(-1).astype(np.float32)
        z = (feats - mean) / scale
        logit = float(z @ coef + intercept)
        return 1.0 / (1.0 + np.exp(-logit))

    # --- WakeWordDetector-compatible interface ---
    def feed(self, pcm_bytes):
        samples = np.frombuffer(pcm_bytes, dtype=np.int16)
        if samples.size == 0:
            return False
        if self._refractory > 0:
            self._refractory -= samples.size
        new_feats = self._update_features(samples)
        if self._latched or self._refractory > 0 or new_feats == 0:
            return False
        above = self._prob() >= self.threshold
        confirmed = (self._ver is None or
                     self._verifier_prob() >= self.verifier_threshold)
        self._win.append((above, confirmed))
        fired = (sum(1 for a, _ in self._win if a) >= 2
                 and any(b for _, b in self._win))
        if fired:
            self._latched = True
        return bool(fired)

    def reset(self):
        self._init_buffers()
        self._latched = False
        self._refractory = REFRACTORY_SAMPLES
        self._win.clear()

    def close(self):
        self._mel = None
        self._emb = None


class CombinedWakeWordDetector:
    """Feeds the same audio to several detectors; fires when any does.
    Every detector sees every chunk so their streaming state stays in
    sync, even after another detector has already fired."""

    def __init__(self, detectors):
        self._detectors = detectors

    def feed(self, pcm_bytes):
        heard = False
        for det in self._detectors:
            if det.feed(pcm_bytes):
                heard = True
        return heard

    def reset(self):
        for det in self._detectors:
            det.reset()

    def close(self):
        for det in self._detectors:
            try:
                det.close()
            except Exception:
                pass


def make_detector(sdk_cls):
    """Build the wake word detector(s) selected by WAKE_DETECTOR.

    A custom detector that fails to load (missing model files, no
    onnxruntime) falls back to the SDK detector alone, so a broken
    custom install can never leave the speaker deaf."""
    mode = WAKE_DETECTOR
    if mode not in ("custom", "sdk", "both"):
        log(f"unknown WAKE_DETECTOR={mode!r}; using 'both'")
        mode = "both"
    sdk = None
    if mode in ("sdk", "both"):
        sdk = sdk_cls(sensitivity=WAKE_SENSITIVITY)
    custom = None
    if mode in ("custom", "both"):
        try:
            custom = CustomWakeWordDetector(WAKE_MODEL_DIR)
            log(f"custom wake word detector loaded from {WAKE_MODEL_DIR} "
                f"(threshold {custom.threshold:.2f}, "
                f"verifier {'on' if custom._ver is not None else 'off'})")
        except Exception as exc:
            log(f"custom wake word detector unavailable: {exc}")
    if custom is not None and sdk is not None:
        log("wake word detectors: custom + sdk (either one triggers)")
        return CombinedWakeWordDetector([custom, sdk])
    if custom is not None:
        log("wake word detectors: custom only")
        return custom
    if sdk is not None:
        log("wake word detectors: sdk only")
        return sdk
    log("custom detector failed and sdk was not built; using sdk")
    return sdk_cls(sensitivity=WAKE_SENSITIVITY)


def main():
    from musegadget.wakeword import WakeWordDetector
    from faster_whisper import WhisperModel

    musegadget = find_musegadget()
    if musegadget is None:
        log("musegadget command not found; cannot deliver messages.")
        return 1

    log(f"loading whisper model '{WHISPER_MODEL}' (the first run downloads it)...")
    model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
    detector = make_detector(WakeWordDetector)
    ack = prepare_ack()
    retry = prepare_retry()
    log("listening for 'Hey Muse'...")

    recent_rms = collections.deque(maxlen=50)  # last 5 s while idle
    with sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1,
                           dtype="int16", blocksize=CHUNK_FRAMES) as stream:
        while True:
            data, _overflowed = stream.read(CHUNK_FRAMES)
            pcm = bytes(data)
            recent_rms.append(rms_of(pcm))
            if WAKE_GAIN != 1.0:
                boosted = np.clip(
                    np.frombuffer(pcm, dtype=np.int16).astype(np.float64)
                    * WAKE_GAIN, -32768, 32767).astype(np.int16)
                heard = detector.feed(boosted.tobytes())
            else:
                heard = detector.feed(pcm)
            if not heard:
                continue
            ambient = float(np.median(recent_rms)) if recent_rms else 0.0
            log("wake word detected")
            detector.reset()
            if ack is not None:
                play_sound(ack)
                # Discard the ack's own echo so it is not heard as speech.
                for _ in range(3):
                    stream.read(CHUNK_FRAMES)
            for attempt in range(2):
                log("recording...")
                audio = record_utterance(stream, ambient)
                text = ""
                if audio is not None:
                    try:
                        text = transcribe(model, audio)
                    except Exception as exc:  # keep the listener alive
                        log(f"transcription failed: {exc}")
                if text:
                    log(f"sending: {text}")
                    try:
                        subprocess.run([musegadget, "send-user-msg", text],
                                       timeout=30, check=False)
                    except Exception as exc:
                        log(f"send failed: {exc}")
                    break
                if attempt == 0 and retry is not None:
                    log("not understood; asking for a retry.")
                    play_sound(retry)
                    # Discard the prompt's own echo before recording.
                    for _ in range(3):
                        stream.read(CHUNK_FRAMES)
                    continue
                log("not understood; back to listening.")
            log("listening for 'Hey Muse'...")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
