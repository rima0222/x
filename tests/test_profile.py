"""
Combined UDP+TCP profile, tested with the REAL Mihomo (Clash.Meta) and Xray binaries on loopback:

  XRAY_TEST_BIN=/path/xray MIHOMO_TEST_BIN=/path/mihomo  python3 tests/test_profile.py

 1  the generated YAML passes `mihomo -t` (full / TCP-only (AWG 2.0 profile) / AWG-only)
 2  UDP is dead (nothing listens on the AWG port) -> the Auto group moves to the TCP Reality entry and real
    data flows through it: this is the 'operator limits UDP, app switches to TCP by itself' case
 3  subscription URL: token stable, clash vs v2ray format by User-Agent, usage header, 404/403 rules
 4  portal + admin endpoints, names with quotes / Persian stay valid YAML
"""
import json, os, re, shutil, signal, ssl, subprocess, sys, tempfile, threading, time, hashlib, socket
import http.server, socketserver, urllib.parse

BIN = os.environ.get("XRAY_TEST_BIN") or shutil.which("xray") or "/home/claude/work/xray-test/xray"
MH = os.environ.get("MIHOMO_TEST_BIN") or shutil.which("mihomo") or "/home/claude/work/xray-test/mihomo"
assert os.path.exists(MH), "set MIHOMO_TEST_BIN"
assert os.path.exists(BIN), "set XRAY_TEST_BIN to an xray binary"
TMP = tempfile.mkdtemp(prefix="xray-test-")

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

P_TCP, P_XHTTP, P_API, P_DEST, P_HTTP, P_SOCKS, P_MIXED, P_CTRL, P_DEADUDP = (free_port() for _ in range(9))

# ---------- keys ----------
out = subprocess.run([BIN, "x25519"], capture_output=True, text=True).stdout
priv = re.search(r"PrivateKey:\s*(\S+)", out).group(1)
pub = re.search(r"\(PublicKey\):\s*(\S+)|Public key:\s*(\S+)", out)
pub = [g for g in pub.groups() if g][0]

# ---------- panel environment (must be set BEFORE the app is imported) ----------
os.environ.update({
    "PANEL_DB_PATH": os.path.join(TMP, "panel.db"),
    "XRAY_ENABLED": "1", "XRAY_BIN": BIN, "XRAY_CONF_PATH": os.path.join(TMP, "xray.json"),
    "XRAY_API": f"127.0.0.1:{P_API}", "XRAY_PORT": str(P_TCP), "XRAY_XHTTP_PORT": str(P_XHTTP),
    "XRAY_XHTTP_PATH": "/t3st", "XRAY_SNI": "test.example.org", "XRAY_DEST": f"127.0.0.1:{P_DEST}",
    "XRAY_PRIVATE_KEY": priv, "XRAY_PUBLIC_KEY": pub, "XRAY_SHORT_ID": "0123456789abcdef",
    "AWG_ENDPOINT": "127.0.0.1", "AWG_PORT": str(P_DEADUDP), "AWG_SERVER_PUBLIC_KEY": __import__("base64").b64encode(os.urandom(32)).decode(),
    "PANEL_PUBLIC_URL": "https://sub.example.com",
})
_salt = os.urandom(16).hex()
os.environ["PANEL_ADMIN_PASSWORD_HASH"] = f"{_salt}${hashlib.pbkdf2_hmac('sha256', b'testpass123', bytes.fromhex(_salt), 200_000).hex()}"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "panel"))

import app.awg as awg, app.config as config, app.xray as xray
from pathlib import Path

# ---------- fake AWG side (no kernel module here) ----------
live = {}
awg.dump = lambda: {k: dict(v) for k, v in live.items()}
awg.add_peer_live = awg.remove_peer_live = lambda *a, **k: None
n = [0]
import base64
rk = lambda: base64.b64encode(os.urandom(32)).decode()
awg.genkey, awg.pubkey, awg.genpsk = rk, lambda k: "PUB" + k, rk
conf = Path(os.path.join(TMP, "awg0.conf")); conf.write_text("[Interface]\nPrivateKey = X\nListenPort = 1\n")
config.WG_CONF_PATH = conf

# ---------- local "website" Reality mimics (TLS 1.3 + h2) ----------
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{TMP}/k.pem",
                "-out", f"{TMP}/c.pem", "-days", "1", "-subj", "/CN=test.example.org"],
               check=True, capture_output=True)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.minimum_version = ssl.TLSVersion.TLSv1_3
