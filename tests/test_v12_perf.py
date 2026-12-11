"""v12: performance changes must not change behaviour.
 - one `awg show dump` process is shared by all callers inside the cache window
 - live add/remove invalidates the cache (UI never shows a stale peer list)
 - batched stats accounting == the old per-peer accounting (counters, resets, daily total)
 - process list: no sleep, reused Process objects, cached
 - cpu reading never blocks
 - qos `status` is cached, any other action invalidates it
"""
import os, sys, tempfile, time, hashlib, threading

os.environ["PANEL_DB_PATH"] = tempfile.mktemp(suffix=".db")
_salt = os.urandom(16).hex()
os.environ["PANEL_ADMIN_PASSWORD_HASH"] = f"{_salt}${hashlib.pbkdf2_hmac('sha256', b'testpass123', bytes.fromhex(_salt), 200_000).hex()}"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "panel"))

import app.awg as awg
import app.config as config

# ---------- 1+2: dump cache ----------
spawned = []
FAKE = "iface\tpriv\tpub\t51820\toff\n" \
       "PUB_A\t(none)\t203.0.113.5:1000\t10.29.29.2/32\t100\t1000\t2000\t25\n"
def fake_run(cmd, input_text=None, timeout=15):
    if cmd[:2] == ["awg", "show"]:
        spawned.append(cmd)
        return FAKE
    return ""
awg._run = fake_run

awg.invalidate_dump_cache()
for _ in range(20):
    d = awg.dump()
assert len(spawned) == 1 and d["PUB_A"]["rx"] == 1000, (len(spawned), d)
print("CHECK 1 ok: 20 callers inside the window -> exactly 1 `awg show` process")

threads = [threading.Thread(target=awg.dump) for _ in range(30)]
awg.invalidate_dump_cache(); spawned.clear()
[t.start() for t in threads]; [t.join() for t in threads]
assert len(spawned) == 1, len(spawned)
print("CHECK 2 ok: 30 concurrent callers share one process")

awg.add_peer_live("PUB_B", "PSK", "10.29.29.3")
awg.dump()
assert len(spawned) == 2, "add_peer_live must invalidate the cache"
awg.remove_peer_live("PUB_B")
awg.dump()
assert len(spawned) == 3, "remove_peer_live must invalidate the cache"
print("CHECK 3 ok: add/remove invalidate the cache")

awg.DUMP_TTL = 0.05; time.sleep(0.08); awg.dump()
assert len(spawned) == 4
awg.DUMP_TTL = 1.5
print("CHECK 4 ok: cache expires after its TTL")

# ---------- app under test ----------
live = {}
awg.dump = lambda: {k: dict(v) for k, v in live.items()}
awg.add_peer_live = lambda *a, **k: None
awg.remove_peer_live = lambda *a, **k: None
n = [0]
def gk(): n[0] += 1; return f"PRIV{n[0]}"
awg.genkey, awg.pubkey, awg.genpsk = gk, lambda k: "PUB" + k, lambda: "PSK"
from pathlib import Path
conf = Path(tempfile.mktemp(suffix=".conf")); conf.write_text("[Interface]\nPrivateKey = X\nListenPort = 1\n")
config.WG_CONF_PATH = conf

from fastapi.testclient import TestClient
from app.main import app
import app.main as m
import app.database as db
c = TestClient(app); c.__enter__()
H = {"Authorization": "Bearer " + c.post("/api/login", json={"username": "admin", "password": "testpass123"}).json()["token"]}
a = c.post("/api/peers", json={"name": "a"}, headers=H).json()
b = c.post("/api/peers", json={"name": "b"}, headers=H).json()

def stats(pid):
    with db.cursor() as cur:
        cur.execute("SELECT * FROM peer_stats WHERE peer_id=?", (pid,))
        return dict(cur.fetchone())
def pk(pid):
    with db.cursor() as cur:
        cur.execute("SELECT public_key FROM peers WHERE id=?", (pid,))
        return cur.fetchone()["public_key"]

pa, pb = pk(a["id"]), pk(b["id"])

