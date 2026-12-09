# Muse Linux Speaker

手元の Linux PC を、自分の Muse（パーソナルエージェント）に話しかけるための
スマートスピーカーにするためのインストーラです。

公式の **Muse Gadget SDK（Linux Device SDK）** を土台にしていて、
中身は素のモデルではなく、記憶と人格を持った「自分の Muse」本人につながります。

## できること

- 「Hey Muse」と話しかけて用件を言うと、PC 内で文字起こしされて
  Muse にメッセージとして届く（**音声入力モード**、デフォルト）
- アカウントで音声通話が解放されていれば、リアルタイム音声通話もできる
  （**通話モード**、`MODE=call`。未解放のアカウントでは通話開始が
  HTTP 404 で拒否される。その場合は音声入力モードを使う）
- 1回話すごとに自動で待機状態に戻る（常駐）
- PC を再起動しても、接続と待機リスナーが自動で立ち上がる
- 監視タイマーがリスナーとデーモンを5分おきに確認し、落ちたときと
  復旧したときだけアラートメールを送る（後述「監視とアラート」）
- ついでに、その PC のシェル操作やファイル読み書きも Muse に頼めるようになる
  （＝ Muse がその PC で、インストールしたアカウントと同じ権限を持つ）

## 仕組み

```
[マイク] → Linux PC ──(常駐リスナー: ウェイクワード検出はローカル)──┐
[スピーカー] ← Linux PC ←──(音声通話: Muse 本体はクラウド側)────────┤
                                                                      │
        musegadget サービス (systemd) ── 常駐接続 ── 自分の Muse (ECHO)
        muse-speaker サービス (systemd ユーザー) ── ウェイクワード待機
```

常駐は2層構造です。

1. **接続の常駐**：公式 SDK の `musegadget` サービスが systemd で常駐し、
   再起動後も Muse への接続を維持する（標準機能）
2. **ウェイクワード待機の常駐**：`musegadget voice-call --live --wake-word` は
   通常サービスとは別のプロセスなので、本リポジトリが systemd ユーザー
   サービスとして常駐化する（+ linger でログイン前から起動）

## 前提条件

| 項目 | 要件 |
|---|---|
| OS | Debian 11+ / Ubuntu 22.04+（他に Arch / Fedora / openSUSE / Gentoo / Chimera も SDK 対応） |
| Bluetooth | ペアリングにのみ必要（LE）。対象 PC に無くても、Bluetooth のある別マシンでペアリングして状態を移す方法がある（[docs/no-bluetooth.md](docs/no-bluetooth.md)）。USB ドングルでも可 |
| Python | 3.9+ |
| 権限 | sudo が使えるアカウント |
| その他 | git、curl、マイク、スピーカー |
| アカウント | Muse アプリ（スマホ）、gadgets.muse.ai の SDK トークン |

## インストール

```bash
git clone <this-repo> muse-linux-speaker
cd muse-linux-speaker
./install.sh
```

`install.sh` がやること：

1. 前提チェック（OS / Python / Bluetooth / systemd）
2. SDK トークンの入力（https://gadgets.muse.ai の Account > SDK tokens で発行。
   トークンはこの PC の `/var/lib/musegadget/sdk_token` に root のみ読める形で保存され、
   このリポジトリには含まれない）
3. 公式 SDK インストーラの実行
   - **この途中でペアリングが開く（10分間）** ので、スマホの Muse アプリで
     設定 → デバイス → 開発者モード ON → デバイス追加 → `MuseGadgetXXXXXX` を選択
4. 音声機能とウェイクワードライブラリのセットアップ
5. 設定ファイルの作成（VM ID など）
6. 待機リスナーの systemd ユーザーサービス登録と起動

再実行しても安全です（冪等）。

### VM ID について

音声クライアントは接続先の Muse VM ID（exact leased VM ID）を必要とします。
インストール時に分からなければ空欄のまま進め、あとから
`~/.config/muse-speaker/config.env` の `VM_ID` に記入して
`systemctl --user restart muse-speaker` してください。

## 使い方