ctx.load_cert_chain(f"{TMP}/c.pem", f"{TMP}/k.pem"); ctx.set_alpn_protocols(["h2", "http/1.1"])
dest_srv = socket.socket(); dest_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
dest_srv.bind(("127.0.0.1", P_DEST)); dest_srv.listen(32)
def dest_loop():
    while True:
        try:
            c, _ = dest_srv.accept()
        except OSError:
            return
        def h(c=c):
            try:
                with ctx.wrap_socket(c, server_side=True) as t:
                    t.settimeout(3); t.recv(1024)
            except Exception:
                pass
        threading.Thread(target=h, daemon=True).start()
threading.Thread(target=dest_loop, daemon=True).start()

# ---------- target the tunnel user wants to reach (a plain local HTTP server) ----------
BLOB = os.urandom(3 * 1024 * 1024)
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Length", str(len(BLOB))); self.end_headers(); self.wfile.write(BLOB)
    def log_message(self, *a): pass
httpd = socketserver.ThreadingTCPServer(("127.0.0.1", P_HTTP), H); httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()

# ---------- process helpers ----------
procs = {}
restarts = [0]
def start_server():
    stop("server")
    procs["server"] = subprocess.Popen([BIN, "run", "-config", config.XRAY_CONF_PATH], stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", P_API), timeout=0.2).close(); return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("xray server did not start")
def stop(name):
    p = procs.pop(name, None)
    if p and p.poll() is None:
        os.killpg(p.pid, signal.SIGTERM)
        try: p.wait(5)
        except Exception: os.killpg(p.pid, signal.SIGKILL)
def fake_restart():
    restarts[0] += 1; start_server(); return True
xray.restart_service = fake_restart
xray.service_active = lambda: "server" in procs and procs["server"].poll() is None

def client_from_link(url, label):
    """Builds an Xray CLIENT purely from the vless:// link (what v2rayNG/Hiddify would do)."""
    u = urllib.parse.urlsplit(url); q = dict(urllib.parse.parse_qsl(u.query))
    assert u.scheme == "vless" and q["security"] == "reality" and q["encryption"] == "none"
    user = {"id": u.username, "encryption": "none"}
    if q.get("flow"): user["flow"] = q["flow"]
    ss = {"network": q["type"], "security": "reality", "realitySettings": {
        "serverName": q["sni"], "fingerprint": q["fp"], "publicKey": q["pbk"], "shortId": q["sid"]}}
    if q["type"] == "xhttp":
        ss["xhttpSettings"] = {"path": q["path"], "mode": q.get("mode", "auto")}
    cfg = {"log": {"loglevel": "warning"},
           "inbounds": [{"listen": "127.0.0.1", "port": P_SOCKS, "protocol": "socks", "settings": {"udp": False}}],
           "outbounds": [{"protocol": "vless", "settings": {"vnext": [{"address": u.hostname, "port": u.port, "users": [user]}]},
                          "streamSettings": ss}]}
    path = f"{TMP}/client-{label}.json"; json.dump(cfg, open(path, "w")); return path

def fetch_via_link(url, label, target_port=None, timeout=25):
    stop("client")
    procs["client"] = subprocess.Popen([BIN, "run", "-config", client_from_link(url, label)], stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(40):
        try: socket.create_connection(("127.0.0.1", P_SOCKS), timeout=0.2).close(); break
        except OSError: time.sleep(0.1)
    r = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{size_download}", "--socks5-hostname",
                        f"127.0.0.1:{P_SOCKS}", "-m", str(timeout), f"http://127.0.0.1:{target_port or P_HTTP}/blob"],
                       capture_output=True, text=True)
    stop("client")
    return r.stdout.strip()


def http_get(port, path, timeout=5):
    import urllib.request
    return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout).read())

def mihomo_test(yaml_text, label):
    d = f"{TMP}/mh-{label}"; os.makedirs(d, exist_ok=True)
    open(f"{d}/c.yaml", "w").write(yaml_text)
    r = subprocess.run([MH, "-t", "-d", d, "-f", f"{d}/c.yaml"], capture_output=True, text=True, timeout=30)
    return r.returncode == 0 and "test is successful" in (r.stdout + r.stderr), (r.stdout + r.stderr)[-400:]

# a tiny /204 endpoint for the url-test probe (the real one, gstatic, is not reachable from this sandbox)
class H2(H):
    def do_GET(self):
        if self.path == "/204":
            self.send_response(204); self.end_headers(); return
        H.do_GET(self)
httpd.RequestHandlerClass = H2

