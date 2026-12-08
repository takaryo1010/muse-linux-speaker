# Bluetooth が無い PC で使う方法

対象の Linux PC に Bluetooth が無くても使えます。

## なぜ可能か

Bluetooth LE が必要なのは **最初のペアリングの握手だけ** です。
ペアリング情報（`/var/lib/musegadget/pairing.json`）ができてしまえば、
その後の通信はネットワーク経由（Noise セッション）で行われ、
ペアリングは「どのマシンで握手したか」ではなくデバイスの identity に紐づきます。

つまり、**Bluetooth のある別のマシンで一度だけペアリングして、
状態ファイルを対象 PC にコピーすればよい**、というのが要点です。
これは Muse Gadget SDK 公式リポジトリのコミュニティ導入ノート
（Raspberry Pi 2 / Bluetooth 無しボードの事例）で実証されている手順です。

## 前提

- ペアリング専用マシンが1台必要（Bluetooth LE 搭載で、Linux が動くこと）
  - Windows PC しか無い場合は、その PC を **Ubuntu のライブ USB で一時的に
    Linux 起動** するのが一番素直です（Windows 本体には何もインストールされません）
  - WSL2 を使う方法もあります（後述）。usbipd-win で内蔵 Bluetooth を
    WSL2 に渡す形になり、相性が出ることもあるので、その場合はライブ USB に切り替えてください
- 対象 PC とペアリングマシンの間でファイルを運ぶ手段
  （SSH が使えるのが楽。USB メモリでも可）

## 手順

### 1. 対象 PC（Bluetooth 無し）で導入だけ済ませる

```bash
./install.sh
```

Bluetooth が無いことを検出して、ペアリング無し（`--no-pair`）で導入されます。
この時点でデバイスの identity（`identity.json`）が作られます。
`sudo musegadget info` で BLE 名（`MuseGadgetXXXXXX`）を控えておいてください。

### 2. identity をペアリングマシンへコピー

ペアリングマシン（Linux 起動中）で：

```bash
sudo mkdir -m 0700 /var/lib/musegadget
ssh USER@TARGET 'sudo tar -C /var/lib/musegadget -cf - identity.json sdk_token' \
  | sudo tar -C /var/lib/musegadget -xf -
```

先に identity を渡すことで、スマホのアプリは「対象 PC のデバイス」として
ペアリングします（別のデバイスが新規に作られません）。

### 3. ペアリングマシンで SDK を導入し、ペアリングする

```bash
git clone https://github.com/facebookincubator/muse-gadget-sdk
cd muse-gadget-sdk/linux
bash install.sh --from . --yes
```

導入の最後にペアリング受付（10分間）が開くので、スマホの Muse アプリで：

1. 設定 → デバイス → 開発者モードを ON
2. 設定 → デバイス → デバイス追加（+）
3. `MuseGadgetXXXXXX` を選んで進む（コミュニティデバイスの警告は想定内）

終わったら確認して、ペアリングマシン側のサービスを止めます
（同じ identity を2台で同時に生かさないため）：

```bash
sudo musegadget info    # paired: yes になっていること
sudo systemctl disable --now musegadget
```

### 4. ペアリング情報を対象 PC へ戻す

対象 PC で：

```bash
ssh USER@PAIRING-HOST 'sudo tar -C /var/lib/musegadget -cf - identity.json pairing.json sdk_token' \
  | sudo tar -C /var/lib/musegadget -xf -
sudo systemctl restart musegadget
```

### 5. 確認と後始末

対象 PC で：

```bash
sudo musegadget doctor
```

Pairing / SDK token / Service / Muse API が OK、Bluetooth が WARN なら正常です
（Bluetooth はペアリング専用なので WARN が正しい状態）。

ペアリングマシン側のローカルなペアリング情報は消しておきます
（対象 PC のペアリングは維持されます）：

```bash
sudo musegadget unpair
```

## WSL2 をペアリングマシンにする場合

Windows PC の内蔵 Bluetooth を、usbipd-win で WSL2 に「貸して」使います。

注意点：

- 貸している間、**Windows 側では Bluetooth が使えなくなります**
  （Bluetooth マウス・キーボードは切れます。有線かタッチパッドを用意）
- WSL2 を閉じると状態ファイルごと消える環境ではないものの、
  ペアリング後は速やかに状態ファイルを対象 PC へコピーしてください
- アダプタやカーネルの相性で `bluetoothctl` にコントローラが出てこない
  ことがあります。その時はライブ USB に切り替えるのが確実です

手順（「ペアリングマシン」が WSL2 になる以外は本文の手順 2〜4 と同じ）：

1. Windows 側（管理者 PowerShell）で usbipd-win を入れる：
   `winget install --id dorssel.usbipd-win`
2. WSL2 の Ubuntu で systemd を有効化（`/etc/wsl.conf` に
   `[boot]` / `systemd=true`）→ PowerShell で `wsl --shutdown` して入れ直し、
   BlueZ 等を入れる： `sudo apt install -y bluez usbutils git`
3. Windows 側で Bluetooth アダプタの BUSID を確認して WSL2 に接続：
   `usbipd list` → `usbipd bind --busid <BUSID>` → `usbipd attach --wsl --busid <BUSID>`
4. WSL2 側で `bluetoothctl show` にコントローラが出ることを確認し、
   `sudo systemctl enable --now bluetooth`
5. identity の受け渡し：対象 PC で
   `sudo tar -C /var/lib/musegadget -czf muse-identity.tar.gz identity.json sdk_token`
   を作り、Windows の Downloads 等へ運んで、WSL2 で
   `sudo mkdir -m 0700 /var/lib/musegadget` のうえ
   `/mnt/c/Users/<ユーザー名>/Downloads/` から展開するのが簡単
6. 本文の手順 3（導入とペアリング）→ 手順 4（状態を対象 PC へ戻す）を実施。
   戻す時も tar を作って `/mnt/c/...` 経由で運ぶと楽
7. 終わったら WSL2 側で `sudo musegadget unpair`、
   Windows 側で `usbipd detach --busid <BUSID>` して Bluetooth を Windows に戻す

## 制約

- 再ペアリングが必要になったら、その都度 Bluetooth マシンが必要です。
  ペアリングマシン側の `identity.json` は消さずに残しておいてください
- 同じ identity のサービスを2台で同時に動かさないこと
  （制御セッションが競合します）

## 参考

- 公式コミュニティノート:
  https://github.com/facebookincubator/muse-gadget-sdk/blob/main/linux/docs/raspberry-pi-2-headless.md
