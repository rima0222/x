#!/usr/bin/env bash
# Installs / updates the Xray (VLESS + Reality) transport next to AmneziaWG.
# Called by install.sh (fresh install AND upgrade); can also be run by hand:
#
#   sudo bash /opt/awg-panel/ops/xray-install.sh                 # install, or just make sure it is healthy
#   sudo bash /opt/awg-panel/ops/xray-install.sh --update-binary # update the Xray binary to the latest release
#   sudo bash /opt/awg-panel/ops/xray-install.sh --reconfigure   # NEW keys / SNI / ports (old vless:// links stop working!)
#   AWG_XRAY=0 ...                                               # skip entirely
#   AWG_XRAY_SNI=www.example.com  AWG_XRAY_PORT=443  AWG_XRAY_XHTTP=0   # optional overrides
#
# Safe by design: AmneziaWG, its users and its keys are never touched; if anything here fails the
# panel simply keeps running without Xray (XRAY_ENABLED is only switched on at the very end).
set -uo pipefail

ETC_DIR=/etc/awg-panel
ENV_FILE="${ETC_DIR}/panel.env"
INSTALL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd)"
XRAY_BIN=/usr/local/bin/awg-xray
XRAY_CONF="${ETC_DIR}/xray.json"
# The Xray version this panel is tested with (ops/XRAY_VERSION). NOT "latest" on purpose: Xray >= 26.6 changed the
# REALITY server so that third-party cores (Mihomo/Clash apps, and others) are rejected with "authentication failed".
# Override at your own risk:  AWG_XRAY_VERSION=26.11.9 ...   or   AWG_XRAY_VERSION=latest ...
PINNED_FILE="$(dirname "${BASH_SOURCE[0]}")/XRAY_VERSION"
PINNED_VERSION="v$(tr -d 'v[:space:]' < "$PINNED_FILE" 2>/dev/null)"; [ "$PINNED_VERSION" = "v" ] && PINNED_VERSION="v26.3.27"
SNI_CANDIDATES="www.speedtest.net dl.google.com www.samsung.com www.nvidia.com www.amd.com www.asus.com addons.mozilla.org"

log()  { echo "[xray] $*"; }
warn() { echo "[xray][!] $*"; }
envget() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2-; }
set_env() {
  if grep -qE "^$1=" "$ENV_FILE" 2>/dev/null; then sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"; else echo "$1=$2" >> "$ENV_FILE"; fi
}

MODE=""
BIN_CHANGED=0
for a in "$@"; do case "$a" in --update-binary) MODE=update ;; --reconfigure) MODE=reconfigure ;; esac; done

[ "${AWG_XRAY:-1}" = "0" ] && { log "skipped (AWG_XRAY=0)"; exit 0; }
[ "$(id -u)" -eq 0 ] || { warn "run as root"; exit 1; }
[ -f "$ENV_FILE" ] || { warn "${ENV_FILE} not found - install the panel first"; exit 1; }

# ---------------------------------------------------------------- binary
case "$(uname -m)" in
  x86_64|amd64)  ASSET="Xray-linux-64.zip" ;;
  aarch64|arm64) ASSET="Xray-linux-arm64-v8a.zip" ;;
  *) warn "unsupported CPU $(uname -m) - Xray skipped (AmneziaWG keeps working)"; exit 0 ;;
esac

