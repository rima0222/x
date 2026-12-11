"""An existing v11/v12 database must upgrade in place: every user gets a stable xray uuid."""
import os, sys, sqlite3, tempfile, uuid
db = tempfile.mktemp(suffix=".db")
os.environ["PANEL_DB_PATH"] = db
# the OLD schema (no xray_uuid column, no xray_stats table), with 3 existing users
c = sqlite3.connect(db)
c.executescript("""
CREATE TABLE peers (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, public_key TEXT UNIQUE NOT NULL,
  private_key TEXT NOT NULL, preshared_key TEXT NOT NULL, ip_address TEXT UNIQUE NOT NULL, note TEXT DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL, expires_at INTEGER, data_limit_bytes INTEGER);
CREATE TABLE peer_stats (peer_id INTEGER PRIMARY KEY REFERENCES peers(id) ON DELETE CASCADE,
  cumulative_rx INTEGER NOT NULL DEFAULT 0, cumulative_tx INTEGER NOT NULL DEFAULT 0, last_rx INTEGER NOT NULL DEFAULT 0,
  last_tx INTEGER NOT NULL DEFAULT 0, last_handshake INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0);
""")
for i in range(3):
    c.execute("INSERT INTO peers (name, public_key, private_key, preshared_key, ip_address, created_at) VALUES (?,?,?,?,?,?)",
              (f"old{i}", f"pub{i}", f"priv{i}", "psk", f"10.29.29.{i+2}", 1700000000 + i))
    c.execute("INSERT INTO peer_stats (peer_id, cumulative_rx) VALUES (?, ?)", (i + 1, 1000 * (i + 1)))
c.commit(); c.close()

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "panel"))
import app.database as d
d.init_db(); d.init_db()                       # twice: idempotent
c = sqlite3.connect(db)
first = [r[0] for r in c.execute("SELECT xray_uuid FROM peers ORDER BY id")]
assert len(first) == 3 and all(first) and len(set(first)) == 3, first
[uuid.UUID(x) for x in first]
d.init_db()
assert [r[0] for r in c.execute("SELECT xray_uuid FROM peers ORDER BY id")] == first, "uuids must survive restarts"
assert c.execute("SELECT name FROM sqlite_master WHERE name='xray_stats'").fetchone()
assert [r[0] for r in c.execute("SELECT cumulative_rx FROM peer_stats ORDER BY peer_id")] == [1000, 2000, 3000], "old data untouched"
print("MIGRATION OK: old database upgraded in place, 3 users got stable valid xray uuids, old counters untouched")
