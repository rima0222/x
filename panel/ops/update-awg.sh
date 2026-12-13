#!/usr/bin/env bash
# Updates the AmneziaWG kernel module + tools (apt packages `amneziawg`, `amneziawg-tools`) to the newest
# release and loads it. Server keys, users, ports and every client config stay EXACTLY as they are.
#
#   update-awg.sh            update if a newer version exists
#   update-awg.sh --check    only report (no changes)
#
# What happens when a new version is installed:
#   1. DKMS rebuilds the kernel module for the running kernel
#   2. the existing config is validated with the NEW awg-quick (`strip`)
#   3. the tunnel is re-created so the new module is actually used  -> users are disconnected for a few
#      seconds and reconnect on their own (PersistentKeepalive); nothing has to be re-imported
#   4. if the tunnel does not come back, the previous package versions are restored automatically
set -uo pipefail

ETC_DIR="${AWG_ETC_DIR:-/etc/awg-panel}"
ENV_FILE="${ETC_DIR}/panel.env"
envget() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2-; }
IFACE="$(envget AWG_INTERFACE)"; IFACE="${IFACE:-awg0}"
CONF="$(envget AWG_CONF_PATH)"; CONF="${CONF:-/etc/amnezia/amneziawg/${IFACE}.conf}"
LOG=/var/log/awg-panel-update.log

log()  { echo "[awg-update] $*"; }
warn() { echo "[awg-update][!] $*"; }

CHECK=0; [ "${1:-}" = "--check" ] && CHECK=1
[ "${AWG_SKIP_PKG_UPDATE:-0}" = "1" ] && { log "skipped (AWG_SKIP_PKG_UPDATE=1)"; exit 0; }
command -v apt-get >/dev/null 2>&1 || { warn "apt not available - skipping"; exit 0; }
[ "$CHECK" = 1 ] || [ "$(id -u)" -eq 0 ] || { warn "run as root"; exit 1; }

ver() { dpkg-query -W -f='${Version}' "$1" 2>/dev/null || true; }
cand() { apt-cache policy "$1" 2>/dev/null | awk '/Candidate:/ {print $2}'; }

if [ "$(ver amneziawg-tools)" = "" ] && [ "$(ver amneziawg)" = "" ]; then
  warn "the amneziawg packages are not installed (installed some other way?) - nothing to update"; exit 0
fi

[ "$CHECK" = 1 ] || apt-get update -qq >/dev/null 2>&1 || { warn "apt update failed (no internet / PPA unreachable?) - keeping the installed version"; exit 0; }

OLD_MOD="$(ver amneziawg)"; OLD_TOOLS="$(ver amneziawg-tools)"
NEW_MOD="$(cand amneziawg)"; NEW_TOOLS="$(cand amneziawg-tools)"
echo "amneziawg        installed: ${OLD_MOD:-none}   latest: ${NEW_MOD:-?}"
echo "amneziawg-tools  installed: ${OLD_TOOLS:-none}   latest: ${NEW_TOOLS:-?}"

NEED=0
[ -n "$NEW_MOD" ]   && [ "$NEW_MOD" != "(none)" ]   && [ "$NEW_MOD" != "$OLD_MOD" ]     && NEED=1
[ -n "$NEW_TOOLS" ] && [ "$NEW_TOOLS" != "(none)" ] && [ "$NEW_TOOLS" != "$OLD_TOOLS" ] && NEED=1
if [ "$NEED" = 0 ]; then log "already up to date"; exit 0; fi
[ "$CHECK" = 1 ] && { log "update AVAILABLE"; exit 10; }

log "upgrading ..."
if ! DEBIAN_FRONTEND=noninteractive apt-get install -y --only-upgrade amneziawg amneziawg-tools >"$LOG" 2>&1; then
  warn "package upgrade failed - keeping what is running. Details: $LOG"
  # a half-configured DKMS package must not be left behind
  DEBIAN_FRONTEND=noninteractive dpkg --configure -a >>"$LOG" 2>&1 || true
  exit 0
fi

NEW_MOD="$(ver amneziawg)"; NEW_TOOLS="$(ver amneziawg-tools)"
log "installed: amneziawg ${OLD_MOD:-none} -> ${NEW_MOD}   tools ${OLD_TOOLS:-none} -> ${NEW_TOOLS}"

rollback() {
  warn "the tunnel did not come back with the new version - restoring ${OLD_MOD:-?} / ${OLD_TOOLS:-?}"
  if [ -n "$OLD_MOD" ] && [ -n "$OLD_TOOLS" ]; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y --allow-downgrades \
      "amneziawg=${OLD_MOD}" "amneziawg-tools=${OLD_TOOLS}" >>"$LOG" 2>&1 || warn "automatic downgrade failed, see $LOG"
  fi
  modprobe amneziawg 2>/dev/null || true
  systemctl restart "awg-quick@${IFACE}" 2>/dev/null || true
}

# validate the existing config with the NEW tools BEFORE touching the running tunnel
if [ -f "$CONF" ] && ! awg-quick strip "$CONF" >/dev/null 2>"$LOG.strip"; then
  warn "the new awg-quick rejects the current config ($(head -1 "$LOG.strip")). Not restarting the tunnel; restoring old packages."
  rollback; exit 0
fi

if systemctl is-active --quiet "awg-quick@${IFACE}" 2>/dev/null || ip link show "$IFACE" >/dev/null 2>&1; then
  log "re-creating the tunnel so the new module is used (users reconnect by themselves in a few seconds) ..."
  # make sure a freshly built module is the one that gets loaded
  ip link show "$IFACE" >/dev/null 2>&1 && { systemctl stop "awg-quick@${IFACE}" 2>/dev/null || awg-quick down "$IFACE" 2>/dev/null || true; }
  rmmod amneziawg 2>/dev/null || true
  modprobe amneziawg 2>/dev/null || true
  systemctl start "awg-quick@${IFACE}" 2>/dev/null
  ok=0
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if ip link show "$IFACE" >/dev/null 2>&1 && awg show "$IFACE" >/dev/null 2>&1; then ok=1; break; fi
    sleep 1
  done
  if [ "$ok" != 1 ]; then rollback; exit 0; fi
  # tc rules live on the interface and were removed with it
  [ -x "$(dirname "$0")/qos.sh" ] && bash "$(dirname "$0")/qos.sh" ensure >/dev/null 2>&1 || true
  log "tunnel is up on the new version: $(awg --version 2>&1 | head -1)"
else
  log "tunnel is not running right now; the new version will be used when it starts"
fi
exit 0
