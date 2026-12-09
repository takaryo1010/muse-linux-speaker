import json, os, wave
import numpy as np

HOME = os.path.expanduser("~")
DATA = HOME + "/wake-custom/data"

def resample_fft(x, new_len):
    if new_len == len(x):
        return x
    X = np.fft.rfft(x)
    Y = np.zeros(new_len // 2 + 1, dtype=complex)
    m = min(len(X), len(Y))
    Y[:m] = X[:m]
    return np.fft.irfft(Y, new_len) * (new_len / len(x))

def trim_silence(x, sr=16000):
    frame = 160
    n = len(x) // frame
    if n == 0:
        return x
    e = np.sqrt(np.mean(x[:n * frame].reshape(n, frame) ** 2, axis=1))
    thr = max(0.015, 0.06 * float(e.max()))
    idx = np.where(e > thr)[0]
    if len(idx) == 0:
        return x
    start = max(0, (int(idx[0]) - 5) * frame)
    end = min(len(x), (int(idx[-1]) + 6) * frame)
    return x[start:end]

def convert(src_dir, dst_dir):
    os.makedirs(dst_dir, exist_ok=True)
    count = 0
    for name in sorted(os.listdir(src_dir)):
        if not name.endswith(".wav"):
            continue
        with wave.open(os.path.join(src_dir, name), "rb") as wf:
            rate = wf.getframerate()
            x = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float64) / 32768.0
        if rate != 16000:
            x = resample_fft(x, int(round(len(x) * 16000 / rate)))
        x = trim_silence(x)
        with wave.open(os.path.join(dst_dir, name), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)
            wf.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
        count += 1
    print(dst_dir, count, "files")

convert(DATA + "/pos_raw", DATA + "/pos16")
convert(DATA + "/neg_raw", DATA + "/neg16")
