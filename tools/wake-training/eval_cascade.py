import os, sys
from collections import deque
import numpy as np
sys.path.insert(0, os.path.expanduser("~/wake-custom"))
import evaluate as ev
from wake_detector import CustomWakeWordDetector

HOME = os.path.expanduser("~")
ver = np.load(HOME + "/wake-custom/model/wake_verifier.npz")
VM, VS, VC, VI = ver["mean"], ver["scale"], ver["coef"], float(ver["intercept"])

def vprob(det):
    feats = det._feat[-16:].reshape(-1).astype(np.float32)
    z = (feats - VM) / VS
    return 1.0 / (1.0 + np.exp(-float(z @ VC + VI)))

def run(path, thr1, thr2):
    det = CustomWakeWordDetector(HOME + "/wake-custom/model", threshold=thr1)
    audio = ev.load_wav(path)
    fires = []
    win = deque(maxlen=3)
    for i in range(0, len(audio) - 1599, 1600):
        chunk = np.frombuffer(audio[i:i + 1600].tobytes(), dtype=np.int16)
        new = det._update_features(chunk)
        if det._refractory > 0:
            det._refractory -= len(chunk)
        if new == 0 or det._latched or det._refractory > 0:
            continue
        win.append((det._prob() >= thr1, vprob(det) >= thr2))
        if sum(1 for a, _ in win if a) >= 2 and any(b for _, b in win):
            fires.append(round((i + 1600) / 16000, 2))
            det.reset()
            win.clear()
    det.close()
    return fires

thr1 = float(sys.argv[1]); thr2 = float(sys.argv[2])
for path in ("/tmp/wake-analyze.wav", "/tmp/wake-test.wav",
             "/tmp/wake-noise60.wav", "/tmp/wake-speech60.wav"):
    print(f"{os.path.basename(path)}: CASCADE({thr1},{thr2}) {run(path, thr1, thr2)}")
    sys.stdout.flush()
