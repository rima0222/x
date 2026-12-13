# AmneziaWG Panel  (v14: AmneziaWG + Xray Reality + one-command management)

One panel, two ways to connect. Every user gets BOTH:

* **AmneziaWG** `.conf` (UDP) - fast, best on home internet / Wi-Fi
* **Xray VLESS + Reality** `vless://` link (TCP, looks like normal HTTPS) - for networks that block or
  throttle UDP, e.g. some mobile operators. Same quota, same expiry, same user list.

## One line: install, update, check, uninstall

```bash
# install - or update if it is already installed (panel code + Xray + AmneziaWG, configs untouched)
curl -fsSL https://raw.githubusercontent.com/rima0222/x/main/install.sh | sudo bash

# look without changing anything
curl -fsSL https://raw.githubusercontent.com/rima0222/x/main/install.sh | sudo bash -s -- status
curl -fsSL https://raw.githubusercontent.com/rima0222/x/main/install.sh | sudo bash -s -- check

# remove everything (a backup of the user database is saved in /root first)
curl -fsSL https://raw.githubusercontent.com/rima0222/x/main/install.sh | sudo bash -s -- uninstall --yes
```

After the first install there is also a local command (no internet needed to run it):

```bash
sudo awg-panel                 # menu
sudo awg-panel status          # versions of panel / Xray / AmneziaWG, services, users, obfuscation profile
sudo awg-panel check           # same + is a newer version available?
sudo awg-panel update          # everything   |   update panel / xray / awg   for one part
sudo awg-panel obf             # obfuscation profile;   obf junk on|off;   obf awg2 check|apply --yes|rollback
sudo awg-panel diag            # why is CPU/RAM at 100%?
sudo awg-panel uninstall       # --yes --purge --no-backup
```

What an update does (existing installation):
* panel code -> newest from the repository; users, keys, port, admin login are NOT touched
* AmneziaWG module + tools -> newest from the package repository; the tunnel is re-created ONLY if a new version
  was really installed (users reconnect by themselves, no config changes), verified, rolled back if it fails
* Xray -> newest release (SHA-256 checked); restarted only if a newer binary was installed
* nothing happens (and nobody is disconnected) when everything is already the newest

## Traffic pattern (anti-DPI)

* Every NEW client config gets its own junk-packet pattern (Jc / Jmin / Jmax), stable per user - there is no single
  fingerprint shared by all users. Client-side only: the server and old configs keep working. Switch: `awg-panel obf junk off`.
* AmneziaWG 2.0 profile (S3/S4, header ranges): `awg-panel obf awg2 check` then `apply --yes`. This changes the server
  parameters, so ALL users must import a new config - that is why it is a separate, explicit step.
* Xray Reality is the second, independent transport (looks like HTTPS to a real website).

## Where users find their links

Panel -> user -> **Config** (WireGuard config, then Xray QR + links), or the user portal `/portal`.

Logs: `journalctl -u awg-panel -f`   `journalctl -u awg-xray -f`
