#!/usr/bin/env bash
# Optional local DNS resolver (unbound) on the tunnel address, for ALL users at once.
#
#   dns.sh bench      measure which public resolver answers fastest FROM THIS SERVER (changes nothing)
#   dns.sh apply      install unbound on the tunnel IP (DNS-over-TLS upstream + cache) and
#                     redirect users' port-53 queries to it, so EXISTING configs benefit too
#                     (no new config files needed)
#   dns.sh remove     undo everything (back to the users' own 1.1.1.1 / 8.8.8.8)
#   dns.sh ensure     watchdog: if the local resolver ever fails, the redirect is removed
#                     automatically (fail-open) so users never lose DNS
#   dns.sh status
#
# Honest expectation: the user<->server round trip dominates DNS time, so the gain is a few ms per
# uncached name plus no dependence on one public resolver. It is a reliability/cleanliness
# improvement, not a "speed unlock". Measure with `bench` first.
ENV_FILE="${AWG_ENV_FILE:-/etc/awg-panel/panel.env}"
envget() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2-; }
IFACE="$(envget AWG_INTERFACE)"; IFACE="${IFACE:-awg0}"
ADDR="$(envget AWG_ADDRESS)"; ADDR="${ADDR:-10.29.29.1/24}"; SRV_IP="${ADDR%%/*}"
SUBNET="$(envget AWG_SUBNET)"; SUBNET="${SUBNET:-10.29.29.0/24}"
UNBOUND_CONF=/etc/unbound/unbound.conf.d/awg-panel.conf
RESOLVERS="1.1.1.1 1.0.0.1 8.8.8.8 8.8.4.4 9.9.9.9 149.112.112.112 208.67.222.222"

redirect_rules() { # $1 = -A | -D | -C
  local op="$1" p rc=0
  for p in udp tcp; do
    iptables -t nat "$op" PREROUTING -i "$IFACE" -p "$p" --dport 53 ! -d "$SRV_IP" -j REDIRECT --to-ports 53 2>/dev/null || rc=1
  done
  return $rc
}
redirect_on() { iptables -t nat -C PREROUTING -i "$IFACE" -p udp --dport 53 ! -d "$SRV_IP" -j REDIRECT --to-ports 53 2>/dev/null; }
redirect_off() { while redirect_rules -D; do :; done; return 0; }

resolver_ok() { # real lookup through the local resolver
  if command -v dig >/dev/null 2>&1; then
    dig +time=2 +tries=1 +short @"$SRV_IP" cloudflare.com A 2>/dev/null | grep -qE '^[0-9]+\.'
  else
    getent hosts cloudflare.com >/dev/null 2>&1 && timeout 3 bash -c "exec 3<>/dev/udp/$SRV_IP/53" 2>/dev/null
  fi
}

bench() {
  command -v dig >/dev/null 2>&1 || { apt-get install -y dnsutils >/dev/null 2>&1 || { echo "install 'dnsutils' for dig"; exit 1; }; }
  echo "Resolver latency from this server (median of 7 uncached-style lookups, ms):"
  local names=(wikipedia.org instagram.com web.whatsapp.com telegram.org youtube.com) r n t
  for r in $RESOLVERS; do
    local times=()
    for i in 1 2 3 4 5 6 7; do
      n="${names[$((i % ${#names[@]}))]}"
      t="$(dig +tries=1 +time=2 @"$r" "$n" A 2>/dev/null | awk '/Query time/ {print $4}')"
      [ -n "$t" ] && times+=("$t")
    done
    if [ "${#times[@]}" -gt 0 ]; then
      med="$(printf '%s\n' "${times[@]}" | sort -n | awk '{a[NR]=$1} END {print a[int((NR+1)/2)]}')"
      printf '  %-16s %4s ms  (%d/7 answered)\n' "$r" "$med" "${#times[@]}"
    else
      printf '  %-16s  no answer\n' "$r"
    fi
  done
  echo "Pick the fastest 2-3 as upstream; apply uses Cloudflare + Quad9 + Google over TLS by default."
}

