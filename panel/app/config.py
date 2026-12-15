"""
تنظیمات پنل - همه چیز از فایل /etc/awg-panel/panel.env خونده می‌شه
(این فایل توسط اسکریپت نصب ساخته می‌شه)
"""
import os
from pathlib import Path

ENV_FILE = Path("/etc/awg-panel/panel.env")


def _load_env_file(path: Path) -> dict:
    data = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip().strip('"').strip("'")
    return data


_env = {**_load_env_file(ENV_FILE), **os.environ}


def get(key: str, default=None):
    return _env.get(key, default)


# --- مسیرها و تنظیمات اصلی ---
INTERFACE = get("AWG_INTERFACE", "awg0")
WG_CONF_PATH = Path(get("AWG_CONF_PATH", f"/etc/amnezia/amneziawg/{INTERFACE}.conf"))
SERVER_SUBNET = get("AWG_SUBNET", "10.29.29.0/24")
SERVER_ADDRESS = get("AWG_ADDRESS", "10.29.29.1/24")
SERVER_ENDPOINT = get("AWG_ENDPOINT", "")  # IP یا دامنه سرور
SERVER_PORT = int(get("AWG_PORT", "51820"))
SERVER_PUBLIC_KEY = get("AWG_SERVER_PUBLIC_KEY", "")
DNS_SERVERS = get("AWG_DNS", "1.1.1.1, 8.8.8.8")

# پارامترهای مبهم‌سازی AmneziaWG برای عبور از DPI
AWG_JC = get("AWG_JC", "4")
AWG_JMIN = get("AWG_JMIN", "40")
AWG_JMAX = get("AWG_JMAX", "70")
AWG_S1 = get("AWG_S1", "0")
AWG_S2 = get("AWG_S2", "0")
AWG_H1 = get("AWG_H1", "1")
AWG_H2 = get("AWG_H2", "2")
AWG_H3 = get("AWG_H3", "3")
AWG_H4 = get("AWG_H4", "4")
CLIENT_MTU = get("AWG_CLIENT_MTU", "1280")

# --- Xray (VLESS + Reality) : second transport for networks that block/throttle UDP ---
# All filled in by install.sh; XRAY_ENABLED=0 (or missing) leaves the panel exactly as before.
XRAY_ENABLED = get("XRAY_ENABLED", "0") == "1"
XRAY_BIN = get("XRAY_BIN", "/usr/local/bin/awg-xray")
XRAY_CONF_PATH = get("XRAY_CONF_PATH", "/etc/awg-panel/xray.json")
XRAY_SERVICE = get("XRAY_SERVICE", "awg-xray")
XRAY_API = get("XRAY_API", "127.0.0.1:10085")
XRAY_PORT = int(get("XRAY_PORT", "443"))
XRAY_XHTTP_PORT = int(get("XRAY_XHTTP_PORT", "0") or 0)   # 0 = XHTTP inbound off
XRAY_XHTTP_PATH = get("XRAY_XHTTP_PATH", "/")
XRAY_SNI = get("XRAY_SNI", "")
XRAY_DEST = get("XRAY_DEST", "")                          # default: <SNI>:443
XRAY_PRIVATE_KEY = get("XRAY_PRIVATE_KEY", "")
XRAY_PUBLIC_KEY = get("XRAY_PUBLIC_KEY", "")
XRAY_SHORT_ID = get("XRAY_SHORT_ID", "")
XRAY_FP = get("XRAY_FP", "chrome")
# Xray >= 26.7.11 silently rejects every REALITY client that reports a version older than 26.3.27 unless the
# server sets minClientVer. Third-party cores (Mihomo/Clash apps, sing-box/Hiddify) and older Xray-based apps
# (v2rayNG builds, ...) report older versions, so without this they all fail with "authentication failed".
# "" = leave it to Xray's built-in minimum (strict).
XRAY_MIN_CLIENT_VER = get("XRAY_MIN_CLIENT_VER", "1.0.0")

# Per-user junk-packet pattern. Jc/Jmin/Jmax only exist on the CLIENT side (a plain WireGuard server
# even ignores them), so every generated client config gets its own stable random values: there is no
# single "Jc=4, Jmin=40, Jmax=70" fingerprint shared by all users, and the server needs no change.
# "0" = every user gets the server-wide AWG_JC/JMIN/JMAX values (old behaviour).
RANDOMIZE_JUNK = get("AWG_RANDOMIZE_JUNK", "1") == "1"

# AmneziaWG 2.0 extras. Empty = not emitted, i.e. the classic 1.x profile keeps working
# exactly as before. ops/upgrade-awg2.sh fills these in (and the server conf) together.
#   S3 = random prefix on Cookie packets, S4 = random prefix on Data packets
#   H1..H4 may be ranges like "123456-123999" in 2.0 (they are plain numbers in 1.x)
#   I1..I5 = optional "signature packets" that imitate another protocol (client side only)
AWG_S3 = get("AWG_S3", "")
AWG_S4 = get("AWG_S4", "")
AWG_I1 = get("AWG_I1", "")
AWG_I2 = get("AWG_I2", "")
AWG_I3 = get("AWG_I3", "")
AWG_I4 = get("AWG_I4", "")
AWG_I5 = get("AWG_I5", "")

# panel (admin credentials are now stored in the DB so they can be changed live
# from the panel UI; these are only used to seed the DB on first run)
DB_PATH = get("PANEL_DB_PATH", "/etc/awg-panel/panel.db")
JWT_SECRET = get("PANEL_JWT_SECRET", "change-me")
PANEL_PORT = int(get("PANEL_PORT", "8787"))
# Public HTTPS base URL that clients can fetch subscriptions from, e.g. https://sub.example.com
# Needs a certificate that apps trust (the panel's own certificate is self-signed). Empty = no subscription URL
# is shown; users import the profile as a file / pasted text instead (auto-switching still works).
PANEL_PUBLIC_URL = get("PANEL_PUBLIC_URL", "").rstrip("/")
ADMIN_USERNAME = get("PANEL_ADMIN_USER", "admin")
ADMIN_PASSWORD_HASH = get("PANEL_ADMIN_PASSWORD_HASH", "")
STATS_POLL_INTERVAL = float(get("PANEL_STATS_INTERVAL", "10"))
ONLINE_THRESHOLD_SECONDS = int(get("PANEL_ONLINE_THRESHOLD", "150"))

# IPv6 (dual-stack) - only meaningful if the server has a real IPv6 uplink;
# install.sh auto-detects this and sets AWG_ENABLE_IPV6 accordingly.
ENABLE_IPV6 = get("AWG_ENABLE_IPV6", "0") == "1"
SERVER_SUBNET6 = get("AWG_SUBNET6", "fd42:29:29::/64")
SERVER_ADDRESS6 = get("AWG_ADDRESS6", "fd42:29:29::1/64")
