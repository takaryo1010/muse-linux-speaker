#!/usr/bin/env bash
# Muse Linux Speaker - installer
#
# Turns a Linux PC into a "Hey Muse" smart speaker for your own Muse,
# using the official Muse Gadget SDK (Linux Device SDK).
#
# What this script does:
#   1. Preflight checks (OS, Python, Bluetooth LE, systemd)
#   2. Installs the official Muse Gadget Linux SDK (musegadget service)
#      -> during this step, pairing opens for 10 minutes; pair from the
#         Muse app on your phone (Settings > Devices > Developer mode).
#   3. Installs the voice extra + wake word library (from the SDK repo)
#   4. Writes your config (~/.config/muse-speaker/config.env)
#   5. Installs a systemd *user* service that keeps the wake-word
#      listener resident, and enables linger so it starts at boot.
#
# Re-running this script is safe (idempotent).
set -euo pipefail

SDK_REPO_URL="https://github.com/facebookincubator/muse-gadget-sdk.git"
SDK_INSTALL_URL="https://raw.githubusercontent.com/facebookincubator/muse-gadget-sdk/main/linux/install.sh"

CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/muse-speaker"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/muse-speaker"
CONFIG_FILE="$CONFIG_DIR/config.env"
SDK_CLONE="$DATA_DIR/muse-gadget-sdk"

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
warn() { printf '\033[33m!! %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- preflight
say "Preflight checks"

[ "$(uname -s)" = "Linux" ] || die "This installer is for Linux only."

command -v systemctl >/dev/null || die "systemd not found. The Muse Gadget SDK needs systemd (or OpenRC on Gentoo/Chimera)."

if command -v python3 >/dev/null; then
  PY_OK=$(python3 -c 'import sys; print(1 if sys.version_info >= (3, 9) else 0)')
  [ "$PY_OK" = "1" ] || die "Python 3.9 or later is required."
else
  die "python3 not found. Install Python 3.9+ first."
fi

if [ -r /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  echo "Detected OS: ${PRETTY_NAME:-unknown}"
  case "${ID:-}" in
    debian|ubuntu|raspbian) : ;;
    arch|fedora|opensuse*|gentoo|chimera) : ;;
    *) warn "Unlisted distro (${ID:-unknown}). The SDK officially supports Debian 11+, Ubuntu 22.04+, Arch, Fedora, openSUSE, Gentoo, Chimera. Continuing anyway." ;;
  esac
fi

# Bluetooth LE is used only for the pairing handshake. Without an adapter
# we install with --no-pair and pair later on another machine that has
# Bluetooth (the pairing state can be copied over). See docs/no-bluetooth.md.
NO_PAIR=0
if command -v bluetoothctl >/dev/null && timeout 5 bluetoothctl show >/dev/null 2>&1; then
  echo "Bluetooth adapter: found"
elif [ -d /sys/class/bluetooth ] && [ -n "$(ls -A /sys/class/bluetooth 2>/dev/null)" ]; then
  echo "Bluetooth adapter: found (sysfs)"
else
  NO_PAIR=1
  warn "No Bluetooth adapter found. Installing without pairing."
  warn "Pair later on a machine with Bluetooth LE - see docs/no-bluetooth.md."
fi

command -v git >/dev/null || die "git not found. Install git first."
command -v curl >/dev/null || die "curl not found. Install curl first."

mkdir -p "$CONFIG_DIR" "$DATA_DIR"

# ---------------------------------------------------------------- SDK token
say "Muse Gadget SDK token"
if command -v musegadget >/dev/null 2>&1 || [ -d /opt/musegadget ]; then
  echo "Muse Gadget SDK already installed; the token is not needed again."
  MUSE_SDK_TOKEN="${MUSE_SDK_TOKEN:-already-installed}"
elif [ -z "${MUSE_SDK_TOKEN:-}" ]; then
  echo "Get a token at https://gadgets.muse.ai  (Account > SDK tokens),"
  echo "and read the Gadget SDK Terms there before continuing."
  read -rsp "Paste your SDK token (mgst_...): " MUSE_SDK_TOKEN; echo
