# v13 - Xray (VLESS + Reality) next to AmneziaWG

* New `app/xray.py` + `ops/xray-install.sh`: Xray-core installed from the official release (SHA-256 verified),
  own service `awg-xray`, own binary name (no clash with x-ui / other Xray installs).
* Two inbounds: TCP+Vision on 443 (falls back to 8443/2053/... if busy) and XHTTP (optional, `AWG_XRAY_XHTTP=0` to skip).
* Users are added/removed LIVE through Xray's API: other users are never disconnected.
* One quota: Xray traffic is added to the same per-user counters; online status shows "online (Xray)".
* Panel UI + /portal show link + QR per inbound.
* Safety: the control API is only on 127.0.0.1 and unreachable from tunnel users; tunnel users cannot reach the
  server's loopback/private networks (Xray's built-in policy + explicit routing rule).
* Existing databases upgrade in place (every user gets a stable UUID).
* Tests: `tests/test_xray.py` runs the REAL Xray binary on loopback (links connect, stats, live add/remove, routing),
  `tests/test_migration.py`, plus all earlier suites.

(v12: panel performance, diag/guard/dns/upgrade-awg2 scripts - see CHANGELOG-v12.md)
