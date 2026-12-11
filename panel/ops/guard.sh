#!/usr/bin/env bash
# Per-user connection guard: one heavy/abusive user (torrent, port scanner, broken app that opens
# thousands of connections) must not be able to fill the conntrack table and take the whole
# server's CPU/RAM down for the other 49 users.
#
#   guard.sh status            show whether the guard is active + counters
#   guard.sh apply             install the rules (live, nobody is disconnected)
#   guard.sh remove            remove the rules completely
#   guard.sh ensure            apply only when enabled in panel.env (AWG_GUARD_ENABLED=1); used by the watchdog
#   guard.sh dry-run           print what `apply` would run, change nothing
#
# Limits are PER USER (per tunnel IP). Defaults are generous for normal use
# (browsing, Instagram, YouTube, Telegram, WhatsApp calls) and only trip on abuse.
# Override in /etc/awg-panel/panel.env:
#   AWG_GUARD_TCP_MAX=1500        max simultaneous TCP connections per user
#   AWG_GUARD_NEW_RATE=300        new TCP/UDP flows per second per user (sustained)
#   AWG_GUARD_NEW_BURST=800       short burst allowed above that
ENV_FILE="${AWG_ENV_FILE:-/etc/awg-panel/panel.env}"
envget() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2-; }

IFACE="$(envget AWG_INTERFACE)"; IFACE="${IFACE:-awg0}"
TCP_MAX="$(envget AWG_GUARD_TCP_MAX)";   TCP_MAX="${TCP_MAX:-1500}"
RATE="$(envget AWG_GUARD_NEW_RATE)";     RATE="${RATE:-300}"
BURST="$(envget AWG_GUARD_NEW_BURST)";   BURST="${BURST:-800}"
ENABLED="$(envget AWG_GUARD_ENABLED)"
CHAIN=AWG_GUARD

DRY=0
ipt() { if [ "$DRY" = 1 ]; then echo "iptables $*"; else iptables "$@"; fi; }

active() { iptables -C FORWARD -i "$IFACE" -j "$CHAIN" 2>/dev/null; }

do_remove() {
  while iptables -D FORWARD -i "$IFACE" -j "$CHAIN" 2>/dev/null; do :; done
  iptables -F "$CHAIN" 2>/dev/null
  iptables -X "$CHAIN" 2>/dev/null
  return 0
}

do_apply() {
  command -v iptables >/dev/null 2>&1 || { echo "iptables not found" >&2; return 1; }
  if [ "$DRY" != 1 ]; then
    # probe the modules first: if this kernel lacks them we must not leave a half-built chain behind
    iptables -N AWG_GUARD_PROBE 2>/dev/null || true
    if ! iptables -A AWG_GUARD_PROBE -p tcp --syn -m connlimit --connlimit-above 100000 --connlimit-mask 32 -j RETURN 2>/dev/null \
       || ! iptables -A AWG_GUARD_PROBE -m hashlimit --hashlimit-name awg_probe --hashlimit-mode srcip \
              --hashlimit-above 100000/sec --hashlimit-burst 10 -j RETURN 2>/dev/null; then
      iptables -F AWG_GUARD_PROBE 2>/dev/null; iptables -X AWG_GUARD_PROBE 2>/dev/null
      echo "this kernel/iptables has no connlimit/hashlimit support - guard NOT installed" >&2
      return 1
    fi
    iptables -F AWG_GUARD_PROBE 2>/dev/null; iptables -X AWG_GUARD_PROBE 2>/dev/null
    do_remove
  fi
  ipt -N "$CHAIN"
  # 1) too many simultaneous TCP connections from one user -> reset the new ones only
  ipt -A "$CHAIN" -p tcp --syn -m connlimit --connlimit-above "$TCP_MAX" --connlimit-mask 32 \
      -j REJECT --reject-with tcp-reset
  # 2) too many NEW flows per second from one user (scanner / flood) -> drop the excess
  ipt -A "$CHAIN" -m conntrack --ctstate NEW -m hashlimit --hashlimit-name awg_new \
      --hashlimit-mode srcip --hashlimit-above "${RATE}/sec" --hashlimit-burst "$BURST" -j DROP
  ipt -A "$CHAIN" -j RETURN
  # jump from the very top of FORWARD, only for traffic coming from the tunnel
  ipt -I FORWARD 1 -i "$IFACE" -j "$CHAIN"
  echo "guard: ON  (tcp<=${TCP_MAX}/user, new flows<=${RATE}/s burst ${BURST}/user)"
}

case "${1:-status}" in
  apply)   do_apply ;;
  dry-run) DRY=1; do_apply ;;
  remove)  do_remove; echo "guard: OFF" ;;
  ensure)  [ "$ENABLED" = "1" ] && { active || do_apply >/dev/null 2>&1; }; exit 0 ;;
  status)
    if active; then
      echo "guard: ON  (tcp<=${TCP_MAX}/user, new flows<=${RATE}/s burst ${BURST}/user)"
      iptables -nvL "$CHAIN" 2>/dev/null | sed -n 3,6p
    else
      echo "guard: OFF"
    fi ;;
  *) echo "usage: $0 status|apply|dry-run|remove|ensure" >&2; exit 2 ;;
esac
