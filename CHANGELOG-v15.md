# v15 - auto-switching UDP/TCP profile, Xray pinned to a tested version

* New per-user **auto profile** (Clash/Mihomo YAML): AmneziaWG UDP + Reality TCP + Reality XHTTP in an `url-test` group.
  Verified with the real Mihomo: UDP dead -> the group chose Reality-TCP by itself and 3 MB flowed.
  Endpoints: `/api/peers/{id}/profile`, `/api/portal/profile`, `/api/peers/{id}/sub`, public `/sub/{token}` (Clash vs v2ray by
  User-Agent, `Subscription-Userinfo` usage header, 403 for disabled/expired/over-quota, 404 unknown).
* **Compatibility fix found by that test:** Xray >= 26.6 rejects Mihomo (and other non-Xray cores) on REALITY. The installer now uses
  the tested Xray 26.3.27 (`ops/XRAY_VERSION`), downgrades a too-new binary on update, and `awg-panel check` flags a mismatch.
  `minClientVer` is also set in the server config (`XRAY_MIN_CLIENT_VER`).
* UI: profile download/copy buttons in the admin config modal and in the portal.
* Tests: `tests/test_profile.py` (real Mihomo + real Xray), `tests/test_cli.sh` updated.
