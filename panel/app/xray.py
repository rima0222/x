"""
Second transport next to AmneziaWG: Xray-core, VLESS + Reality over TCP (Vision) and optionally XHTTP.

Why: AmneziaWG is UDP. Some mobile operators throttle or drop UDP to foreign IPs or fingerprint
WireGuard-like flows. Reality looks like an ordinary TLS 1.3 connection to a well-known website, over
TCP, so it often works where UDP tunnels do not. Every panel user gets BOTH: the .conf for AmneziaWG
and a vless:// link for Xray, sharing one quota/expiry.

Design:
  * the panel DB is the single source of truth; reconcile_peers() calls sync() with the ACTIVE users
  * the config file on disk always equals the desired state, so a reboot / service restart is correct
  * live changes use Xray's gRPC API (`xray api adu/rmu`): other users are never disconnected
  * if the live API fails for any reason, we fall back to one service restart (config is already written)
  * traffic counters come from Xray's stats API and are added to the same per-user quota
"""
import json
import os
import subprocess
import tempfile
import threading
import urllib.parse
from pathlib import Path

from . import config

_lock = threading.Lock()

PRIVATE_NETS = [
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "100.64.0.0/10", "::1/128", "fc00::/7", "fe80::/10",
]


# Xray >= 26.4 also blocks private/reserved destinations by itself for VLESS users (freedom "finalRules"
# built-in policy). PRIVATE_NETS below is a second layer for older binaries. Tests override this to
# reach a loopback target; production never sets it.
_EXTRA_FREEDOM_SETTINGS: dict = {}


def enabled() -> bool:
    return bool(config.XRAY_ENABLED and config.XRAY_PRIVATE_KEY and config.XRAY_PUBLIC_KEY
                and config.XRAY_SNI and config.XRAY_SHORT_ID)


def email_for(peer_id: int) -> str:
    return f"u{peer_id}"


def inbound_specs() -> list:
    specs = [{"tag": "vless-tcp", "port": config.XRAY_PORT, "network": "tcp",
              "flow": "xtls-rprx-vision", "label": "TCP"}]
    if config.XRAY_XHTTP_PORT:
        specs.append({"tag": "vless-xhttp", "port": config.XRAY_XHTTP_PORT, "network": "xhttp",
                      "flow": "", "label": "XHTTP"})
    return specs


