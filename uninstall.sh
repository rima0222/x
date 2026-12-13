#!/usr/bin/env bash
# Removes the panel and everything it installed.
#
#   sudo awg-panel uninstall [--yes] [--purge] [--no-backup]
#   curl -fsSL https://raw.githubusercontent.com/rima0222/x/main/install.sh | sudo bash -s -- uninstall --yes
#
#   --yes         do not ask
#   --purge       also remove the amneziawg packages (kernel module + tools)
#   --no-backup   do not save the user database first
set -uo pipefail

ETC_DIR="${AWG_ETC_DIR:-/etc/awg-panel}"
INSTALL_DIR="${AWG_INSTALL_DIR:-/opt/awg-panel}"
IFACE="$(grep -E '^AWG_INTERFACE=' "${ETC_DIR}/panel.env" 2>/dev/null | head -1 | cut -d= -f2-)"; IFACE="${IFACE:-awg0}"

YES=0; PURGE=0; BACKUP=1
for a in "$@"; do case "$a" in --yes|-y) YES=1 ;; --purge) PURGE=1 ;; --no-backup) BACKUP=0 ;; esac; done

if [ "$(id -u)" -ne 0 ]; then echo "Run this with sudo." >&2; exit 1; fi

if [ "$YES" != 1 ]; then
  [ -r /dev/tty ] || { echo "No terminal to confirm on - add --yes" >&2; exit 1; }
  echo "This will REMOVE the panel, the Xray service, the tunnel ${IFACE} and all users' access."
  printf 'Type YES to continue: '; read -r ans < /dev/tty
  [ "$ans" = "YES" ] || { echo "cancelled."; exit 0; }
fi

# 1) keep a copy of the user database (users, quotas, keys) - restoring is just copying it back
B=""
if [ "$BACKUP" = 1 ] && [ -d "$ETC_DIR" ]; then
  B="/root/awg-panel-backup-$(date +%Y%m%d-%H%M%S).tar.gz"
  DB="$(grep -E '^PANEL_DB_PATH=' "${ETC_DIR}/panel.env" 2>/dev/null | head -1 | cut -d= -f2-)"
  files=()
  for f in "$ETC_DIR" "/etc/amnezia/amneziawg/${IFACE}.conf" "$DB" "${INSTALL_DIR}/panel.db"; do
    [ -n "$f" ] && [ -e "$f" ] && files+=("${f#/}")
  done
  if [ "${#files[@]}" -gt 0 ] && tar czf "$B" -C / "${files[@]}" 2>/dev/null; then
    chmod 600 "$B"; echo "[+] backup saved: $B"
  else
    echo "[!] backup could not be created (continuing)"; B=""
  fi
fi

echo "[+] Removing optional add-ons ..."
[ -x "${INSTALL_DIR}/ops/guard.sh" ] && bash "${INSTALL_DIR}/ops/guard.sh" remove >/dev/null 2>&1
[ -x "${INSTALL_DIR}/ops/dns.sh" ] && bash "${INSTALL_DIR}/ops/dns.sh" remove >/dev/null 2>&1

echo "[+] Stopping services ..."
systemctl disable --now awg-panel-health.timer 2>/dev/null
systemctl disable --now awg-panel 2>/dev/null
systemctl disable --now awg-xray 2>/dev/null
systemctl disable --now "awg-quick@${IFACE}" 2>/dev/null

echo "[+] Removing files ..."
rm -f /etc/systemd/system/awg-panel.service /etc/systemd/system/awg-xray.service \
      /etc/systemd/system/awg-panel-health.service /etc/systemd/system/awg-panel-health.timer
rm -f /etc/systemd/system/unbound.service.d/awg.conf
rm -f /usr/local/bin/awg-xray /usr/local/bin/awg-panel
rm -rf "$INSTALL_DIR" "$ETC_DIR"
rm -f "/etc/amnezia/amneziawg/${IFACE}.conf" "/etc/amnezia/amneziawg/${IFACE}.conf".bak* \
      /etc/sysctl.d/99-awg-panel.conf /etc/sysctl.d/98-awg-swap.conf /var/log/awg-panel-update.log*
systemctl daemon-reload 2>/dev/null

if [ "$PURGE" = 1 ]; then
  echo "[+] Removing the amneziawg packages ..."
  apt-get remove -y amneziawg amneziawg-tools >/dev/null 2>&1 || true
elif [ "$YES" != 1 ] && [ -r /dev/tty ]; then
  read -rp "Also remove the amneziawg packages (kernel module + tools)? (y/N): " ans < /dev/tty || ans=""
  if [[ "${ans:-}" =~ ^[Yy]$ ]]; then apt-get remove -y amneziawg amneziawg-tools || true; fi
fi

echo ""
echo "Done. Removed: panel, Xray, tunnel ${IFACE}, watchdog, management tool."
echo "Left in place on purpose: a /swapfile (if one was created) and firewall (ufw) rules for the old ports."
[ -n "$B" ] && echo "Your user database backup: ${B}"
exit 0
