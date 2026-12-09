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

POS_MAIN = "ヘイミューズ"
POS_VARIANTS = ["ヘイ、ミューズ", "へいみゅーず", "ヘイミューズ！"]
NEG_SENTENCES = [
    "おはようございます", "こんにちは", "こんばんは", "ありがとうございます",
    "おやすみなさい", "いただきます", "ごちそうさまでした", "お疲れ様です",
    "いってきます", "ただいま", "明日の天気を教えて", "今日の予定は",
    "音楽をかけて", "電気を消して", "タイマーを3分にセットして",
    "ニュースを聞かせて", "今何時", "アラームを止めて", "メモを追加して",
    "電話をかけて", "少し静かにして", "音量を上げて", "電車が遅れている",
    "今日は暑いですね", "会議は3時からです", "牛乳を買い忘れた",
    "猫が寝ている", "窓を開けてもいいですか", "明日は雨が降りそうです",
    "駅まで歩いて10分です", "この本は面白かった", "宿題が終わらない",
    "電池が切れそう", "コーヒーをもう一杯ください", "映画は明日見に行きます",
    "傘を持っていくのを忘れた", "部屋を掃除しなきゃ", "電話が鳴っている",
    "お腹が空きました", "今日は早く寝ます", "来週の月曜日は休みです",
    "写真を撮ってもらえますか", "道が混んでいます", "新しい靴を買いました",
    "彼の名前を思い出せない", "水を一杯ください", "テレビの音が大きい",
    "鍵をどこに置いたかな", "メールを送っておきました", "明日の朝は早いです",
    "この歌が好きです", "公園で犬が走っている", "夕ご飯は何にしよう",
    "洗濯物を取り込んで", "エアコンをつけて", "寒くなってきました",
    "信号が赤になった", "バスが来ました", "財布を忘れました",
    "眼鏡が見つからない", "今日はいい天気ですね", "山田さんから電話がありました",
    "レポートを提出しました", "会議室を予約して", "プリンターの紙が切れた",
    "もう少しで着きます", "荷物が届きました", "子供が笑っている",
    "鳥の声が聞こえます", "海が見える部屋", "雪が降ってきました",
    "すみません、もう一度お願いします", "はい", "わかりました",
    "あのさ、ミューズって何だっけ", "昨日のニュース見た", "ミューズリーを食べた",
    "ヘイって英語で何だっけ", "明日の会議の資料を作って", "週末はどこかに出かけたい",
]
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
    random.seed(1234)
    os.makedirs(DATA + "/pos_raw", exist_ok=True)
    os.makedirs(DATA + "/neg_raw", exist_ok=True)
    jobs = []
    idx = 0
    for vname in VOICES:
        for fm in (-6, -3, 0, 3, 6):
            for rate in (0.85, 1.0, 1.15, 1.3):
                jobs.append(("pos", idx, POS_MAIN, vname, fm, rate)); idx += 1
    for text in POS_VARIANTS:
        for vname in VOICES:
            for fm in (-3, 0, 3):
                for rate in (0.9, 1.0, 1.2):
                    jobs.append(("pos", idx, text, vname, fm, rate)); idx += 1
    nidx = 0
    combos = [(v, fm, r) for v in VOICES for fm in (-3, 0, 3) for r in (0.9, 1.0, 1.15)]
    for text in NEG_SENTENCES:
        for (vname, fm, rate) in random.sample(combos, 10):
            jobs.append(("neg", nidx, text, vname, fm, rate)); nidx += 1
    for text in NEG_HARD:
        for (vname, fm, rate) in random.sample(combos, 16):
            jobs.append(("neg", nidx, text, vname, fm, rate)); nidx += 1
    print("total jobs:", len(jobs), flush=True)
    with Pool(4) as pool:
        results = pool.map(render, jobs)
    ok = [r for r in results if r[6]]
    print("rendered ok:", len(ok), "of", len(results), flush=True)
    manifest = [{"kind": r[0], "idx": r[1], "text": r[2], "voice": r[3],
                 "fm": r[4], "rate": r[5]} for r in ok]
    with open(DATA + "/manifest.json", "w") as f:
        json.dump(manifest, f, ensure_ascii=False)
    print("manifest written", flush=True)

if __name__ == "__main__":
    main()
