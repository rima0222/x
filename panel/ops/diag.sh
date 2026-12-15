#!/usr/bin/env bash
# Read-only diagnosis: WHY is the server at 100% CPU / RAM?
# Changes nothing. Run it ON the server while the problem is happening:
#
#   sudo bash /opt/awg-panel/ops/diag.sh            # snapshot
#   sudo bash /opt/awg-panel/ops/diag.sh > diag.txt # save it and send it to me
#
# What it tells you:
#   * is the load from the panel (python) or from the kernel (softirq = tunnel traffic)?
#   * is the conntrack table full (one user opening tens of thousands of connections)?
#   * which tunnel user generates the most flows / the most traffic right now?
#   * did the kernel OOM-kill something recently?
ENV_FILE=/etc/awg-panel/panel.env
IFACE="$(grep -E '^AWG_INTERFACE=' "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2-)"; IFACE="${IFACE:-awg0}"
hr() { printf '\n===== %s =====\n' "$*"; }

hr "machine"
echo "cores: $(nproc)   $(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2)"
free -m
echo "uptime/load: $(uptime)"
echo "kernel: $(uname -r)"
echo "virtualization: $(systemd-detect-virt 2>/dev/null || echo unknown)"

hr "top CPU processes (2 samples, 1s apart)"
top -b -n 2 -d 1 -o %CPU 2>/dev/null | awk '/^top -/{n++} n==2' | head -20

hr "top memory processes"
ps -eo pid,user,rss,%mem,%cpu,comm --sort=-rss | head -12

hr "CPU split (us/sy/si)  -- high 'si' = packet processing in the kernel (tunnel traffic itself)"
top -b -n 2 -d 1 2>/dev/null | grep -E '^%?Cpu' | tail -1
echo "-- softirq per CPU (NET_RX / NET_TX): if one CPU is far ahead of the others the NIC queue is the bottleneck"
grep -E 'CPU|NET_RX|NET_TX' /proc/softirqs

hr "tunnel"
if command -v awg >/dev/null 2>&1; then
  echo "awg: $(awg --version 2>&1 | head -1)"
  echo "peers configured: $(awg show "$IFACE" peers 2>/dev/null | wc -l)"
  NOW=$(date +%s)
  echo "peers with a handshake in the last 3 min: $(awg show "$IFACE" latest-handshakes 2>/dev/null | awk -v n="$NOW" '$2>0 && n-$2<180' | wc -l)"
else
  echo "awg not found"
fi
ip -s link show "$IFACE" 2>/dev/null | sed -n 1,6p
echo "module: $(lsmod 2>/dev/null | grep -E '^amneziawg' | head -1 || echo 'amneziawg kernel module NOT loaded (userspace fallback is much slower)')"
tc qdisc show dev "$IFACE" 2>/dev/null | head -2
echo "tunnel MTU: $(cat /sys/class/net/$IFACE/mtu 2>/dev/null)"

hr "conntrack (full table = random drops + RAM growth)"
if [ -r /proc/sys/net/netfilter/nf_conntrack_count ]; then
  C=$(cat /proc/sys/net/netfilter/nf_conntrack_count); M=$(cat /proc/sys/net/netfilter/nf_conntrack_max)
  echo "entries: $C / $M  ($(( C * 100 / M ))%)"
  if [ -r /proc/net/nf_conntrack ]; then
    echo "-- top tunnel users by number of connections (client tunnel IP, count)"
    grep -oE 'src=10\.[0-9]+\.[0-9]+\.[0-9]+' /proc/net/nf_conntrack | sort | uniq -c | sort -rn | head -8
    echo "-- by protocol"
    awk '{print $3}' /proc/net/nf_conntrack | sort | uniq -c | sort -rn | head -5
  fi
else
  echo "conntrack not available"
fi
echo "-- sockets: $(ss -s 2>/dev/null | head -2 | tr '\n' ' ')"

hr "live per-user speed (3 s sample, Mbit/s)  [peer public key prefix]"
if command -v awg >/dev/null 2>&1; then
  A=$(awg show "$IFACE" transfer 2>/dev/null); sleep 3; B=$(awg show "$IFACE" transfer 2>/dev/null)
  join <(echo "$A" | sort) <(echo "$B" | sort) 2>/dev/null | \
    awk '{ rx=($4-$2)*8/3/1e6; tx=($5-$3)*8/3/1e6; if (rx+tx>0.05) printf "%s  up=%.2f down=%.2f\n", substr($1,1,10), rx, tx }' | sort -t= -k3 -rn | head -10
fi

hr "panel"
systemctl is-active awg-panel 2>/dev/null
systemctl show awg-panel -p MemoryCurrent -p CPUUsageNSec -p TasksCurrent 2>/dev/null
journalctl -u awg-panel -n 15 --no-pager 2>/dev/null | cut -c1-200

hr "kernel messages (OOM / conntrack / throttling) - last 24h"
journalctl -k --since "24 hours ago" --no-pager 2>/dev/null | grep -iE 'out of memory|oom-kill|nf_conntrack: table full|dropping packet|Hardware Error|soft lockup|throttl' | tail -15
echo "(empty = nothing found)"

hr "network egress"
DEF=$(ip route show default 2>/dev/null | awk '/default/ {print $5; exit}')
echo "default NIC: $DEF   link speed: $(cat /sys/class/net/$DEF/speed 2>/dev/null || echo unknown) Mbit/s"
ip -s link show "$DEF" 2>/dev/null | sed -n 3,6p

hr "how to read this"
cat <<'TXT'
 * 'si' (softirq) high, python low      -> it is tunnel traffic. Normal for many heavy users on 1 vCPU:
                                          upgrade to 2+ vCPU, or enable guard.sh (limit per-user connections).
 * python/uvicorn high                   -> the panel. Make sure you run the optimized version (v12) and close extra browser tabs.
 * conntrack > 70%                       -> one user is opening a huge number of connections (torrent / scanner). Run guard.sh.
 * 'module: NOT loaded'                  -> the kernel module is missing, traffic runs in slow userspace. Reinstall headers + amneziawg-dkms.
 * OOM lines in the kernel log           -> RAM really ran out; a swapfile + guard.sh + a 2 GB plan fix it.
TXT