install_binary() {
  command -v unzip >/dev/null 2>&1 || { apt-get install -y unzip >/dev/null 2>&1 || { warn "unzip missing"; return 1; }; }
  local tag tmp want="${AWG_XRAY_VERSION:-$PINNED_VERSION}"
  if [ "$want" = "latest" ]; then
    tag="$(curl -fsSL -m 20 https://api.github.com/repos/XTLS/Xray-core/releases/latest 2>/dev/null | grep -m1 '"tag_name"' | sed -E 's/.*"(v[0-9][^"]*)".*/\1/')"
    tag="${tag:-$PINNED_VERSION}"
    warn "using the NEWEST Xray (${tag}), not the tested ${PINNED_VERSION}: Mihomo/Clash-based apps may not connect."
  else
    tag="v${want#v}"
    [ "$tag" != "$PINNED_VERSION" ] && warn "using Xray ${tag} instead of the tested ${PINNED_VERSION}."
  fi
  if [ "$MODE" = "update" ] && [ -x "$XRAY_BIN" ]; then
    local cur; cur="$("$XRAY_BIN" version 2>/dev/null | head -1 | awk '{print $2}')"
    if [ -n "$cur" ] && [ "$cur" = "${tag#v}" ]; then log "Xray ${cur} is already the newest release"; return 0; fi
    if [ "$tag" = "$PINNED_VERSION" ]; then log "Xray ${cur:-?} -> ${tag#v} (the version this panel is tested with)"; else log "Xray ${cur:-?} -> ${tag#v}"; fi
  fi
  tmp="$(mktemp -d)"
  log "downloading Xray ${tag} (${ASSET}) ..."
  if ! curl -fsSL -m 180 -o "${tmp}/x.zip" "https://github.com/XTLS/Xray-core/releases/download/${tag}/${ASSET}" \
     || ! curl -fsSL -m 30 -o "${tmp}/x.dgst" "https://github.com/XTLS/Xray-core/releases/download/${tag}/${ASSET}.dgst"; then
    warn "download failed (is github.com reachable from this server?)"; rm -rf "$tmp"; return 1
  fi
  local want have
  want="$(grep -iE '^SHA2-256=|^SHA256=' "${tmp}/x.dgst" | head -1 | sed -E 's/.*= *//' | tr -d '[:space:]')"
  have="$(sha256sum "${tmp}/x.zip" | cut -d' ' -f1)"
  if [ -z "$want" ] || [ "$want" != "$have" ]; then
    warn "checksum mismatch (expected ${want:-none}, got ${have}) - NOT installing"; rm -rf "$tmp"; return 1
  fi
  unzip -oq -j "${tmp}/x.zip" xray -d "$tmp" || { warn "unzip failed"; rm -rf "$tmp"; return 1; }
  install -m 755 "${tmp}/xray" "${XRAY_BIN}.new" && mv -f "${XRAY_BIN}.new" "$XRAY_BIN"
  rm -rf "$tmp"
  BIN_CHANGED=1
  log "installed $("$XRAY_BIN" version 2>/dev/null | head -1)"
}

if [ ! -x "$XRAY_BIN" ] || [ "$MODE" = "update" ]; then
  install_binary || { [ -x "$XRAY_BIN" ] || { warn "Xray not installed - the panel continues with AmneziaWG only"; exit 0; }; }
fi

# ---------------------------------------------------------------- service unit
install_unit() {
  cat > /etc/systemd/system/awg-xray.service <<EOF
[Unit]
Description=Xray (VLESS + Reality) for the AWG panel
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=${XRAY_BIN} run -config ${XRAY_CONF}
Restart=always
RestartSec=3
LimitNOFILE=1048576
# only what a proxy needs: bind 443, nothing else
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
AmbientCapabilities=CAP_NET_BIND_SERVICE
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=true
PrivateTmp=true
MemoryMax=500M
TasksMax=4096

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
}

open_firewall() {
  command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active" || return 0
  local p
  for p in "$(envget XRAY_PORT)" "$(envget XRAY_XHTTP_PORT)"; do
    [ -n "$p" ] && [ "$p" != "0" ] && ufw allow "${p}/tcp" >/dev/null 2>&1
  done
  return 0
}

# ---------------------------------------------------------------- already configured?
if [ "$(envget XRAY_ENABLED)" = "1" ] && [ -n "$(envget XRAY_PRIVATE_KEY)" ] && [ "$MODE" != "reconfigure" ]; then
  log "already configured (port $(envget XRAY_PORT), SNI $(envget XRAY_SNI)) - keeping keys and links unchanged"
  install_unit
  systemctl enable awg-xray >/dev/null 2>&1
  # restart only when a NEW binary was installed (a restart briefly drops the Xray connections) or it is down
  if [ "$BIN_CHANGED" = 1 ]; then systemctl restart awg-xray; else systemctl is-active --quiet awg-xray || systemctl restart awg-xray; fi
  open_firewall
  exit 0
fi

# ---------------------------------------------------------------- fresh configuration
systemctl stop awg-xray >/dev/null 2>&1 || true
port_free() { ! ss -Hltn "sport = :$1" 2>/dev/null | grep -q .; }
pick_port() { # $1 = preferred ; rest = fallbacks ; avoids ports already chosen in $USED
  local p
  for p in "$@"; do
    case " ${USED:-} " in *" $p "*) continue ;; esac
    if port_free "$p"; then echo "$p"; return 0; fi
  done
  return 1
}
USED=""
PORT="$(pick_port "${AWG_XRAY_PORT:-443}" 8443 2053 2083 2087 2096)" || { warn "no free TCP port found - Xray skipped"; exit 0; }
[ "$PORT" != "${AWG_XRAY_PORT:-443}" ] && warn "TCP ${AWG_XRAY_PORT:-443} is busy (another service uses it) - using ${PORT}. Reality works best on 443."
USED="$PORT"
XPORT=0
if [ "${AWG_XRAY_XHTTP:-1}" = "1" ]; then
  XPORT="$(pick_port 8443 2053 2083 2087 2096 9443)" || XPORT=0
fi

# a real, reachable HTTPS site that speaks TLS 1.3 + HTTP/2 (Reality borrows its handshake)
test_sni() { [ "$(curl -sS -o /dev/null -m 7 --tlsv1.3 --http2 -w '%{http_version}' "https://$1/" 2>/dev/null)" = "2" ]; }
SNI="${AWG_XRAY_SNI:-}"
if [ -n "$SNI" ]; then
  test_sni "$SNI" || warn "${SNI} did not answer with TLS 1.3 + HTTP/2 from this server - Reality needs that"
else
  for c in $(shuf -e $SNI_CANDIDATES); do
    if test_sni "$c"; then SNI="$c"; break; fi
  done
  if [ -z "$SNI" ]; then
    SNI="$(shuf -e $SNI_CANDIDATES | head -1)"
    warn "none of the candidate sites answered from here; using ${SNI}. Set AWG_XRAY_SNI=<site> and re-run with --reconfigure if clients cannot connect."
  fi
fi

KEYS="$("$XRAY_BIN" x25519 2>/dev/null)"
PRIV="$(echo "$KEYS" | grep -i 'private' | head -1 | awk '{print $NF}')"
PUB="$(echo "$KEYS" | grep -iE 'public|password' | head -1 | awk '{print $NF}')"
[ -n "$PRIV" ] && [ -n "$PUB" ] || { warn "could not generate Reality keys - Xray skipped"; exit 0; }
SHORT_ID="$(openssl rand -hex 8)"
XPATH="/$(openssl rand -hex 4)"

set_env XRAY_BIN "$XRAY_BIN"
set_env XRAY_CONF_PATH "$XRAY_CONF"
set_env XRAY_PORT "$PORT"
set_env XRAY_XHTTP_PORT "$XPORT"
set_env XRAY_XHTTP_PATH "$XPATH"
set_env XRAY_SNI "$SNI"
set_env XRAY_PRIVATE_KEY "$PRIV"
set_env XRAY_PUBLIC_KEY "$PUB"
set_env XRAY_SHORT_ID "$SHORT_ID"
chmod 600 "$ENV_FILE"

# first config (no users yet - the panel adds them live and keeps this file in sync)
if ! ( cd "$INSTALL_DIR" && "${INSTALL_DIR}/venv/bin/python" -c 'from app import xray; xray.write_config([])' ) 2>/tmp/xray-gen.err; then
  warn "could not write ${XRAY_CONF}: $(tail -1 /tmp/xray-gen.err) - Xray skipped"; exit 0
fi
if ! "$XRAY_BIN" run -test -config "$XRAY_CONF" >/tmp/xray-test.out 2>&1; then
  warn "generated config rejected by Xray - Xray skipped:"; tail -3 /tmp/xray-test.out; exit 0
fi

install_unit
systemctl enable awg-xray >/dev/null 2>&1
systemctl restart awg-xray
for _ in 1 2 3 4 5 6 7 8 9 10; do
  systemctl is-active --quiet awg-xray && ss -Hltn "sport = :$PORT" 2>/dev/null | grep -q . && break
  sleep 1
done
if ! systemctl is-active --quiet awg-xray || ! ss -Hltn "sport = :$PORT" 2>/dev/null | grep -q .; then
  warn "service did not come up - Xray left OFF. See: journalctl -u awg-xray -n 30"; exit 0
fi
set_env XRAY_ENABLED 1
open_firewall
log "ON  -  VLESS+Reality TCP :${PORT}$( [ "$XPORT" != 0 ] && echo " , XHTTP :${XPORT}")  SNI ${SNI}"
log "restart the panel (systemctl restart awg-panel) so it picks this up; install.sh does that for you."
exit 0
