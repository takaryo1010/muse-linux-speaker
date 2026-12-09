#!/usr/bin/env python3
"""Speak Japanese text aloud on this machine (ECHO's voice replies).

Usage: speak.py "読み上げるテキスト"

Synthesizes with Open JTalk (fast, fully local) and plays through the
default output device. Exits non-zero when Open JTalk is not installed.
Meant to be invoked remotely by ECHO via the gadget's system.run, so it
stays silent on stdout apart from errors.
"""

import glob
import os
import subprocess
import sys
import tempfile
import wave

DATA_DIR = os.path.join(os.path.expanduser("~"), ".local", "share",
                        "muse-speaker")


def find_openjtalk():
    binary = None
    for cand in ("/usr/bin/open_jtalk", "/usr/local/bin/open_jtalk"):
        if os.path.exists(cand):
            binary = cand
            break
    dic = None
    for cand in ("/var/lib/mecab/dic/open-jtalk/naist-jdic",
                 "/usr/share/mecab/dic/open-jtalk"):
        if os.path.isdir(cand):
            dic = cand
            break
    voice = None
    for pattern in ("/usr/share/hts-voice/**/*.htsvoice",
                    os.path.join(DATA_DIR, "hts-voice/**/*.htsvoice")):
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            voice = hits[0]
            break
    return binary, dic, voice


def synthesize(text, out_wav):
    binary, dic, voice = find_openjtalk()
    if not (binary and dic and voice):
        raise RuntimeError("Open JTalk is not installed")
    # -fm shifts the pitch by semitones; the stock male voice is deep.
    pitch = os.environ.get("SPEAK_PITCH", "4")
    subprocess.run(
        [binary, "-x", dic, "-m", voice, "-fm", pitch, "-ow", out_wav],
        input=text.encode("utf-8"), check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def play(wav_path):
    import numpy as np
    import sounddevice as sd
    with wave.open(wav_path, "rb") as w:
        rate = w.getframerate()
        frames = w.readframes(w.getnframes())
    audio = np.frombuffer(frames, dtype=np.int16)
    sd.play(audio, rate)
    sd.wait()


def main():
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        print("usage: speak.py <text>", file=sys.stderr)
        return 2
    text = sys.argv[1].strip()[:300]  # keep spoken replies short
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = tmp.name
    try:
        synthesize(text, wav_path)
        play(wav_path)
    finally:
        try:
            os.unlink(wav_path)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
