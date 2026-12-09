#!/usr/bin/env python3
# Muse Speaker - health monitor.
#
# Runs every few minutes from a systemd user timer. Checks that the
# wake-word listener (muse-speaker user service) and the Muse Gadget
# daemon (musegadget system service) are alive, and emails an alert when
# the overall state changes: once when something goes down, once when it
# recovers. No email while the state is unchanged.
#
# Config (KEY=VALUE files):
#   ~/.config/muse-speaker/config.env : ALERT_EMAIL (recipient)
#   ~/.config/muse-speaker/smtp.env   : SMTP_HOST, SMTP_PORT, SMTP_USER,
#                                       SMTP_PASS, SMTP_FROM (optional;
#                                       defaults to SMTP_USER)
# Without smtp.env the monitor still tracks state and logs to the
# journal; the pending alert is sent once SMTP is configured.
import json
import os
import smtplib
import socket
import subprocess
import sys
from datetime import datetime, timezone
from email.mime.text import MIMEText

CONFIG_DIR = os.path.expanduser("~/.config/muse-speaker")
DATA_DIR = os.path.expanduser("~/.local/share/muse-speaker")
STATE_FILE = os.path.join(DATA_DIR, "monitor-state.json")


def log(msg):
    print(f"[monitor] {msg}", flush=True)


def read_env_file(path):
    values = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return values


def is_active(unit, user=False):
    cmd = ["systemctl"] + (["--user"] if user else []) + ["is-active", unit]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                timeout=15)
        return result.stdout.strip() == "active"
    except Exception:
        return False


def journal_tail(unit, lines=10):
    try:
        result = subprocess.run(
            ["journalctl", "--user", "-u", unit, "-n", str(lines),
             "--no-pager", "-o", "short-iso"],
            capture_output=True, text=True, timeout=15)
        return result.stdout.strip()
    except Exception:
        return ""


def send_email(smtp, to_addr, subject, body):
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = smtp.get("SMTP_FROM") or smtp["SMTP_USER"]
    msg["To"] = to_addr
    host = smtp.get("SMTP_HOST", "smtp.gmail.com")
    port = int(smtp.get("SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=30) as server:
        server.starttls()
        server.login(smtp["SMTP_USER"], smtp["SMTP_PASS"])
        server.send_message(msg)


def main():
    config = read_env_file(os.path.join(CONFIG_DIR, "config.env"))
    smtp = read_env_file(os.path.join(CONFIG_DIR, "smtp.env"))
    to_addr = config.get("ALERT_EMAIL", "")

    checks = {
        "muse-speaker listener": is_active("muse-speaker", user=True),
        "musegadget daemon": is_active("musegadget"),
    }
    overall_ok = all(checks.values())
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    state = {}
    if os.path.isfile(STATE_FILE):
        try:
            with open(STATE_FILE, encoding="utf-8") as fh:
                state = json.load(fh)
        except Exception:
            state = {}
    # What the last successfully sent email said (True = "all OK").
    # Defaults to True: a healthy first run stays silent, while a down
    # first run alerts.
    notified_ok = state.get("notified_ok", True)
    since = state.get("since", now)
    if state.get("overall_ok") != overall_ok:
        since = now

    if overall_ok != notified_ok:
        lines = [f"Host: {socket.gethostname()}", f"Time: {now}", ""]
        for name, ok in checks.items():
            lines.append(f"{name}: {'OK' if ok else 'DOWN'}")
        if not overall_ok:
            tail = journal_tail("muse-speaker")
            if tail:
                lines += ["", "Recent muse-speaker log:", tail]
        subject = ("[Muse Speaker] recovered" if overall_ok
                   else "[Muse Speaker] ALERT: service down")
        body = "\n".join(lines) + "\n"
        if to_addr and smtp.get("SMTP_USER") and smtp.get("SMTP_PASS"):
            try:
                send_email(smtp, to_addr, subject, body)
                notified_ok = overall_ok
                log(f"alert email sent (ok={overall_ok})")
            except Exception as exc:
                log(f"alert email failed: {exc}")
        else:
            log("state changed but email is not configured (set "
                "ALERT_EMAIL in config.env and create smtp.env); "
                "will retry on the next run")

    new_state = {
        "overall_ok": overall_ok,
        "notified_ok": notified_ok,
        "checks": checks,
        "since": since,
        "checked_at": now,
    }
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(new_state, fh, indent=2)
    os.replace(tmp, STATE_FILE)
    log(f"state ok={overall_ok} checks={checks}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
