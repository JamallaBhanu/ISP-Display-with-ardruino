#!/usr/bin/env bash
# Removes pi-adproxy from the Pi.  Usage:  sudo bash uninstall.sh
set -euo pipefail

APP_DIR=/opt/pi-adproxy
SERVICE_USER=adproxy

[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo:  sudo bash uninstall.sh"; exit 1; }

read -r -p "This deletes $APP_DIR, including the CA certificate and its private key. Continue? [y/N] " answer
[ "${answer,,}" = "y" ] || { echo "Cancelled."; exit 0; }

systemctl disable --now adproxy.service adproxy-pac.service adproxy-refresh.timer 2>/dev/null || true
rm -f /etc/systemd/system/adproxy.service \
      /etc/systemd/system/adproxy-pac.service \
      /etc/systemd/system/adproxy-refresh.service \
      /etc/systemd/system/adproxy-refresh.timer
systemctl daemon-reload

rm -rf "$APP_DIR"
userdel "$SERVICE_USER" 2>/dev/null || true

echo "pi-adproxy removed."
echo "On your phone: remove the proxy setting and delete the mitmproxy certificate/profile."
