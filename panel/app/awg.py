"""
لایه‌ی تعامل با AmneziaWG:
- تولید کلید
- اضافه/حذف peer به‌صورت زنده (بدون قطع شدن peer های دیگه)
- خوندن آمار ترافیک و آخرین handshake
- persist کردن تغییرات روی فایل کانفیگ (تا بعد از ری‌استارت هم بمونه)
"""
import subprocess
import tempfile
import os
import threading
import time
import hashlib
import random
from pathlib import Path
from . import config


def _run(cmd: list, input_text: str = None, timeout: int = 15) -> str:
    # a hung wg/awg/systemctl call must never be able to freeze the panel forever
    try:
        result = subprocess.run(
            cmd,
            input=input_text.encode() if input_text is not None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"command timed out after {timeout}s: {' '.join(cmd)}")
    if result.returncode != 0:
        raise RuntimeError(
            f"command failed: {' '.join(cmd)}\n{result.stderr.decode(errors='ignore')}"
        )
    return result.stdout.decode().strip()


def genkey() -> str:
    return _run(["awg", "genkey"])


def pubkey(private_key: str) -> str:
    return _run(["awg", "pubkey"], input_text=private_key + "\n")


def genpsk() -> str:
    return _run(["awg", "genpsk"])


def add_peer_live(public_key: str, preshared_key: str, ip_address: str, ipv6_address: str = None):
    allowed_ips = f"{ip_address}/32"
    if ipv6_address:
        allowed_ips += f",{ipv6_address}/128"
    with tempfile.NamedTemporaryFile("w", delete=False) as f:
        f.write(preshared_key + "\n")
        psk_path = f.name
    try:
        _run(
            [
                "awg",
                "set",
                config.INTERFACE,
                "peer",
                public_key,
                "preshared-key",
                psk_path,
                "allowed-ips",
                allowed_ips,
            ]
        )
    finally:
        os.unlink(psk_path)
    invalidate_dump_cache()


def remove_peer_live(public_key: str):
    try:
        _run(["awg", "set", config.INTERFACE, "peer", public_key, "remove"])
    except RuntimeError:
        # اگه از قبل روی اینترفیس نبود، مشکلی نیست
        pass
    invalidate_dump_cache()


# One `awg show dump` (a fork+exec) is shared by every caller for DUMP_TTL seconds.
# Before this, each admin poll, each portal status call, the stats loop and the geo loop
# all spawned their own process; with a few tabs open that is dozens of forks per second.
DUMP_TTL = 1.5
_dump_lock = threading.Lock()
_dump_cache = {"t": 0.0, "data": {}}


def invalidate_dump_cache():
    with _dump_lock:
        _dump_cache["t"] = 0.0


def dump() -> dict:
    now = time.monotonic()
    with _dump_lock:
        if now - _dump_cache["t"] < DUMP_TTL:
            return dict(_dump_cache["data"])
        # holding the lock while running awg is intentional: concurrent callers wait
        # for this one result instead of each starting their own process
        data = _dump_uncached()
        _dump_cache["t"] = time.monotonic()
        _dump_cache["data"] = data
        return dict(data)


def _dump_uncached() -> dict:
    """
    خروجی `awg show <iface> dump` رو پارس می‌کنه.
    خط اول: اطلاعات خود اینترفیس
    خطوط بعدی: هر پیر یک خط
    برمی‌گردونه: { public_key: {endpoint, allowed_ips, latest_handshake, rx, tx, keepalive} }
    """
    try:
        raw = _run(["awg", "show", config.INTERFACE, "dump"])
    except RuntimeError:
        return {}

    lines = raw.splitlines()
    peers = {}
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < 8:
            continue
        pub, psk, endpoint, allowed_ips, handshake, rx, tx, keepalive = parts[:8]
        peers[pub] = {
            "endpoint": endpoint,
            "allowed_ips": allowed_ips,
            "latest_handshake": int(handshake) if handshake.isdigit() else 0,
            "rx": int(rx) if rx.isdigit() else 0,
            "tx": int(tx) if tx.isdigit() else 0,
        }
    return peers


def sync_conf_from_file():
    """بعد از تغییر فایل conf، اینترفیس زنده رو بدون قطعی sync می‌کنه"""
    stripped = _run(["awg-quick", "strip", str(config.WG_CONF_PATH)])
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".conf") as f:
        f.write(stripped)
        tmp_path = f.name
    try:
        _run(["awg", "syncconf", config.INTERFACE, tmp_path])
    finally:
        os.unlink(tmp_path)


