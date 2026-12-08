#!/usr/bin/env bash
# Muse Linux Speaker - remove the resident listener.
# The Muse Gadget SDK itself is removed separately (see the note at the end).
set -euo pipefail

CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/muse-speaker"
UNIT="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/muse-speaker.service"

systemctl --user disable --now muse-speaker.service 2>/dev/null || true
rm -f "$UNIT"
systemctl --user daemon-reload

read -rp "Also delete the config ($CONFIG_DIR)? [y/N]: " ANS
if [ "${ANS:-}" = "y" ] || [ "${ANS:-}" = "Y" ]; then
  rm -rf "$CONFIG_DIR"
  echo "Config deleted."
fi

cat <<'EOF'
Listener removed.

To remove the Muse Gadget SDK itself, download its installer and run:
  bash install.sh --uninstall
(See the linux/ directory of https://github.com/facebookincubator/muse-gadget-sdk )
You may also want to remove the device in the Muse app:
  Settings > Devices
EOF
