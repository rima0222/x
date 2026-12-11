# AmneziaWG Panel  (v13: AmneziaWG + Xray Reality)

One panel, two ways to connect. Every user gets BOTH:

* **AmneziaWG** `.conf` (UDP) - fast, best on home internet / Wi-Fi
* **Xray VLESS + Reality** `vless://` link (TCP, looks like normal HTTPS) - for networks that block or
  throttle UDP, e.g. some mobile operators. Same quota, same expiry, same user list.

## Install / update (same one line for both)

```bash
curl -fsSL https://raw.githubusercontent.com/rima0222/Am_wg4/main/install.sh | sudo bash
```
(after you have pushed this folder to that repository) - or, from the unzipped folder:

```bash
sudo bash install.sh
```

* **New server:** installs everything.
* **Existing panel:** updates the code only. Server keys, port, users and AmneziaWG settings are NOT touched;
  Xray is added next to it and every existing user automatically gets a link. Users keep their old config.
* No Xray wanted? `AWG_XRAY=0 sudo bash install.sh`.

## Where users find their links

Panel -> user -> **Config** (QR + link under the WireGuard config), or the user portal `/portal`.

## Ops (on the server, as root)

```bash
bash /opt/awg-panel/ops/diag.sh > /root/diag.txt        # why is CPU/RAM at 100%?
bash /opt/awg-panel/ops/xray-install.sh --update-binary # update Xray to the newest release
bash /opt/awg-panel/ops/xray-install.sh --reconfigure   # new Reality keys/SNI (old vless links stop working)
bash /opt/awg-panel/ops/guard.sh dry-run                # per-user connection limits (optional)
bash /opt/awg-panel/ops/dns.sh bench                    # fastest DNS resolver from this server
bash /opt/awg-panel/ops/upgrade-awg2.sh check           # AmneziaWG 2.0 capability check (optional)
```

Logs: `journalctl -u awg-panel -f`   `journalctl -u awg-xray -f`