def append_peer_to_conf(public_key: str, preshared_key: str, ip_address: str, name: str, ipv6_address: str = None):
    allowed_ips = f"{ip_address}/32"
    if ipv6_address:
        allowed_ips += f", {ipv6_address}/128"
    block = (
        f"\n# peer: {name}\n"
        f"[Peer]\n"
        f"PublicKey = {public_key}\n"
        f"PresharedKey = {preshared_key}\n"
        f"AllowedIPs = {allowed_ips}\n"
    )
    with open(config.WG_CONF_PATH, "a") as f:
        f.write(block)


def remove_peer_from_conf(public_key: str):
    text = Path(config.WG_CONF_PATH).read_text()
    blocks = text.split("\n[Peer]\n")
    header = blocks[0]
    new_blocks = [header]
    for b in blocks[1:]:
        if f"PublicKey = {public_key}\n" in b:
            continue
        new_blocks.append(b)
    Path(config.WG_CONF_PATH).write_text("\n[Peer]\n".join(new_blocks))


def junk_for(seed_text: str):
    """Stable (per user) random junk pattern: (Jc, Jmin, Jmax) inside the ranges the AmneziaWG
    docs / community installers use (Jc 3-6, Jmin 64-89, Jmax = Jmin+50..250)."""
    digest = hashlib.sha256(("awg-junk:" + seed_text).encode()).digest()
    r = random.Random(int.from_bytes(digest, "big"))
    jc = r.randint(3, 6)
    jmin = r.randint(64, 89)
    jmax = jmin + r.randint(50, 250)
    return jc, jmin, jmax


def _opt(key: str, value: str) -> str:
    """One '[Interface]' line, or nothing when the value is not configured."""
    return f"{key} = {value}\n" if str(value or "").strip() != "" else ""


def build_client_config(
    client_private_key: str,
    client_ip: str,
    preshared_key: str,
    client_ipv6: str = None,
) -> str:
    address_line = f"{client_ip}/32"
    if client_ipv6:
        address_line += f", {client_ipv6}/128"
    jc, jmin, jmax = (
        junk_for(client_private_key) if config.RANDOMIZE_JUNK
        else (config.AWG_JC, config.AWG_JMIN, config.AWG_JMAX)
    )
    # field order matches what the AmneziaWG clients accept:
    # Jc, Jmin, Jmax, S1..S4, H1..H4, I1..I5
    iface = (
        f"[Interface]\n"
        f"PrivateKey = {client_private_key}\n"
        f"Address = {address_line}\n"
        f"DNS = {config.DNS_SERVERS}\n"
        f"MTU = {config.CLIENT_MTU}\n"
        f"Jc = {jc}\n"
        f"Jmin = {jmin}\n"
        f"Jmax = {jmax}\n"
        f"S1 = {config.AWG_S1}\n"
        f"S2 = {config.AWG_S2}\n"
        + _opt("S3", config.AWG_S3)
        + _opt("S4", config.AWG_S4)
        + f"H1 = {config.AWG_H1}\n"
        f"H2 = {config.AWG_H2}\n"
        f"H3 = {config.AWG_H3}\n"
        f"H4 = {config.AWG_H4}\n"
        + _opt("I1", config.AWG_I1)
        + _opt("I2", config.AWG_I2)
        + _opt("I3", config.AWG_I3)
        + _opt("I4", config.AWG_I4)
        + _opt("I5", config.AWG_I5)
    )
    return iface + f"""
[Peer]
PublicKey = {config.SERVER_PUBLIC_KEY}
PresharedKey = {preshared_key}
Endpoint = {config.SERVER_ENDPOINT}:{config.SERVER_PORT}
AllowedIPs = 0.0.0.0/0, ::/0
PersistentKeepalive = 25
"""


def write_conf_peers(peers: list):
    """Rewrites the [Peer] section of the tunnel .conf from the given active users.
    Atomic (temp file + rename): a crash mid-write can never leave a half-written conf."""
    path = Path(config.WG_CONF_PATH)
    text = path.read_text()
    header = text.split("\n[Peer]\n")[0].rstrip("\n") + "\n"
    out = header
    for p in peers:
        allowed = f"{p['ip_address']}/32"
        if p.get("ipv6_address"):
            allowed += f", {p['ipv6_address']}/128"
        name = str(p.get("name", "")).replace("\n", " ").replace("\r", " ")
        out += (
            f"\n# peer: {name}\n[Peer]\n"
            f"PublicKey = {p['public_key']}\n"
            f"PresharedKey = {p['preshared_key']}\n"
            f"AllowedIPs = {allowed}\n"
        )
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(out)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