# ---------- 5: batched accounting ----------
live[pa] = {"endpoint": "(none)", "allowed_ips": "x", "latest_handshake": 5, "rx": 1000, "tx": 2000}
live[pb] = {"endpoint": "(none)", "allowed_ips": "x", "latest_handshake": 6, "rx": 10, "tx": 20}
m._stats_tick()
sa = stats(a["id"]); assert (sa["cumulative_rx"], sa["cumulative_tx"], sa["last_rx"], sa["last_tx"]) == (1000, 2000, 1000, 2000), sa
live[pa].update(rx=1500, tx=2600)                      # +500 / +600
live[pb].update(rx=5, tx=5)                            # counter reset (tunnel restart): count the new value
m._stats_tick()
sa, sb = stats(a["id"]), stats(b["id"])
assert (sa["cumulative_rx"], sa["cumulative_tx"]) == (1500, 2600), sa
assert (sb["cumulative_rx"], sb["cumulative_tx"]) == (15, 25), sb   # 10+5, 20+5
today = time.strftime("%Y-%m-%d", time.gmtime())
with db.cursor() as cur:
    cur.execute("SELECT rx, tx FROM daily_usage WHERE date=?", (today,)); d = cur.fetchone()
assert (d["rx"], d["tx"]) == (1500 + 15, 2600 + 25), dict(d)
live[pa].update(rx=1500, tx=2600); m._stats_tick()      # no change -> nothing added
assert stats(a["id"])["cumulative_rx"] == 1500
live.clear(); m._stats_tick()                           # empty dump must not crash or zero anything
assert stats(a["id"])["cumulative_rx"] == 1500
print("CHECK 5 ok: batched accounting = per-peer deltas, resets handled, daily total right, empty dump safe")

# ---------- 6: process list ----------
t0 = time.time(); r1 = c.get("/api/server/processes?sort=mem&limit=5", headers=H); dt = time.time() - t0
assert r1.status_code == 200 and 1 <= len(r1.json()) <= 5, r1.text
assert dt < 0.4, f"process list took {dt:.2f}s (old version slept 0.4s)"
row = r1.json()[0]
assert {"pid", "name", "cmd", "rss", "mem_percent", "cpu_percent", "protected"} <= set(row), row
t0 = time.time(); r2 = c.get("/api/server/processes?sort=mem&limit=5", headers=H); assert r2.json() == r1.json()
assert time.time() - t0 < 0.1, "second call inside the cache window must be instant"
r3 = c.get("/api/server/processes?sort=cpu&limit=3", headers=H); assert r3.status_code == 200 and len(r3.json()) <= 3
assert c.get("/api/server/processes").status_code == 401
print(f"CHECK 6 ok: process list in {dt*1000:.0f} ms (was >=400), cached, sortable, auth required")

# ---------- 7: cpu ----------
t0 = time.time()
for _ in range(50): m._cpu_percent()
assert time.time() - t0 < 0.2
assert 0 <= m._cpu_percent() <= 100
ov = c.get("/api/server/overview", headers=H).json(); assert 0 <= ov["cpu_percent"] <= 100
sy = c.get("/api/system", headers=H).json(); assert "cpu_percent" in sy and sy["total_peers"] == 2
print("CHECK 7 ok: cpu reading never blocks; /api/system and /api/server/overview still work")

# ---------- 8: qos status cache ----------
calls = []
def fake_unc(action):
    calls.append(action); return {"mode": "none", "applied_rate_mbit": 0, "auto_mbit": 0, "enabled": False}
m._qos_run_uncached = fake_unc
m._qos_cache.update(t=0.0, val=None)
for _ in range(10): m._qos_run("status")
assert calls == ["status"], calls
m._qos_run("apply"); m._qos_run("status")
assert calls == ["status", "apply", "status"], calls
print("CHECK 8 ok: qos status cached; apply/remeasure invalidate it")

# ---------- 9: sqlite pragmas ----------
with db.cursor() as cur:
    assert cur.execute("PRAGMA synchronous").fetchone()[0] == 1        # NORMAL
    assert cur.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
print("CHECK 9 ok: WAL + synchronous=NORMAL")

print("\nV12 PERF ALL PASSED")