def _run(cmd, timeout=10):
    """(returncode, stdout). Patched in tests."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except Exception as e:  # missing binary, timeout ...
        return 127, str(e)


def _client(spec, user) -> dict:
    c = {"id": user["uuid"], "email": user["email"]}
    if spec["flow"]:
        c["flow"] = spec["flow"]
    return c


def build_server_config(users: list) -> dict:
    dest = config.XRAY_DEST or f"{config.XRAY_SNI}:443"
    reality = {
        "show": False,
        "dest": dest,
        "xver": 0,
        "serverNames": [config.XRAY_SNI],
        "privateKey": config.XRAY_PRIVATE_KEY,
        "shortIds": [config.XRAY_SHORT_ID],
    }
    if config.XRAY_MIN_CLIENT_VER:
        reality["minClientVer"] = config.XRAY_MIN_CLIENT_VER
    inbounds = [{
        "tag": "api", "listen": "127.0.0.1", "port": int(config.XRAY_API.rsplit(":", 1)[1]),
        "protocol": "dokodemo-door", "settings": {"address": "127.0.0.1"},
    }]
    for spec in inbound_specs():
        stream = {"network": spec["network"], "security": "reality", "realitySettings": reality}
        if spec["network"] == "xhttp":
            stream["xhttpSettings"] = {"path": config.XRAY_XHTTP_PATH, "mode": "auto"}
        inbounds.append({
            "tag": spec["tag"], "listen": "0.0.0.0", "port": spec["port"], "protocol": "vless",
            "settings": {"clients": [_client(spec, u) for u in users], "decryption": "none"},
            "streamSettings": stream,
        })
    return {
        "log": {"loglevel": "warning"},
        "api": {"tag": "api", "services": ["HandlerService", "StatsService"]},
        "stats": {},
        "policy": {
            "levels": {"0": {"statsUserUplink": True, "statsUserDownlink": True}},
        },
        # resolve names here (cached, fast, independent of the OS resolver)
        "dns": {"servers": ["1.1.1.1", "8.8.8.8", "localhost"], "queryStrategy": "UseIPv4"},
        "inbounds": inbounds,
        "outbounds": [
            {"tag": "direct", "protocol": "freedom",
             **({"settings": dict(_EXTRA_FREEDOM_SETTINGS)} if _EXTRA_FREEDOM_SETTINGS else {}),
             "streamSettings": {"sockopt": {"domainStrategy": "UseIP" if config.ENABLE_IPV6 else "UseIPv4"}}},
            {"tag": "block", "protocol": "blackhole"},
        ],
        "routing": {"domainStrategy": "AsIs", "rules": [
            # the control API must never be reachable from a tunnel user
            {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
            # users must not reach the server itself or its private networks (panel, API, AWG subnet)
            {"type": "field", "ip": PRIVATE_NETS, "outboundTag": "block"},
        ]},
    }


def read_config_users() -> dict:
    """email -> uuid currently written in the config file (first Reality inbound)."""
    try:
        data = json.loads(Path(config.XRAY_CONF_PATH).read_text())
        for ib in data.get("inbounds", []):
            if ib.get("tag") == "vless-tcp":
                return {c["email"]: c["id"] for c in ib["settings"].get("clients", [])}
    except Exception:
        pass
    return {}


def write_config(users: list) -> bool:
    """Atomically writes the config; returns True when the content changed."""
    text = json.dumps(build_server_config(users), indent=1, sort_keys=False) + "\n"
    path = Path(config.XRAY_CONF_PATH)
    try:
        if path.read_text() == text:
            return False
    except Exception:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".xray-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True


def service_active() -> bool:
    rc, _ = _run(["systemctl", "is-active", "--quiet", config.XRAY_SERVICE], timeout=5)
    return rc == 0


def restart_service() -> bool:
    rc, _ = _run(["systemctl", "restart", config.XRAY_SERVICE], timeout=30)
    return rc == 0


def live_users(tag: str):
    """email -> uuid of the running inbound, or None if the API is unreachable."""
    rc, out = _run([config.XRAY_BIN, "api", "inbounduser", "-s", config.XRAY_API, "-tag", tag])
    if rc != 0:
        return None
    try:
        data = json.loads(out or "{}")
    except ValueError:
        return None
    res = {}
    for u in data.get("users", []) or []:
        acc = u.get("account") or {}
        res[u.get("email")] = acc.get("id")
    return res


def _api_add(spec, users) -> bool:
    if not users:
        return True
    payload = {"inbounds": [{
        "tag": spec["tag"], "port": spec["port"], "protocol": "vless",
        "settings": {"clients": [_client(spec, u) for u in users], "decryption": "none"},
    }]}
    fd, tmp = tempfile.mkstemp(prefix="xray-adu-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f)
        rc, out = _run([config.XRAY_BIN, "api", "adu", "-s", config.XRAY_API, tmp], timeout=20)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    # `xray api adu` prints one "result: ok" per user it really added
    return rc == 0 and out.count("result: ok") >= len(users)


def _api_remove(spec, emails) -> bool:
    ok = True
    for e in emails:
        rc, _ = _run([config.XRAY_BIN, "api", "rmu", "-s", config.XRAY_API, "-tag", spec["tag"], e])
        ok = ok and rc == 0
    return ok


def sync(users: list) -> dict:
    """users = ACTIVE users [{'email','uuid'}]. Makes file + running server match, without
    disconnecting anybody who is not being changed."""
    if not enabled():
        return {"enabled": False}
    with _lock:
        write_config(users)
        want = {u["email"]: u["uuid"] for u in users}
        if not service_active():
            restart_service()
            return {"enabled": True, "restarted": True}
        for spec in inbound_specs():
            live = live_users(spec["tag"])
            if live is None:
                restart_service()
                return {"enabled": True, "restarted": True}
            drop = [e for e, uid in live.items() if want.get(e) != uid]
            add = [u for u in users if live.get(u["email"]) != u["uuid"]]
            if not (_api_remove(spec, drop) and _api_add(spec, add)):
                restart_service()
                return {"enabled": True, "restarted": True}
        return {"enabled": True, "restarted": False, "users": len(users)}


def query_stats() -> dict:
    """email -> (uplink_bytes, downlink_bytes) since the Xray process started."""
    rc, out = _run([config.XRAY_BIN, "api", "statsquery", "-s", config.XRAY_API, "-pattern", "user>>>"])
    if rc != 0:
        return {}
    try:
        data = json.loads(out or "{}")
    except ValueError:
        return {}
    res = {}
    for item in data.get("stat", []) or []:
        parts = (item.get("name") or "").split(">>>")
        if len(parts) != 4 or parts[0] != "user":
            continue
        email, direction = parts[1], parts[3]
        try:
            val = int(item.get("value") or 0)
        except (TypeError, ValueError):
            continue
        up, down = res.get(email, (0, 0))
        if direction == "uplink":
            up = val
        elif direction == "downlink":
            down = val
        res[email] = (up, down)
    return res


def _host() -> str:
    h = config.SERVER_ENDPOINT or ""
    return f"[{h}]" if ":" in h and not h.startswith("[") else h


def share_links(name: str, uuid: str) -> list:
    """[{'label','url'}] - one vless:// link per enabled inbound."""
    if not enabled():
        return []
    out = []
    for spec in inbound_specs():
        q = [
            ("encryption", "none"),
            *([("flow", spec["flow"])] if spec["flow"] else []),
            ("security", "reality"),
            ("sni", config.XRAY_SNI),
            ("fp", config.XRAY_FP),
            ("pbk", config.XRAY_PUBLIC_KEY),
            ("sid", config.XRAY_SHORT_ID),
            ("type", spec["network"]),
        ]
        if spec["network"] == "xhttp":
            q += [("path", config.XRAY_XHTTP_PATH), ("mode", "auto")]
        else:
            q += [("headerType", "none")]
        query = urllib.parse.urlencode(q, quote_via=urllib.parse.quote, safe="")
        label = f"{name or 'user'} | {spec['label']}"
        out.append({
            "label": spec["label"],
            "url": f"vless://{uuid}@{_host()}:{spec['port']}?{query}#{urllib.parse.quote(label, safe='')}",
        })
    return out
