#!/usr/bin/env bash
# Muse Linux Speaker - health checks. Read-only; changes nothing.
set -uo pipefail

CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/muse-speaker"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/muse-speaker"
CONFIG_FILE="$CONFIG_DIR/config.env"

ok()   { printf '  [OK]   %s\n' "$*"; }
ng()   { printf '  [NG]   %s\n' "$*"; }
info() { printf '  [info] %s\n' "$*"; }

echo "== Muse Gadget service (system) =="
if systemctl is-active --quiet musegadget 2>/dev/null; then
  ok "musegadget service is running"
else
  ng "musegadget service is not running (sudo systemctl status musegadget)"
fi
if sudo test -f /var/lib/musegadget/sdk_token 2>/dev/null; then
  ok "SDK token is stored on this machine"
else
  info "SDK token file not confirmed (needs sudo to check)"
fi

echo "== Wake word listener (user service) =="
if systemctl --user is-active --quiet muse-speaker 2>/dev/null; then
  ok "muse-speaker listener is running"
else
  ng "muse-speaker listener is not running (systemctl --user status muse-speaker)"
fi
if loginctl show-user "$USER" -p Linger 2>/dev/null | grep -q 'Linger=yes'; then
  ok "linger is enabled (starts at boot)"
else
  info "linger is off; listener starts only after login"
fi

echo "== Config =="
if [ -r /var/lib/musegadget/pairing.json ]; then
  ok "pairing store is readable by your user"
else
  ng "pairing store not readable (the listener needs the ACL grant from install.sh)"
fi
if [ -f "$CONFIG_FILE" ]; then
  # shellcheck disable=SC1090
  . "$CONFIG_FILE"
  [ -n "${VM_ID:-}" ] && ok "VM_ID is set" || ng "VM_ID is empty in $CONFIG_FILE"
  info "WAKE_SENSITIVITY=${WAKE_SENSITIVITY:-default}  MIC_THRESHOLD=${MIC_THRESHOLD:-0}"
  info "MODE=${MODE:-input}  WHISPER_MODEL=${WHISPER_MODEL:-small}"
else
  ng "config not found: $CONFIG_FILE (run ./install.sh)"
fi

echo "== Bluetooth =="
if command -v bluetoothctl >/dev/null && timeout 5 bluetoothctl show >/dev/null 2>&1; then
  ok "Bluetooth adapter present"
else
  info "No Bluetooth adapter (only needed for pairing - see docs/no-bluetooth.md)"
fi

echo "== Audio devices =="
if command -v arecord >/dev/null; then
  arecord -l 2>/dev/null | grep -q 'card' && ok "capture device found" || info "no ALSA capture card listed (PipeWire systems may still work; the wake word test is the real check)"
else
  info "arecord not available; check your microphone in the system sound settings"
fi
if command -v aplay >/dev/null; then
  aplay -l 2>/dev/null | grep -q 'card' && ok "playback device found" || info "no ALSA playback card listed (PipeWire systems may still work)"
fi

echo "== Wake word runtime =="
VENV="$DATA_DIR/muse-gadget-sdk/linux/.venv-wakeword/bin/musegadget"
[ -x "$VENV" ] && ok "wake word venv present" || ng "wake word venv missing (run ./install.sh)"

if [ "${MODE:-input}" != "call" ]; then
  echo "== Voice input mode =="
  [ -f "$DATA_DIR/voice-input.py" ] && ok "voice-input.py installed" || ng "voice-input.py missing (run ./install.sh)"
  VENV_PY="$DATA_DIR/muse-gadget-sdk/linux/.venv-wakeword/bin/python"
  "$VENV_PY" -c "import faster_whisper" 2>/dev/null && ok "faster-whisper installed" || ng "faster-whisper missing (run ./install.sh)"
fi

echo "== Monitoring and alerts =="
if systemctl --user is-active --quiet muse-speaker-monitor.timer 2>/dev/null; then
  ok "monitor timer is running (checks every 5 minutes)"
else
  ng "monitor timer is not running (run ./install.sh)"
fi
if [ -n "${ALERT_EMAIL:-}" ]; then
  ok "ALERT_EMAIL is set"
else
  ng "ALERT_EMAIL is empty in $CONFIG_FILE (no alert recipient)"
fi
if [ -f "$CONFIG_DIR/smtp.env" ]; then
  ok "smtp.env present (email sending configured)"
else
  info "smtp.env not found; the monitor logs state but cannot email yet"
fi
