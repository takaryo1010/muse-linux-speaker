import json, os, wave
from multiprocessing import Pool
import numpy as np

HOME = os.path.expanduser("~")
DATA = HOME + "/wake-custom/data"
SR = 16000
CLIP = 40960  # 2.56 s
WIN = 16
EMB_STEP_FRAMES = 8
EMB_WIN_FRAMES = 76
HARD2_TEXTS = {
    "ヘイ、ミスター", "ヘイ、ミルクを買って", "ヘイミュージック",
    "ヘイ、ニュースを見せて", "ヘイ、ユーチューブを開いて", "ヘイ、そこの君",
}
HARD_TEXTS = {
    "ヘイ", "ミューズ", "ヘイ、ニュースを見せて", "エイミューズ",
    "ヘイミュージック", "ネイミューズ", "ヘイ、ユーチューブを開いて",
    "ミューズの曲をかけて", "ヘイミュージ", "ヘイミュース", "ヘイリー",
    "メイミューズ", "ヘイ、ミスター", "ヘイ、ミルクを買って", "デイミューズ",
    "ヘイ、そこの君", "ミューズって何", "ヘイジュード", "セイミューズ",
}

def load_wav(path):
    with wave.open(path, "rb") as wf:
        assert wf.getframerate() == SR and wf.getsampwidth() == 2, path
        x = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    return x.astype(np.float64) / 32768.0

def resample_speed(x, factor, rng):
    n = max(100, int(len(x) / factor))
    xi = np.linspace(0, len(x) - 1, n)
    return np.interp(xi, np.arange(len(x)), x)

def make_noise(kind, n, rng):
    if kind == "white":
        y = rng.standard_normal(n)
    elif kind == "pink":
        w = rng.standard_normal(n)
        f = np.fft.rfftfreq(n)
        f[0] = 1e-6
        y = np.fft.irfft(np.fft.rfft(w) / np.sqrt(f), n)
    elif kind == "brown":
        y = np.cumsum(rng.standard_normal(n))
        y = y - np.linspace(y[0], y[-1], n)
    elif kind == "fan":
        y = np.cumsum(rng.standard_normal(n))
        y = y - np.linspace(y[0], y[-1], n)
        t = np.arange(n) / SR
        y = y / (np.sqrt(np.mean(y ** 2)) + 1e-9)
        hum = 0.25 * np.sin(2 * np.pi * 50 * t) + 0.15 * np.sin(2 * np.pi * 100 * t) \
            + 0.08 * np.sin(2 * np.pi * 150 * t)
        y = 0.8 * y + hum
    else:
        y = np.zeros(n)
    rms = np.sqrt(np.mean(y ** 2)) + 1e-12
    return y / rms

def apply_reverb(x, rng):
    rt = rng.uniform(0.10, 0.45)
    n = int(rt * SR)
    ir = rng.standard_normal(n) * np.exp(-3.0 * np.arange(n) / n * (0.45 / rt))
    wet = rng.uniform(0.2, 0.5)
    y = np.convolve(x, ir)[:len(x)]
    y = y / (np.max(np.abs(y)) + 1e-9) * (np.max(np.abs(x)) + 1e-9)
    return (1 - wet) * x + wet * y

def apply_eq(x, rng):
    """Random spectral shaping: simulates different mics and rooms."""
    n = len(x)
    X = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1.0 / SR)
    gain = np.ones_like(freqs)
    hp = rng.uniform(80, 420)
    gain *= 1.0 / (1.0 + np.exp(-(freqs - hp) / 60.0))
    lp = rng.uniform(2600, 7500)
    gain *= 1.0 / (1.0 + np.exp((freqs - lp) / 500.0))
    tilt = rng.uniform(-0.5, 0.5)
    gain *= np.power(np.maximum(freqs, 20.0) / 1000.0, tilt)
    fc = rng.uniform(700, 2600)
    width = rng.uniform(200, 600)
    depth = rng.uniform(-0.45, 0.8)
    gain *= 1.0 + depth * np.exp(-0.5 * ((freqs - fc) / width) ** 2)
    y = np.fft.irfft(X * gain, n)
    peak = np.max(np.abs(y)) + 1e-12
    return y / peak * (np.max(np.abs(x)) + 1e-12)


def finalize(x, rng):
    if rng.random() < 0.35:
        x = apply_eq(x, rng)
    if rng.random() < 0.15:
        g = rng.uniform(1.3, 2.2)
        x = np.clip(x * g, -rng.uniform(0.7, 1.0), rng.uniform(0.7, 1.0))
    peak = np.max(np.abs(x)) + 1e-12
    if peak > 0.99:
        x = x / peak * rng.uniform(0.85, 0.99)
    return (np.clip(x, -1, 1) * 32767).astype(np.int16)

def noise_bed(rng, speech_rms=None):
    kind = rng.choice(["white", "pink", "brown", "fan", "none"],
                      p=[0.18, 0.22, 0.22, 0.23, 0.15])
    bed = make_noise(kind, CLIP, rng)
    room = rng.uniform(0.006, 0.045)
    if speech_rms is None:
        return bed * rng.uniform(0.004, 0.10)
    snr = rng.choice([np.inf, 26, 18, 12, 7, 2], p=[0.25, 0.2, 0.2, 0.17, 0.12, 0.06])
    if np.isinf(snr):
        return bed * room
    return bed * max(speech_rms / (10 ** (snr / 20.0)), room * 0.5)