apply() {
  [ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
  ip link show "$IFACE" >/dev/null 2>&1 || { echo "tunnel $IFACE is not up" >&2; exit 1; }
  export DEBIAN_FRONTEND=noninteractive
  command -v unbound >/dev/null 2>&1 || { apt-get update -y >/dev/null && apt-get install -y unbound dnsutils >/dev/null; } \
    || { echo "could not install unbound" >&2; exit 1; }
  mkdir -p /etc/unbound/unbound.conf.d
  cat > "$UNBOUND_CONF" <<EOF
# managed by awg-panel ops/dns.sh
server:
    interface: ${SRV_IP}
    ip-freebind: yes                 # may start before the tunnel interface exists
    port: 53
    access-control: 127.0.0.0/8 allow
    access-control: ${SUBNET} allow
    do-ip6: no
    do-udp: yes
    do-tcp: yes
    num-threads: 1
    msg-cache-size: 16m
    rrset-cache-size: 32m
    cache-min-ttl: 300
    cache-max-ttl: 86400
    prefetch: yes
    serve-expired: yes
    serve-expired-ttl: 86400
    edns-buffer-size: 1232           # no fragmentation through the 1280-MTU tunnel
    hide-identity: yes
    hide-version: yes
    qname-minimisation: yes
    tls-cert-bundle: /etc/ssl/certs/ca-certificates.crt
forward-zone:
    name: "."
    forward-tls-upstream: yes
    forward-addr: 1.1.1.1@853#cloudflare-dns.com
    forward-addr: 1.0.0.1@853#cloudflare-dns.com
    forward-addr: 9.9.9.9@853#dns.quad9.net
    forward-addr: 8.8.8.8@853#dns.google
EOF
  unbound-checkconf >/dev/null || { echo "unbound config invalid - nothing changed" >&2; rm -f "$UNBOUND_CONF"; exit 1; }
  mkdir -p /etc/systemd/system/unbound.service.d
  printf '[Unit]\nAfter=awg-quick@%s.service\nWants=awg-quick@%s.service\n' "$IFACE" "$IFACE" \
    > /etc/systemd/system/unbound.service.d/awg.conf
  systemctl daemon-reload
  systemctl enable unbound >/dev/null 2>&1
  systemctl restart unbound
  sleep 1
  if resolver_ok; then
    redirect_off; redirect_rules -A
    sed -i '/^AWG_LOCAL_DNS=/d' "$ENV_FILE"; echo "AWG_LOCAL_DNS=1" >> "$ENV_FILE"
    echo "local DNS: ON  (resolver ${SRV_IP}, users' port-53 queries are redirected; no config change needed)"
  else
    echo "unbound did not answer on ${SRV_IP} - redirect NOT enabled, users keep their own DNS" >&2
    journalctl -u unbound -n 10 --no-pager >&2
    exit 1
  fi
}

remove() {
  redirect_off
  sed -i '/^AWG_LOCAL_DNS=/d' "$ENV_FILE" 2>/dev/null
  systemctl disable --now unbound >/dev/null 2>&1
  rm -f "$UNBOUND_CONF" /etc/systemd/system/unbound.service.d/awg.conf
  systemctl daemon-reload
  echo "local DNS: OFF (users use their own resolvers again)"
}

case "${1:-status}" in
  bench)  bench ;;
  apply)  apply ;;
  remove) remove ;;
  ensure)
    [ "$(envget AWG_LOCAL_DNS)" = "1" ] || exit 0
    if resolver_ok; then redirect_on || redirect_rules -A
    else
      systemctl restart unbound; sleep 2
      if resolver_ok; then redirect_on || redirect_rules -A
      else redirect_off; logger -t awg-panel-dns "local resolver down - redirect removed (fail-open)"; fi
    fi
    exit 0 ;;
  status)
    if redirect_on; then echo "local DNS: ON redirect=yes resolver=$(resolver_ok && echo ok || echo DOWN)"; else echo "local DNS: OFF"; fi ;;
  *) echo "usage: $0 bench|apply|remove|ensure|status" >&2; exit 2 ;;
esac
