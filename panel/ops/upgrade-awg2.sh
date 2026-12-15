#!/usr/bin/env bash
# Upgrade the tunnel from the classic AmneziaWG 1.x obfuscation profile to the 2.0 profile
# (S3/S4 prefixes + H1..H4 ranges), which is much harder for DPI to fingerprint.
#
#   upgrade-awg2.sh check            is this server's amneziawg module/tools able to do 2.0? (changes nothing)
#   upgrade-awg2.sh plan             print the new parameters that would be used (changes nothing)
#   upgrade-awg2.sh apply --yes      do it: back up, rewrite server conf + panel.env, restart the TUNNEL
#   upgrade-awg2.sh rollback         restore the newest backup made by `apply` and restart the tunnel
#
# !! `apply` restarts the tunnel: every user is disconnected and their OLD config stops working.
# !! Every user must import a NEW config (panel -> config / QR, or the user portal) and must use
# !! a client that supports AmneziaWG 2.0 (current Amnezia VPN app / AmneziaWG apps).
# Do it at a quiet hour, tell the users first, and keep the old configs until the new ones work.
set -uo pipefail

ETC_DIR=/etc/awg-panel
ENV_FILE="${ETC_DIR}/panel.env"
envget() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2-; }
IFACE="$(envget AWG_INTERFACE)"; IFACE="${IFACE:-awg0}"
CONF="$(envget AWG_CONF_PATH)"; CONF="${CONF:-/etc/amnezia/amneziawg/${IFACE}.conf}"
log()  { echo "[+] $*"; }
warn() { echo "[!] $*"; }
err()  { echo "[x] $*" >&2; }

need_root() { [ "$(id -u)" -eq 0 ] || { err "run as root"; exit 1; }; }

rand() { shuf -i "$1-$2" -n 1; }

gen_params() {
  # Ranges taken from the AmneziaWG 2.0 docs and the community installers (all of them accept these):
  #   Jc 3-6, Jmin 64-89, Jmax = Jmin+50..250, S1/S2 15-64 with S1+56 != S2, S3 15-55, S4 8-24 (S4 is added to EVERY data packet)
  JC="$(rand 3 6)"; JMIN="$(rand 64 89)"; JMAX=$(( JMIN + $(rand 50 250) ))
  S1="$(rand 15 64)"; S2="$(rand 15 64)"
  while [ $(( S1 + 56 )) -eq "$S2" ]; do S2="$(rand 15 64)"; done
  S3="$(rand 15 55)"; S4="$(rand 8 24)"
  # four NON-overlapping ranges, every value inside 5..2147483647: split 100000..~1.9e9 into four
  # 480M-wide buckets and put one range (50k..400k wide) at a random spot inside each bucket
  local i lo start width
  for i in 1 2 3 4; do
    lo=$(( 100000 + (i - 1) * 480000000 ))
    start=$(( lo + $(rand 0 400000000) ))
    width="$(rand 50000 400000)"
    eval "H$i=\"${start}-$(( start + width ))\""
  done
}

capability_check() {
  command -v awg >/dev/null 2>&1 || { err "awg not found"; return 1; }
  local t="awgcap0" tmp priv ok=0
  ip link show "$t" >/dev/null 2>&1 && ip link del "$t" 2>/dev/null
  tmp="$(mktemp)"; priv="$(awg genkey)"
  cat > "$tmp" <<EOF
[Interface]
PrivateKey = ${priv}
Jc = 4
Jmin = 40
Jmax = 300
S1 = 30
S2 = 40
S3 = 50
S4 = 12
H1 = 100000-200000
H2 = 300000-400000
H3 = 500000-600000
H4 = 700000-800000
EOF
  if ip link add "$t" type amneziawg 2>/dev/null; then
    if awg setconf "$t" "$tmp" 2>/dev/null; then
      local back; back="$(awg showconf "$t" 2>/dev/null)"
      if echo "$back" | grep -qiE '^S3[[:space:]]*=' && echo "$back" | grep -qE '^H1[[:space:]]*=[[:space:]]*100000-200000'; then ok=1; fi
    fi
    ip link del "$t" 2>/dev/null
  else
    err "could not create a test interface (is the amneziawg kernel module loaded? try: modprobe amneziawg)"
  fi
  rm -f "$tmp"
  if [ "$ok" = 1 ]; then log "this server accepts AmneziaWG 2.0 parameters (S3/S4 + H ranges): OK"; return 0; fi
  err "this server's amneziawg does NOT accept 2.0 parameters yet."
  err "update it first:  apt-get update && apt-get install --only-upgrade amneziawg amneziawg-tools   (then re-run check)"
  return 1
}

latest_backup() { ls -1t "${CONF}".bak-awg2-* 2>/dev/null | head -1; }