try:
    from fastapi.testclient import TestClient
    from app.main import app
    import app.main as m, app.profile as profile
    import app.database as db

    xray.PRIVATE_NETS = ["198.51.100.0/24"]
    xray._EXTRA_FREEDOM_SETTINGS = {"finalRules": [{"action": "allow", "ip": ["127.0.0.0/8"]}]}   # TEST ONLY: our target is on loopback
    xray.write_config([])
    start_server()
    c = TestClient(app); c.__enter__()
    H_ = {"Authorization": "Bearer " + c.post("/api/login", json={"username": "admin", "password": "testpass123"}).json()["token"]}
    a = c.post("/api/peers", json={"name": 'Ali "Q" \u0639\u0644\u06cc'}, headers=H_).json()

    # ===== 1: YAML valid for the real client, every variant =====
    r = c.get(f"/api/peers/{a['id']}/profile?format=clash", headers=H_)
    assert r.status_code == 200 and "yaml" in r.headers["content-type"], r.text[:200]
    Y = r.text
    for needle in ("name: AWG-UDP", "name: Reality-TCP", "name: Reality-XHTTP", "type: url-test", "amnezia-wg-option:", "- MATCH,VPN"):
        assert needle in Y, needle
    ok, out = mihomo_test(Y, "full"); assert ok, out
    cfg_awg2 = config.AWG_S3; config.AWG_S3 = "13"
    Y2 = c.get(f"/api/peers/{a['id']}/profile?format=clash", headers=H_).text
    assert "AWG-UDP" not in Y2 and "Reality-TCP" in Y2
    ok, out = mihomo_test(Y2, "tcponly"); assert ok, out
    config.AWG_S3 = cfg_awg2
    xray_was = config.XRAY_ENABLED; config.XRAY_ENABLED = False
    Y3 = c.get(f"/api/peers/{a['id']}/profile?format=clash", headers=H_).text
    assert "AWG-UDP" in Y3 and "Reality" not in Y3
    ok, out = mihomo_test(Y3, "awgonly"); assert ok, out
    assert c.get(f"/api/peers/{a['id']}/profile?format=links", headers=H_).status_code == 404
    config.XRAY_ENABLED = xray_was
    print("CHECK 1 ok: real Mihomo accepts the profile (UDP+TCP, TCP-only for the 2.0 profile, UDP-only); name with quotes/Persian stays valid")

    # ===== 2: UDP dead -> Auto must settle on TCP and carry real data =====
    xray.PRIVATE_NETS = ["198.51.100.0/24"]
    m.reconcile_peers()
    Ye = re.sub(r"  - IP-CIDR,[^\n]*\n", "", Y)                                   # our target is loopback: do not bypass the proxy
    Ye = Ye.replace("mixed-port: 7890", f"mixed-port: {P_MIXED}\nexternal-controller: 127.0.0.1:{P_CTRL}")
    Ye = Ye.replace("http://www.gstatic.com/generate_204", f"http://127.0.0.1:{P_HTTP}/204")
    d = f"{TMP}/mh-e2e"; os.makedirs(d, exist_ok=True); open(f"{d}/c.yaml", "w").write(Ye)
    mlog = open(f"{d}/mihomo.log", "w")
    Ye = Ye.replace("log-level: warning", "log-level: debug"); open(f"{d}/c.yaml", "w").write(Ye)
    procs["mihomo"] = subprocess.Popen([MH, "-d", d, "-f", f"{d}/c.yaml"], stdout=mlog, stderr=mlog, start_new_session=True)
    for _ in range(60):
        try: socket.create_connection(("127.0.0.1", P_CTRL), timeout=0.2).close(); break
        except OSError: time.sleep(0.2)
    import urllib.request, urllib.parse
    probe = urllib.parse.quote(f"http://127.0.0.1:{P_HTTP}/204", safe="")
    try: urllib.request.urlopen(f"http://127.0.0.1:{P_CTRL}/group/Auto/delay?url={probe}&timeout=6000", timeout=20).read()
    except Exception: pass
    now = None
    for _ in range(20):
        now = http_get(P_CTRL, "/proxies/Auto").get("now")
        if now in ("Reality-TCP", "Reality-XHTTP"): break
        time.sleep(0.5)
    if now not in ("Reality-TCP", "Reality-XHTTP"):
        for nm in ("AWG-UDP", "Reality-TCP", "Reality-XHTTP"):
            try: print(nm, urllib.request.urlopen(f"http://127.0.0.1:{P_CTRL}/proxies/{nm}/delay?url={probe}&timeout=6000", timeout=20).read())
            except Exception as e: print(nm, "delay error:", e, getattr(e, "read", lambda: b"")()[:200])
        print("--- mihomo log tail:"); print("".join([l for l in open(f"{d}/mihomo.log").readlines() if "Reality" in l or "error" in l.lower() or "dial" in l.lower()][-12:]))
        print("--- server alive:", procs["server"].poll() is None, "| tcp port open:", (lambda: (socket.create_connection(("127.0.0.1", P_TCP), timeout=1).close() or True))())
        req = urllib.request.Request(f"http://127.0.0.1:{P_CTRL}/proxies/VPN", data=json.dumps({"name": "Reality-TCP"}).encode(), method="PUT"); urllib.request.urlopen(req)
        r2 = subprocess.run(["curl", "-sv", "-o", "/dev/null", "-m", "8", "-x", f"http://127.0.0.1:{P_MIXED}", f"http://127.0.0.1:{P_HTTP}/204"], capture_output=True, text=True)
        print("--- curl via VPN=Reality-TCP:", r2.stderr[-300:])
        print("".join([l for l in open(f"{d}/mihomo.log").readlines() if "Reality-TCP" in l or "VPN" in l][-8:]))
    assert now in ("Reality-TCP", "Reality-XHTTP"), f"Auto picked {now!r} although UDP is dead"
    res = subprocess.run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{size_download}", "-m", "30", "-x", f"http://127.0.0.1:{P_MIXED}",
                          f"http://127.0.0.1:{P_HTTP}/blob"], capture_output=True, text=True).stdout.strip()
    assert res == f"200 {len(BLOB)}", res
    m._xray_stats_tick()
    with db.cursor() as cur:
        cur.execute("SELECT cumulative_tx FROM peer_stats WHERE peer_id=?", (a["id"],)); tx = cur.fetchone()["cumulative_tx"]
    assert tx >= len(BLOB) * 0.99, tx
    stop("mihomo")
    print(f"CHECK 2 ok: UDP dead -> Auto chose '{now}' by itself, {len(BLOB)//1024//1024} MB flowed through Xray (counted: {tx//1024//1024} MB)")

    # ===== 3: subscription URL =====
    s1 = c.get(f"/api/peers/{a['id']}/sub", headers=H_).json(); s2 = c.get(f"/api/peers/{a['id']}/sub", headers=H_).json()
    assert s1["url"] == s2["url"] and s1["url"].startswith("https://sub.example.com/sub/") and s1["awg_in_yaml"] is True
    tok = s1["url"].rsplit("/", 1)[1]
    cy = c.get(f"/sub/{tok}", headers={"User-Agent": "ClashMeta/1.19"})
    assert cy.status_code == 200 and "proxy-groups:" in cy.text and "Subscription-Userinfo" in {k.title() for k in cy.headers}
    assert re.fullmatch(r"upload=\d+; download=\d+; total=\d+; expire=\d+", cy.headers["subscription-userinfo"]), cy.headers["subscription-userinfo"]
    assert cy.headers["profile-update-interval"] == "6" and cy.headers["cache-control"] == "no-store"
    v2 = c.get(f"/sub/{tok}", headers={"User-Agent": "v2rayNG/1.9"})
    links = base64.b64decode(v2.text).decode().split("\n")
    assert len(links) == 2 and all(l.startswith("vless://") for l in links)
    assert c.get(f"/sub/{tok}?format=clash", headers={"User-Agent": "v2rayNG"}).text.startswith("#")      # explicit format wins
    assert c.get("/sub/does-not-exist").status_code == 404 and c.get("/sub/" + "x" * 80).status_code == 404
    c.put(f"/api/peers/{a['id']}", json={"enabled": False}, headers=H_)
    assert c.get(f"/sub/{tok}").status_code == 403, "a disabled account must not receive a profile"
    c.put(f"/api/peers/{a['id']}", json={"enabled": True}, headers=H_)
    assert c.get(f"/sub/{tok}").status_code == 200
    config.PANEL_PUBLIC_URL = ""
    assert c.get(f"/api/peers/{a['id']}/sub", headers=H_).json()["url"] is None
    print("CHECK 3 ok: subscription token stable; Clash vs v2ray by User-Agent; usage header; unknown 404; disabled 403")

    # ===== 4: portal =====
    pl = c.post("/api/portal/login", json={"username": a["portal_username"], "password": a["portal_password"]})
    assert pl.status_code == 200, pl.text
    PH = {"Authorization": "Bearer " + pl.json()["token"]}
    assert "AWG-UDP" in c.get("/api/portal/profile?format=clash", headers=PH).text
    assert c.get("/api/portal/profile?format=links", headers=PH).text.count("vless://") == 2
    assert c.get("/api/portal/profile").status_code == 401
    assert c.get("/api/portal/sub", headers=PH).json()["clash"] is True
    print("CHECK 4 ok: portal profile (clash + links) and sub info, auth required")
    print("\nPROFILE ALL PASSED")
finally:
    stop("mihomo"); stop("client"); stop("server")
    try: httpd.shutdown(); dest_srv.close()
    except Exception: pass
    shutil.rmtree(TMP, ignore_errors=True)