- 音声入力モード（デフォルト）：「Hey Muse」と言うと合図（「はい」の
  声、無ければチャイム）が返るので、それを聞いてから用件を話す。
  話し終わると（1.2 秒の無音で判定）PC 内の Whisper が文字起こしし、
  `musegadget send-user-msg` で Muse に届く。返事はチャットの
  テキストで返ってくる。文字起こし中は小さな処理音が鳴り、
  聞き取れなかったときは「もう一度お願いします」と促してもう1回だけ
  ウェイクワードなしで聞き直す
- 通話モード（`MODE=call`）：「Hey Muse」で通話開始。
  終わるときはそのまま黙る（無音 45 秒で終了）か、クライアントのタイマに従う
- 状態確認：`./doctor.sh`
- ログ：`journalctl --user -u muse-speaker -f`

## 設定

`~/.config/muse-speaker/config.env`：

| キー | 意味 |
|---|---|
| `MODE` | `input`（音声入力、デフォルト）/ `call`（音声通話） |
| `WHISPER_MODEL` | 音声入力モードの文字起こしモデル `tiny` / `base` / `small` / `medium`（大きいほど日本語が正確だが CPU では遅い） |
| `VM_ID` | 接続先の Muse VM ID（`MODE=call` のとき必須） |
| `WAKE_SENSITIVITY` | ウェイクワード感度 `low` / `default` / `high` |
| `WAKE_DETECTOR` | ウェイクワード検出器 `both`（デフォルト：日本語TTS学習の独自検出器とSDK検出器のどちらかで発火）/ `custom`（独自のみ）/ `sdk`（SDKのみ）。独自検出器のモデルは `wake-model/` からインストールされる |
| `MIC_THRESHOLD` | 通話モードのマイク入力の RMS しきい値（0 = 無効、0〜32767） |
| `ACK_MODE` | ウェイクワード検知直後の合図 `voice`（「はい」の声、デフォルト）/ `beep`（チャイム）/ `off` |
| `RETRY_MODE` | 聞き取れなかったときの促し `voice`（デフォルト）/ `beep` / `off` |
| `THINKING_SOUND` | 文字起こし中の処理音 `on`（デフォルト）/ `off` |
| `ALERT_EMAIL` | 異常・復旧アラートの送信先メールアドレス |

変更後は `systemctl --user restart muse-speaker`。

## 監視とアラート

`muse-speaker-monitor.timer`（systemd ユーザータイマー）が5分おきに
`monitor.py` を実行し、次を確認します。

- 待機リスナー（`muse-speaker` ユーザーサービス）
- SDK デーモン（`musegadget` システムサービス）

状態が変わったときだけ（異常になったとき・復旧したとき各1回）、
`ALERT_EMAIL` 宛にメールを送ります。異常時のメールにはリスナーの
直近ログも添えられます。PC 自体の電源が落ちている場合はメールも
送れないため、その検知は別途の仕組み（週1チェック等）と併用する
想定です。

メール送信には `~/.config/muse-speaker/smtp.env` が必要です
（`install.sh` の途中で設定するか、あとから手で作成。権限 600）:

```
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=your.address@gmail.com
SMTP_PASS=<app password>
SMTP_FROM=your.address@gmail.com
```

Gmail の場合は通常のパスワードではなくアプリパスワードを使って
ください。`smtp.env` が無い間も監視と状態記録は動き、設定後に
未送信のアラートが送られます。

意図的にリスナーを止めた場合も「異常」として通知されます。

## アンインストール

```bash
./uninstall.sh
```

待機リスナーを止めて削除します。SDK 本体の削除方法もその最後に案内されます。

## 注意

- ペアリングすると Muse はその PC で **インストールしたアカウントと同じ権限**
  でコマンド実行・ファイル読み書きができます。自分の PC で使う前提の設計です。
- ペアリングは信頼できるネットワークで行ってください
  （コミュニティデバイスのため製造者検証がありません）。
- ウェイクワード検出はローカルで動き、待機中の音声は外に送られません。
  検出後に始まる通話の音声は Muse に送られます。
- 公式 SDK 自体が「ハッカー向け・自己責任」と明言している実験的な仕組みです。

## 参考

- Muse Gadget SDK: https://github.com/facebookincubator/muse-gadget-sdk
- SDK トークン発行: https://gadgets.muse.ai
- 設計書: 「Linux Muse スマートスピーカー化 設計書」（別紙 PDF）