def build_pos_clip(raw, rng):
    phrase = resample_speed(raw, rng.uniform(0.85, 1.18), rng)
    if rng.random() < 0.5:
        phrase = apply_reverb(phrase, rng)
    target_rms = rng.uniform(0.07, 0.30)
    phrase = phrase / (np.sqrt(np.mean(phrase ** 2)) + 1e-12) * target_rms
    clip = noise_bed(rng, speech_rms=target_rms)
    tail = rng.uniform(0.08, 0.55)
    end = CLIP - int(tail * SR)
    start = end - len(phrase)
    if start < 0:
        phrase = phrase[-start:]
        start = 0
        end = len(phrase)
    clip[start:end] += phrase[:end - start]
    return finalize(clip, rng), start / SR, end / SR

def build_neg_clip(raw, rng):
    speech = resample_speed(raw, rng.uniform(0.88, 1.15), rng)
    if rng.random() < 0.5:
        speech = apply_reverb(speech, rng)
    target_rms = rng.uniform(0.07, 0.30)
    speech = speech / (np.sqrt(np.mean(speech ** 2)) + 1e-12) * target_rms
    clip = noise_bed(rng, speech_rms=target_rms)
    if len(speech) >= CLIP:
        off = rng.integers(0, len(speech) - CLIP + 1)
        clip += speech[off:off + CLIP]
    else:
        off = rng.integers(0, CLIP - len(speech) + 1)
        clip[off:off + len(speech)] += speech
    return finalize(clip, rng)

_AF = None
def worker_init():
    global _AF
    from openwakeword.utils import AudioFeatures
    _AF = AudioFeatures()

def windows_for_clip(clip, phrase_span):
    emb = _AF._get_embeddings(clip)
    spec = _AF._get_melspectrogram(clip)
    fr = spec.shape[0] / (len(clip) / SR)
    out = []
    for e in range(WIN - 1, emb.shape[0]):
        w = emb[e - WIN + 1:e + 1].reshape(-1).astype(np.float32)
        w_end = (EMB_STEP_FRAMES * e + EMB_WIN_FRAMES) / fr
        w_start = (EMB_STEP_FRAMES * (e - WIN + 1)) / fr
        if phrase_span is None:
            out.append((w, 0))
        else:
            ps, pe = phrase_span
            if w_end >= pe and w_end <= pe + 0.40 and w_start <= ps + 0.10:
                out.append((w, 1))
            elif w_end <= pe - 0.28:
                out.append((w, 0))
    return out

def process(job):
    kind, gid, path, variants, cap, hard, seed = job
    rng = np.random.default_rng(seed)
    raw = load_wav(path) if path else None
    Xs, ys, gs, hs = [], [], [], []
    for v in range(variants):
        if kind == "pos":
            clip, ps, pe = build_pos_clip(raw, rng)
            wins = windows_for_clip(clip, (ps, pe))
        elif kind == "neg":
            clip = build_neg_clip(raw, rng)
            wins = windows_for_clip(clip, None)
            rng.shuffle(wins)
            wins = wins[:cap]
        else:
            bed_kind = ["white", "pink", "brown", "fan"][v % 4]
            bed = make_noise(bed_kind, CLIP, rng) * rng.uniform(0.004, 0.12)
            clip = finalize(bed, rng)
            wins = windows_for_clip(clip, None)
            rng.shuffle(wins)
            wins = wins[:cap]
        for (w, y) in wins:
            Xs.append(w); ys.append(y); gs.append(gid); hs.append(hard)
    return Xs, ys, gs, hs

def main():
    with open(DATA + "/manifest.json") as f:
        manifest = json.load(f)
    jobs = []
    seed = 1000
    for m in manifest:
        path = os.path.join(DATA, "pos16" if m["kind"] == "pos" else "neg16",
                            "%04d.wav" % m["idx"])
        if m["kind"] == "neg" and m["text"] in HARD2_TEXTS:
            hard = 2
        elif m["kind"] == "neg" and m["text"] in HARD_TEXTS:
            hard = 1
        else:
            hard = 0
        if m["kind"] == "pos":
            variants, cap = (10, 8) if m["idx"] < 1000 else (6, 8)
        elif hard:
            variants, cap = (6, 3) if m["idx"] < 5000 else (4, 3)
        else:
            variants, cap = 4, 4
        gid = ("p" if m["kind"] == "pos" else "n") + str(m["idx"])
        jobs.append((m["kind"], gid, path, variants, cap, hard, seed)); seed += 1
    for i in range(350):
        jobs.append(("noise", "z%d" % i, None, 1, 6, 0, seed)); seed += 1
    print("jobs:", len(jobs), flush=True)
    Xs, ys, gs, hs = [], [], [], []
    with Pool(4, initializer=worker_init) as pool:
        for i, (xs, ylist, glist, hlist) in enumerate(pool.imap_unordered(process, jobs, chunksize=8)):
            Xs.extend(xs); ys.extend(ylist); gs.extend(glist); hs.extend(hlist)
            if i % 600 == 0:
                print("done", i, "windows so far", len(ys), flush=True)
    X = np.stack(Xs).astype(np.float32)
    y = np.array(ys, dtype=np.int64)
    g = np.array(gs)
    h = np.array(hs, dtype=np.int64)
    print("dataset:", X.shape, "pos", int(y.sum()), "neg", int((y == 0).sum()),
          "hard neg windows", int(h.sum()), flush=True)
    np.savez(HOME + "/wake-custom/dataset.npz", X=X, y=y, g=g, hard=h)
    print("saved dataset.npz", flush=True)

if __name__ == "__main__":
    main()