fi
[ -n "$MUSE_SDK_TOKEN" ] || die "Empty SDK token."

# ------------------------------------------------------- official SDK setup
if command -v musegadget >/dev/null 2>&1 || [ -d /opt/musegadget ]; then
  echo "Muse Gadget SDK already installed; skipping base install."
else
  say "Installing the official Muse Gadget Linux SDK"
  INSTALL_ARGS=(--sdk-token "$MUSE_SDK_TOKEN")
  if [ "$NO_PAIR" = "1" ]; then
    INSTALL_ARGS+=(--no-pair)
    echo "Pairing is skipped on this machine (no Bluetooth). See docs/no-bluetooth.md."
  else
    cat <<'EOF'

>>> PAIRING HAPPENS DURING THIS STEP <<<
The installer opens Bluetooth pairing for 10 minutes at the end.
On your phone, in the Muse app:
  1. Settings > Devices > turn ON "Developer mode"
  2. Settings > Devices > Add Device (the + icon)
  3. Pick the device named "MuseGadgetXXXXXX" and continue
     (a "community device" warning is expected - it is your own PC).

EOF
    read -rp "Press Enter when you are ready to start pairing... " _
  fi
  TMP_INSTALL="$(mktemp)"
  curl -fsSL "$SDK_INSTALL_URL" -o "$TMP_INSTALL"
  echo "Downloaded the official installer to $TMP_INSTALL - review it if you like."
  bash "$TMP_INSTALL" "${INSTALL_ARGS[@]}"
  rm -f "$TMP_INSTALL"
fi

# ------------------------------------------- pairing store read access (ACL)
# The voice client runs as your user, but the pairing store lives in
# /var/lib/musegadget (root-owned). The daemon owns and refreshes the
# credentials; the client only reads them. Grant read access with ACLs so
# the wake word listener can start.
if [ -d /var/lib/musegadget ]; then
  say "Granting your user read access to the pairing store"
  ME="$(id -un)"
  if command -v setfacl >/dev/null; then
    sudo setfacl -m "u:$ME:rx" /var/lib/musegadget
    sudo setfacl -d -m "u:$ME:r" /var/lib/musegadget
    for f in pairing.json sdk_token identity.json; do
      if [ -e "/var/lib/musegadget/$f" ]; then
        sudo setfacl -m "u:$ME:r" "/var/lib/musegadget/$f"
      fi
    done
  else
    warn "setfacl not found (install the 'acl' package), then run:"
    warn "  sudo setfacl -m u:$ME:rx /var/lib/musegadget"
    warn "  sudo setfacl -d -m u:$ME:r /var/lib/musegadget"
    warn "  sudo setfacl -m u:$ME:r /var/lib/musegadget/pairing.json /var/lib/musegadget/sdk_token /var/lib/musegadget/identity.json"
  fi
fi

# ------------------------------------------------------------ voice + wake
say "Installing voice support and the Hey Muse wake word"

# System libraries: PortAudio (live mic/speaker) and Opus (media).
if command -v apt-get >/dev/null; then
  sudo apt-get update -qq
  sudo apt-get install -y -qq libportaudio2 portaudio19-dev libopus0 git build-essential cmake || \
    warn "Some system packages failed to install; voice setup may need manual fixes."
fi

if [ ! -d "$SDK_CLONE/.git" ]; then
  git clone --depth 1 "$SDK_REPO_URL" "$SDK_CLONE"
else
  git -C "$SDK_CLONE" pull --ff-only || warn "Could not update the SDK clone; using the existing copy."
fi

# The wake word setup builds libmuse_wakeword.so and installs the voice
# extra into linux/.venv-wakeword inside the SDK clone.
(
  cd "$SDK_CLONE"
  bash linux/wakeword/setup.sh --reuse-venv --dry-run
  bash linux/wakeword/setup.sh --reuse-venv --install-system-packages
)

