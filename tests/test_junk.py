"""Per-user junk pattern: stable, in-range, varied across users, switchable, server untouched."""
import os, sys, tempfile, re
os.environ["PANEL_DB_PATH"] = tempfile.mktemp(suffix=".db")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "panel"))
import app.config as c, app.awg as a
c.SERVER_PUBLIC_KEY, c.SERVER_ENDPOINT, c.SERVER_PORT = "SRV", "1.2.3.4", 40000
c.AWG_S1, c.AWG_S2, c.AWG_JC, c.AWG_JMIN, c.AWG_JMAX = "30", "40", "4", "40", "70"

def parse(cfg): return {k: v for k, v in re.findall(r"^(\w+) = (.*)$", cfg, re.M)}

assert c.RANDOMIZE_JUNK is True, "default must be ON"
seen = set()
for i in range(300):
    d = parse(a.build_client_config(f"PRIVKEY{i}", f"10.29.29.{i % 250 + 2}", "PSK"))
    jc, jmin, jmax = int(d["Jc"]), int(d["Jmin"]), int(d["Jmax"])
    assert 3 <= jc <= 6 and 64 <= jmin <= 89 and jmin + 50 <= jmax <= jmin + 250, d
    assert d["S1"] == "30" and d["S2"] == "40", "server-matched fields must not change"
    seen.add((jc, jmin, jmax))
assert len(seen) > 100, f"only {len(seen)} distinct patterns for 300 users"
print(f"CHECK 1 ok: 300 users -> {len(seen)} distinct junk patterns, all inside the documented ranges, S1/S2 untouched")

x1 = a.build_client_config("PRIVKEY7", "10.29.29.9", "PSK"); x2 = a.build_client_config("PRIVKEY7", "10.29.29.9", "PSK")
assert x1 == x2
print("CHECK 2 ok: the same user always gets the same config (re-download / QR never changes)")

c.RANDOMIZE_JUNK = False
d = parse(a.build_client_config("PRIVKEY7", "10.29.29.9", "PSK"))
assert (d["Jc"], d["Jmin"], d["Jmax"]) == ("4", "40", "70")
print("CHECK 3 ok: AWG_RANDOMIZE_JUNK=0 -> server-wide values again (old behaviour)")
print("\nJUNK ALL PASSED")