case "${1:-}" in
  check) need_root; capability_check ;;
  plan)
    gen_params
    echo "Jc=$JC Jmin=$JMIN Jmax=$JMAX"; echo "S1=$S1 S2=$S2 S3=$S3 S4=$S4"
    echo "H1=$H1"; echo "H2=$H2"; echo "H3=$H3"; echo "H4=$H4"
    echo "(example only - 'apply' generates a fresh random set)" ;;
  apply)
    need_root
    [ "${2:-}" = "--yes" ] || { err "this disconnects every user and invalidates all old configs. Re-run with:  $0 apply --yes"; exit 1; }
    [ -f "$ENV_FILE" ] && [ -f "$CONF" ] || { err "panel.env or ${CONF} missing"; exit 1; }
    capability_check || exit 1
    STAMP="$(date +%Y%m%d-%H%M%S)"
    cp -a "$CONF" "${CONF}.bak-awg2-${STAMP}"; cp -a "$ENV_FILE" "${ENV_FILE}.bak-awg2-${STAMP}"
    log "backups: ${CONF}.bak-awg2-${STAMP}  ${ENV_FILE}.bak-awg2-${STAMP}"
    gen_params
    TMP_DIR="$(mktemp -d)"; NEW="${TMP_DIR}/${IFACE}.conf"
    CONF="$CONF" NEW="$NEW" JC="$JC" JMIN="$JMIN" JMAX="$JMAX" S1="$S1" S2="$S2" S3="$S3" S4="$S4" \
    H1="$H1" H2="$H2" H3="$H3" H4="$H4" python3 - <<'PYEOF'
import os, re
conf = open(os.environ["CONF"]).read()
head, sep, rest = conf.partition("\n[Peer]\n")
vals = {
    "Jc": os.environ["JC"], "Jmin": os.environ["JMIN"], "Jmax": os.environ["JMAX"],
    "S1": os.environ["S1"], "S2": os.environ["S2"], "S3": os.environ["S3"], "S4": os.environ["S4"],
    "H1": os.environ["H1"], "H2": os.environ["H2"], "H3": os.environ["H3"], "H4": os.environ["H4"],
}
for k, v in vals.items():
    pat = re.compile(rf"^{k}\s*=.*$", re.MULTILINE)
    line = f"{k} = {v}"
    head = pat.sub(lambda m: line, head, count=1) if pat.search(head) else head.replace("[Interface]", f"[Interface]\n{line}", 1)
open(os.environ["NEW"], "w").write(head + (sep + rest if sep else "\n"))
PYEOF
    if ! ERR="$(awg-quick strip "$NEW" 2>&1 >/dev/null)"; then
      err "generated config failed validation, nothing changed: ${ERR}"; rm -rf "$TMP_DIR"; exit 1
    fi
    install -m 600 "$NEW" "$CONF"; rm -rf "$TMP_DIR"
    set_env() { if grep -qE "^$1=" "$ENV_FILE"; then sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"; else echo "$1=$2" >> "$ENV_FILE"; fi; }
    set_env AWG_JC "$JC"; set_env AWG_JMIN "$JMIN"; set_env AWG_JMAX "$JMAX"
    set_env AWG_S1 "$S1"; set_env AWG_S2 "$S2"; set_env AWG_S3 "$S3"; set_env AWG_S4 "$S4"
    set_env AWG_H1 "$H1"; set_env AWG_H2 "$H2"; set_env AWG_H3 "$H3"; set_env AWG_H4 "$H4"
    chmod 600 "$ENV_FILE"
    log "restarting the tunnel (users are disconnected now)..."
    if ! systemctl restart "awg-quick@${IFACE}"; then
      err "tunnel failed to start with the new parameters - rolling back automatically"
      cp -a "${CONF}.bak-awg2-${STAMP}" "$CONF"; cp -a "${ENV_FILE}.bak-awg2-${STAMP}" "$ENV_FILE"
      systemctl restart "awg-quick@${IFACE}"; systemctl restart awg-panel; exit 1
    fi
    systemctl restart awg-panel
    bash "$(dirname "$0")/qos.sh" ensure >/dev/null 2>&1 || true
    log "done. AmneziaWG 2.0 profile is live: $(awg show "$IFACE" peers | wc -l) user(s) configured."
    log "NOW: every user needs a NEW config (panel -> config/QR, or the user portal)."
    log "If anything is wrong:  $0 rollback" ;;
  rollback)
    need_root
    B="$(latest_backup)"; [ -n "$B" ] || { err "no backup found next to ${CONF}"; exit 1; }
    STAMP="${B##*.bak-awg2-}"
    cp -a "$B" "$CONF"; [ -f "${ENV_FILE}.bak-awg2-${STAMP}" ] && cp -a "${ENV_FILE}.bak-awg2-${STAMP}" "$ENV_FILE"
    systemctl restart "awg-quick@${IFACE}"; systemctl restart awg-panel
    log "rolled back to the profile from ${STAMP} (old configs work again)" ;;
  *) echo "usage: $0 check | plan | apply --yes | rollback" >&2; exit 2 ;;
esac