VENV_MUSEGADGET="$SDK_CLONE/linux/.venv-wakeword/bin/musegadget"
[ -x "$VENV_MUSEGADGET" ] || die "Wake word setup did not produce $VENV_MUSEGADGET"

# Voice input mode (the default) transcribes locally with faster-whisper
# and delivers the text with `musegadget send-user-msg`; it does not use
# the realtime voice call, so it also works on accounts where voice calls
# are not enabled. Install faster-whisper into the same venv and copy the
# listener script next to the SDK clone.
say "Installing voice input support (faster-whisper)"
VENV_PY="$SDK_CLONE/linux/.venv-wakeword/bin/python"
if "$VENV_PY" -c "import faster_whisper" 2>/dev/null; then
  echo "faster-whisper already installed."
elif command -v uv >/dev/null; then
  uv pip install --python "$VENV_PY" faster-whisper || \
    warn "faster-whisper install failed; voice input mode needs it (call mode still works)."
elif [ -x "$SDK_CLONE/linux/.venv-wakeword/bin/pip" ]; then
  "$SDK_CLONE/linux/.venv-wakeword/bin/pip" install faster-whisper || \
    warn "faster-whisper install failed; voice input mode needs it (call mode still works)."
else
  warn "No uv or pip for the wake word venv; install faster-whisper into it manually for voice input mode."
fi
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cp "$REPO_DIR/voice-input.py" "$DATA_DIR/voice-input.py"
cp "$REPO_DIR/speak.py" "$DATA_DIR/speak.py"
cp "$REPO_DIR/monitor.py" "$DATA_DIR/monitor.py"

# Custom wake word model (trained on synthetic Japanese TTS samples of
# the phrase; see tools/wake-training/). Used when WAKE_DETECTOR is
# "custom" or "both" (the default).
if [ -d "$REPO_DIR/wake-model" ]; then
  mkdir -p "$DATA_DIR/wake-model"
  cp "$REPO_DIR/wake-model/"* "$DATA_DIR/wake-model/"
fi

