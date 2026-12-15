#!/usr/bin/env bash
# Tests the `awg-panel` management tool against a fake install (no root services needed).
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"; CLI="$HERE/panel/ops/awg-panel"
T="$(mktemp -d)"; mkdir -p "$T/etc" "$T/opt" "$T/stubs"
export AWG_ETC_DIR="$T/etc" AWG_INSTALL_DIR="$T/opt" PATH="$T/stubs:$PATH"
fail() { echo "FAIL: $*"; exit 1; }

cat > "$T/stubs/curl" <<'STUB'
#!/bin/bash
for a in "$@"; do u="$a"; done
case "$u" in
  *raw.githubusercontent.com*VERSION) [ -n "${FAKE_REMOTE_VERSION:-}" ] && echo "$FAKE_REMOTE_VERSION" || exit 6 ;;
  *api.github.com/repos/XTLS*) echo "{\"tag_name\": \"v${FAKE_XRAY:-26.11.9}\"}" ;;
  *) exit 6 ;;
esac
STUB
cat > "$T/stubs/systemctl" <<'STUB'
#!/bin/bash
echo "systemctl $*" >> "$T_LOG"; case "$1" in is-active) exit 0 ;; esac; exit 0
STUB
cat > "$T/stubs/xraybin" <<'STUB'
#!/bin/bash
echo "Xray ${FAKE_XRAY_LOCAL:-26.3.27} (Xray, Penetrates Everything.)"
STUB
cat > "$T/stubs/git" <<'STUB'
#!/bin/bash
exit 1
STUB
chmod +x "$T/stubs/"*; export T_LOG="$T/log"

# --- 1: not installed ---
out="$(bash "$CLI" status 2>&1)"; rc=$?
[ $rc -ne 0 ] && echo "$out" | grep -q "not installed" || fail "status on a server without the panel: $out"
echo "CHECK 1 ok: 'status' on a server without the panel says so"

# --- fake install ---
cat > "$T/etc/panel.env" <<EOT
AWG_ENDPOINT=203.0.113.9
AWG_PORT=51820
PANEL_PORT=8787
AWG_INTERFACE=awg0
XRAY_ENABLED=1
XRAY_BIN=$T/stubs/xraybin
XRAY_PORT=443
XRAY_XHTTP_PORT=8443
XRAY_SNI=dl.google.com
PANEL_REPO_URL=https://github.com/rima0222/x.git
PANEL_REPO_REF=main
EOT
echo 14 > "$T/opt/VERSION"; mkdir -p "$T/opt/ops"; echo 26.3.27 > "$T/opt/ops/XRAY_VERSION"

out="$(bash "$CLI" status 2>&1)"
echo "$out" | grep -q "Panel         v14" || fail "panel version: $out"
echo "$out" | grep -q "AmneziaWG 1.x (classic)" || fail "profile: $out"
echo "$out" | grep -q "Xray          v26.3.27" && echo "$out" | grep -q "SNI dl.google.com" && echo "$out" | grep -q "tested version" || fail "xray line: $out"
echo "$out" | grep -q "TCP 443, XHTTP 8443" || fail "ports: $out"
echo "CHECK 2 ok: status shows panel/Xray/AmneziaWG versions, ports, profile"

# --- 3: check -> update detection ---
out="$(FAKE_REMOTE_VERSION=15 bash "$CLI" check 2>&1)"
echo "$out" | grep -q "UPDATE.*v15 available" || fail "panel update not detected: $out"
out="$(FAKE_XRAY_LOCAL=26.11.9 bash "$CLI" status 2>&1)"
echo "$out" | grep -q "newer than the tested v26.3.27" || fail "a too-new Xray must be flagged: $out"
out="$(FAKE_XRAY_LOCAL=25.12.8 bash "$CLI" status 2>&1)"
echo "$out" | grep -q "UPDATE.*v26.3.27 (tested) available" || fail "an older Xray must be offered the tested version: $out"
out="$(FAKE_REMOTE_VERSION=14 bash "$CLI" check 2>&1)"
echo "$out" | grep -q "Panel         v14   up to date" || fail "up-to-date not shown: $out"
out="$(FAKE_REMOTE_VERSION=9 bash "$CLI" check 2>&1)"; echo "$out" | grep -q "up to date" || fail "an OLDER remote must not be offered as update: $out"
out="$(FAKE_REMOTE_VERSION=14.1 bash "$CLI" check 2>&1)"; echo "$out" | grep -q "UPDATE.*v14.1" || fail "14.1 > 14: $out"
out="$(bash "$CLI" check 2>&1)"; echo "$out" | grep -q "could not reach" || fail "offline case: $out"
echo "CHECK 3 ok: 'check' flags newer panel, tested-vs-too-new/old Xray, ignores older, handles 14.1>14 and offline"

# --- 4: obf ---
out="$(bash "$CLI" obf show 2>&1)"; echo "$out" | grep -q "classic" || fail "obf show: $out"
bash "$CLI" obf junk off >/dev/null 2>&1; grep -q "^AWG_RANDOMIZE_JUNK=0" "$T/etc/panel.env" || fail "junk off not saved"
bash "$CLI" obf junk on  >/dev/null 2>&1; grep -q "^AWG_RANDOMIZE_JUNK=1" "$T/etc/panel.env" || fail "junk on not saved"
[ "$(grep -c '^AWG_RANDOMIZE_JUNK=' "$T/etc/panel.env")" = 1 ] || fail "duplicate env keys"
grep -q "systemctl restart awg-panel" "$T_LOG" || fail "panel must be restarted after the switch"
echo "AWG_S3=13" >> "$T/etc/panel.env"; bash "$CLI" obf show | grep -q "AmneziaWG 2.0" || fail "2.0 profile not detected"
echo "CHECK 4 ok: obf show / junk on|off (one env key, panel restarted) / 2.0 detection"

# --- 5: update failure paths + usage ---
out="$(bash "$CLI" update 2>&1)"; rc=$?
[ $rc -ne 0 ] && echo "$out" | grep -q "could not download the repository" || fail "update with unreachable repo: $out"
bash "$CLI" update bogus >/dev/null 2>&1; [ $? -eq 2 ] || fail "bad update target must exit 2"
bash "$CLI" nonsense >/dev/null 2>&1; [ $? -eq 2 ] || fail "unknown command must exit 2"
bash "$CLI" help | grep -q "awg-panel update" || fail "help"
[ "$(bash "$CLI" version)" = "awg-panel v14" ] || fail "version"
echo "CHECK 5 ok: update reports an unreachable repo cleanly, bad arguments exit 2, help/version"

rm -rf "$T"; echo; echo "CLI ALL PASSED"
