import json, os, sys, time, wave
import numpy as np

sys.path.insert(0, os.path.expanduser("~/wake-custom"))
HOME = os.path.expanduser("~")
SR = 16000
CHUNK = 1600

def load_wav(path):
    with wave.open(path, "rb") as wf:
        return np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)

def save_wav(path, x):
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(SR)
        wf.writeframes(np.clip(x, -32768, 32767).astype(np.int16).tobytes())

def make_noise(kind, n, rng):
    if kind == "white":
        y = rng.standard_normal(n)
    elif kind == "pink":
        w = rng.standard_normal(n); f = np.fft.rfftfreq(n); f[0] = 1e-6
        y = np.fft.irfft(np.fft.rfft(w) / np.sqrt(f), n)
    else:
        y = np.cumsum(rng.standard_normal(n)); y = y - np.linspace(y[0], y[-1], n)
    return y / (np.sqrt(np.mean(y ** 2)) + 1e-12)

def gen_test_files():
    rng = np.random.default_rng(99)
    parts = []
    for kind in ("brown", "pink", "white", "brown", "pink", "white"):
        parts.append(make_noise(kind, 10 * SR, rng) * rng.uniform(0.01, 0.07) * 32767)
    save_wav("/tmp/wake-noise60.wav", np.concatenate(parts))
    with open(HOME + "/wake-custom/data/manifest.json") as f:
        manifest = json.load(f)
    negs = [m for m in manifest if m["kind"] == "neg"]
    rng.shuffle(negs)
    parts = []
    total = 0
    for m in negs:
        if total >= 58 * SR:
            break
        x = load_wav(os.path.join(HOME, "wake-custom/data/neg16", "%04d.wav" % m["idx"]))
        gap = (make_noise("brown", int(0.4 * SR), rng) * 0.02 * 32767).astype(np.int16)
        parts.append(x); parts.append(gap); total += len(x) + len(gap)
    save_wav("/tmp/wake-speech60.wav", np.concatenate(parts))

def run_detector(det, audio):
    fires = []
    t0 = time.time(); nsteps = 0
    for i in range(0, len(audio) - CHUNK + 1, CHUNK):
        if det.feed(audio[i:i + CHUNK].tobytes()):
            fires.append(round((i + CHUNK) / SR, 2))
            det.reset()
        nsteps += 1
    return fires, (time.time() - t0) / max(1, nsteps) * 1000

def main():
    gen_test_files()
    from musegadget.wakeword import WakeWordDetector
    from wake_detector import CustomWakeWordDetector
    thr = float(sys.argv[1]) if len(sys.argv) > 1 else None
    files = ["/tmp/wake-analyze.wav", "/tmp/wake-test.wav",
             "/tmp/wake-noise60.wav", "/tmp/wake-speech60.wav"]
    for path in files:
        audio = load_wav(path)
        sdk = WakeWordDetector(sensitivity="high")
        f_sdk, _ = run_detector(sdk, audio); sdk.close()
        cust = CustomWakeWordDetector(HOME + "/wake-custom/model", threshold=thr)
        f_cu, ms = run_detector(cust, audio); cust.close()
        print(f"{os.path.basename(path)}: SDK(high) {len(f_sdk)} fires {f_sdk}")
        print(f"{os.path.basename(path)}: CUSTOM    {len(f_cu)} fires {f_cu}  ({ms:.1f} ms/feed)")
        sys.stdout.flush()

if __name__ == "__main__":
    main()