# A female HTS voice (tohoku-f01, Tohoku University) is easier to
# hear than the stock male voice. Fetched into the data dir, no sudo.
if ! ls "$DATA_DIR"/hts-voice/*/*.htsvoice >/dev/null 2>&1; then
  if curl -fsSL -o /tmp/tohoku-f01.zip \
      https://github.com/icn-lab/htsvoice-tohoku-f01/archive/refs/heads/master.zip; then
    mkdir -p "$DATA_DIR/hts-voice"
    ( cd /tmp && rm -rf htsvoice-tohoku-f01-master && \
      unzip -qo tohoku-f01.zip && \
      cp -r htsvoice-tohoku-f01-master "$DATA_DIR/hts-voice/tohoku-f01" ) || \
      warn "Female voice extraction failed; the male voice will be used."
  fi
fi

# Open JTalk powers the spoken replies and the voice acknowledgement.
# Optional: without it the speaker falls back to chime sounds.
if ! command -v open_jtalk >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    echo "Installing Open JTalk for spoken replies (sudo)..."
    sudo apt-get install -y open-jtalk open-jtalk-mecab-naist-jdic \
      hts-voice-nitech-jp-atr503-m001 || \
      warn "Open JTalk install failed; spoken replies stay off until it is installed."
  fi
fi

# ------------------------------------------------------------------- config
say "Configuration"
VM_ID=""
WAKE_SENSITIVITY="default"
MIC_THRESHOLD="0"
MODE="input"
WHISPER_MODEL="small"
ACK_MODE="voice"
RETRY_MODE="voice"
THINKING_SOUND="on"
WAKE_GAIN="1.0"
WAKE_DETECTOR="both"
ALERT_EMAIL=""
if [ -f "$CONFIG_FILE" ]; then
  # shellcheck disable=SC1090
  . "$CONFIG_FILE"
  echo "Existing config found; keeping its values (edit $CONFIG_FILE to change)."
else
  cat <<'EOF'

The voice client needs your Muse VM ID (an exact leased VM ID).
If you do not know it yet, leave it empty for now and fill VM_ID in
  ~/.config/muse-speaker/config.env
later, then run:  systemctl --user restart muse-speaker

EOF
  read -rp "Your Muse VM ID (may be empty for now): " VM_ID
  read -rp "Wake sensitivity [low/default/high] (default: default): " WAKE_SENSITIVITY
  WAKE_SENSITIVITY="${WAKE_SENSITIVITY:-default}"
fi

umask 077
cat > "$CONFIG_FILE" <<EOF
# Muse Linux Speaker config - generated by install.sh, edit freely.
MODE=$MODE
WHISPER_MODEL=$WHISPER_MODEL
VM_ID=$VM_ID
WAKE_SENSITIVITY=$WAKE_SENSITIVITY
WAKE_GAIN=$WAKE_GAIN
WAKE_DETECTOR=$WAKE_DETECTOR
MIC_THRESHOLD=$MIC_THRESHOLD
ACK_MODE=$ACK_MODE
RETRY_MODE=$RETRY_MODE
THINKING_SOUND=$THINKING_SOUND
ALERT_EMAIL=$ALERT_EMAIL
EOF
chmod 600 "$CONFIG_FILE"

# ------------------------------------------------------------- start script
say "Installing the resident listener (systemd user service)"

cat > "$DATA_DIR/run.sh" <<'EOF'
#!/usr/bin/env bash
# Starts the Hey Muse listener using the saved config.
# MODE=input (default): wake word -> record -> local transcription -> the
#   text is sent to Muse with `musegadget send-user-msg`.
# MODE=call: the SDK's realtime voice call (needs voice calls enabled on
#   the Muse account, and VM_ID set).
set -euo pipefail
CONFIG_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/muse-speaker/config.env"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/muse-speaker"
# shellcheck disable=SC1090
. "$CONFIG_FILE"
VENV_DIR="$DATA_DIR/muse-gadget-sdk/linux/.venv-wakeword"
if [ "${MODE:-input}" = "call" ]; then
  if [ -z "${VM_ID:-}" ]; then
    echo "VM_ID is empty in $CONFIG_FILE - set it first." >&2
    exit 1
  fi
  ARGS=(voice-call --vm-id "$VM_ID" --live --wake-word --wake-sensitivity "${WAKE_SENSITIVITY:-default}")
  if [ "${MIC_THRESHOLD:-0}" != "0" ]; then
    ARGS+=(--mic-threshold "$MIC_THRESHOLD")
  fi
  exec "$VENV_DIR/bin/musegadget" "${ARGS[@]}"
else
  export WAKE_SENSITIVITY="${WAKE_SENSITIVITY:-default}"
  export WAKE_GAIN="${WAKE_GAIN:-1.0}"
  export WAKE_DETECTOR="${WAKE_DETECTOR:-both}"
  export WHISPER_MODEL="${WHISPER_MODEL:-small}"
  export ACK_MODE="${ACK_MODE:-voice}"
  export RETRY_MODE="${RETRY_MODE:-voice}"
  export THINKING_SOUND="${THINKING_SOUND:-on}"
  exec "$VENV_DIR/bin/python" "$DATA_DIR/voice-input.py"
fi
EOF
chmod +x "$DATA_DIR/run.sh"

UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"
cat > "$UNIT_DIR/muse-speaker.service" <<EOF
[Unit]
Description=Muse Speaker - Hey Muse wake word listener
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=$DATA_DIR/run.sh
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF

# Linger: let the user service run from boot, without an interactive login.
if command -v loginctl >/dev/null; then
  loginctl enable-linger "$USER" 2>/dev/null || \
    sudo loginctl enable-linger "$USER" 2>/dev/null || \
    warn "Could not enable linger; the listener will start only while you are logged in."
fi

systemctl --user daemon-reload
systemctl --user enable muse-speaker.service || \
  warn "Service did not start yet (VM_ID may be unset). Check: systemctl --user status muse-speaker"
# Restart (not just enable --now) so a re-run replaces an already-running
# listener with the new code.
systemctl --user restart muse-speaker.service || \
  warn "Service did not start yet (VM_ID may be unset). Check: systemctl --user status muse-speaker"

# ------------------------------------------------------------ health monitor
say "Installing the health monitor (email alerts on failure)"

cat > "$UNIT_DIR/muse-speaker-monitor.service" <<EOF
[Unit]
Description=Muse Speaker - health monitor (emails on state change)
After=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/bin/env python3 $DATA_DIR/monitor.py
EOF

cat > "$UNIT_DIR/muse-speaker-monitor.timer" <<'EOF'
[Unit]
Description=Run the Muse Speaker health monitor every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
Persistent=true

[Install]
WantedBy=timers.target
EOF

SMTP_FILE="$CONFIG_DIR/smtp.env"
if [ ! -f "$SMTP_FILE" ] && [ -t 0 ]; then
  echo "Email alerts need an SMTP account to send from (for Gmail, use an"
  echo "app password: Google Account > Security > App passwords)."
  read -rp "Set up email alerts now? [y/N]: " SETUP_SMTP
  if [ "${SETUP_SMTP:-}" = "y" ] || [ "${SETUP_SMTP:-}" = "Y" ]; then
    read -rp "SMTP host [smtp.gmail.com]: " SMTP_HOST
    SMTP_HOST="${SMTP_HOST:-smtp.gmail.com}"
    read -rp "SMTP port [587]: " SMTP_PORT
    SMTP_PORT="${SMTP_PORT:-587}"
    read -rp "SMTP user (your email address): " SMTP_USER
    read -rsp "SMTP password (app password): " SMTP_PASS; echo
    if [ -n "$SMTP_USER" ] && [ -n "$SMTP_PASS" ]; then
      umask 077
      cat > "$SMTP_FILE" <<EOF
SMTP_HOST=$SMTP_HOST
SMTP_PORT=$SMTP_PORT
SMTP_USER=$SMTP_USER
SMTP_PASS=$SMTP_PASS
SMTP_FROM=$SMTP_USER
EOF
      chmod 600 "$SMTP_FILE"
      echo "Saved $SMTP_FILE (permissions 600)."
    else
      warn "Empty user or password; skipping SMTP setup."
    fi
  fi
fi
if [ ! -f "$SMTP_FILE" ]; then
  warn "Email alerts are not configured yet (no $SMTP_FILE)."
  warn "The monitor still runs and logs; see README 'Monitoring and alerts' to set it up later."
fi
if [ -z "$ALERT_EMAIL" ]; then
  warn "ALERT_EMAIL is empty in $CONFIG_FILE - set it to the address that should receive alerts."
fi

systemctl --user daemon-reload
systemctl --user enable --now muse-speaker-monitor.timer || \
  warn "Monitor timer did not start. Check: systemctl --user status muse-speaker-monitor.timer"

say "Done"
cat <<EOF
- Config:  $CONFIG_FILE
- Status:  systemctl --user status muse-speaker
- Logs:    journalctl --user -u muse-speaker -f
- Health:  ./doctor.sh
- Monitor: systemctl --user status muse-speaker-monitor.timer
  (checks the listener and daemon every 5 minutes and emails
  ALERT_EMAIL when the state changes; sending needs smtp.env)
In the default voice input mode, say "Hey Muse" and then speak one
message: it is transcribed on this PC and sent to your Muse as text.
For realtime voice calls instead, set MODE=call in the config (that
needs voice calls enabled on your Muse account).
EOF
if [ "$NO_PAIR" = "1" ]; then
  cat <<'EOF'

NOTE: This machine is not paired yet (no Bluetooth).
Pairing is a one-time handshake. Do it on a machine with Bluetooth LE
and copy the pairing state back - full steps in docs/no-bluetooth.md.
Until then, the listener cannot reach Muse.
EOF
fi
