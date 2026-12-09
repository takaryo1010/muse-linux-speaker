import json, os, random, subprocess
from multiprocessing import Pool

HOME = os.path.expanduser("~")
DIC = "/var/lib/mecab/dic/open-jtalk/naist-jdic"
VOICES = {
    "nitech": "/usr/share/hts-voice/nitech-jp-atr503-m001/nitech_jp_atr503_m001.htsvoice",
    "neutral": HOME + "/.local/share/muse-speaker/hts-voice/tohoku-f01/tohoku-f01-neutral.htsvoice",
    "happy": HOME + "/.local/share/muse-speaker/hts-voice/tohoku-f01/tohoku-f01-happy.htsvoice",
    "sad": HOME + "/.local/share/muse-speaker/hts-voice/tohoku-f01/tohoku-f01-sad.htsvoice",
    "angry": HOME + "/.local/share/muse-speaker/hts-voice/tohoku-f01/tohoku-f01-angry.htsvoice",
}
DATA = HOME + "/wake-custom/data"
POS_TEXTS = ["ヘイミューズ", "ヘイ、ミューズ", "へいみゅーず", "ヘイミューズ！"]
NEG_HARD = [
    "ヘイ", "ミューズ", "ヘイ、ニュースを見せて", "エイミューズ",
    "ヘイミュージック", "ネイミューズ", "ヘイ、ユーチューブを開いて",
    "ミューズの曲をかけて", "ヘイミュージ", "ヘイミュース", "ヘイリー",
    "メイミューズ", "ヘイ、ミスター", "ヘイ、ミルクを買って", "デイミューズ",
    "ヘイ、そこの君", "ミューズって何", "ヘイジュード", "セイミューズ",
]

def render(job):
    kind, idx, text, vname, fm, rate = job
    outdir = os.path.join(DATA, "pos_raw" if kind == "pos" else "neg_raw")
    out = os.path.join(outdir, "%04d.wav" % idx)
    cmd = ["open_jtalk", "-x", DIC, "-m", VOICES[vname], "-fm", str(fm),
           "-r", str(rate), "-ow", out]
    try:
        subprocess.run(cmd, input=text.encode("utf-8"), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        return (kind, idx, text, vname, fm, rate, True)
    except Exception:
        return (kind, idx, text, vname, fm, rate, False)

def main():
    jobs = []
    idx = 1000
    for text in POS_TEXTS:
        for vname in VOICES:
            for fm in (-6, -3, 0, 3, 6):
                for rate in (0.8, 0.9, 1.0, 1.1, 1.2, 1.35):
                    jobs.append(("pos", idx, text, vname, fm, rate)); idx += 1
    nidx = 5000
    for text in NEG_HARD:
        for vname in VOICES:
            for fm in (-6, -3, 0, 3, 6):
                for rate in (0.85, 1.0, 1.15, 1.3):
                    jobs.append(("neg", nidx, text, vname, fm, rate)); nidx += 1
    print("total jobs:", len(jobs), flush=True)
    with Pool(4) as pool:
        results = pool.map(render, jobs)
    ok = [r for r in results if r[6]]
    print("rendered ok:", len(ok), "of", len(results), flush=True)
    with open(DATA + "/manifest.json") as f:
        manifest = json.load(f)
    manifest += [{"kind": r[0], "idx": r[1], "text": r[2], "voice": r[3],
                  "fm": r[4], "rate": r[5]} for r in ok]
    with open(DATA + "/manifest.json", "w") as f:
        json.dump(manifest, f, ensure_ascii=False)
    print("manifest now", len(manifest), flush=True)

if __name__ == "__main__":
    main()
