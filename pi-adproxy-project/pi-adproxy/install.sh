#!/usr/bin/env bash
# pi-adproxy installer for Raspberry Pi OS Lite (64-bit).
# Usage (from the cloned repo):  sudo bash install.sh
# Safe to re-run for updates: your edited config files are kept.
set -euo pipefail

APP_DIR=/opt/pi-adproxy
SERVICE_USER=adproxy
PROXY_PORT=8080
PAC_PORT=8081
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

say()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mWARNING: %s\033[0m\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo:  sudo bash install.sh"; exit 1; }

case "$(uname -m)" in
  aarch64|x86_64) ;;
  *) echo "This needs a 64-bit OS (found $(uname -m)). Flash Raspberry Pi OS Lite (64-bit)."; exit 1 ;;
esac

# --- Memory: mitmproxy needs about 1 GB of RAM + swap on a Pi Zero 2 W -------
say "Checking memory"
if [ -f /etc/dphys-swapfile ]; then
  current=$(awk -F= '/^CONF_SWAPSIZE=/{print $2}' /etc/dphys-swapfile)
  if [ -z "$current" ] || [ "$current" -lt 1024 ]; then
    echo "Setting swap to 1024 MB"
    if grep -q '^CONF_SWAPSIZE=' /etc/dphys-swapfile; then
      sed -i 's/^CONF_SWAPSIZE=.*/CONF_SWAPSIZE=1024/' /etc/dphys-swapfile
    else
      echo 'CONF_SWAPSIZE=1024' >> /etc/dphys-swapfile
    fi
    if grep -q '^CONF_MAXSWAP=' /etc/dphys-swapfile; then
      sed -i 's/^CONF_MAXSWAP=.*/CONF_MAXSWAP=2048/' /etc/dphys-swapfile
    fi
    systemctl restart dphys-swapfile || warn "could not restart dphys-swapfile; reboot later"
  fi
fi
total_kb=$(awk '/^MemTotal:/{m=$2} /^SwapTotal:/{s=$2} END{print m+s}' /proc/meminfo)
if [ "$total_kb" -lt 900000 ]; then
  warn "RAM + swap is under ~1 GB. mitmproxy may run out of memory. See README > Swap."
fi

# --- Packages ---------------------------------------------------------------
say "Installing system packages"
apt-get update
apt-get install -y python3 python3-venv python3-pip python3-dev libffi-dev

# --- Files ------------------------------------------------------------------
say "Copying files to $APP_DIR"
mkdir -p "$APP_DIR/config" "$APP_DIR/data/mitmproxy"
if [ "$SRC_DIR" != "$APP_DIR" ]; then
  rm -rf "$APP_DIR/adproxy"
  cp -r "$SRC_DIR/adproxy" "$APP_DIR/"
  for f in "$SRC_DIR"/config/*; do
    target="$APP_DIR/config/$(basename "$f")"
    if [ -e "$target" ]; then
      echo "  keeping your existing $(basename "$f")"
    else
      cp "$f" "$target"
    fi
  done
fi

if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$APP_DIR/data" --shell /usr/sbin/nologin "$SERVICE_USER"
fi

# --- Python environment -----------------------------------------------------
say "Installing mitmproxy (takes several minutes on a Pi Zero 2 W)"
python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip
"$APP_DIR/venv/bin/pip" install --prefer-binary mitmproxy

say "Installing the adblock-rust engine (optional)"
if "$APP_DIR/venv/bin/pip" install --only-binary=:all: adblock; then
  echo "adblock-rust installed: full uBlock-style filtering enabled."
else
  warn "No prebuilt adblock-rust for this system; using the built-in engine (host blocking + element hiding)."
fi

chown -R "$SERVICE_USER:$SERVICE_USER" "$APP_DIR/data"

# --- systemd services -------------------------------------------------------
say "Creating services"
cat > /etc/systemd/system/adproxy.service <<EOF
[Unit]
Description=pi-adproxy ad-removing proxy (mitmproxy)
After=network-online.target
Wants=network-online.target

[Service]
User=$SERVICE_USER
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/venv/bin/mitmdump --mode regular --listen-host 0.0.0.0 --listen-port $PROXY_PORT --set confdir=$APP_DIR/data/mitmproxy --set stream_large_bodies=1m --set connection_strategy=lazy --set flow_detail=0 -s $APP_DIR/adproxy/addon.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/adproxy-pac.service <<EOF
[Unit]
Description=pi-adproxy PAC file and certificate server
After=network-online.target
Wants=network-online.target

[Service]
User=$SERVICE_USER
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/venv/bin/python $APP_DIR/adproxy/pac_server.py --port $PAC_PORT --proxy-port $PROXY_PORT
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# Daily restart = fresh filter lists.
cat > /etc/systemd/system/adproxy-refresh.service <<EOF
[Unit]
Description=Restart pi-adproxy to refresh filter lists

[Service]
Type=oneshot
ExecStart=/bin/systemctl restart adproxy.service
EOF

cat > /etc/systemd/system/adproxy-refresh.timer <<EOF
[Unit]
Description=Daily pi-adproxy filter refresh

[Timer]
OnCalendar=*-*-* 04:30:00
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable adproxy.service adproxy-pac.service adproxy-refresh.timer
systemctl restart adproxy.service adproxy-pac.service
systemctl start adproxy-refresh.timer

# --- Wait for first start ---------------------------------------------------
say "Starting (the first start downloads filter lists; this can take a minute or two)"
for _ in $(seq 1 90); do
  [ -f "$APP_DIR/data/mitmproxy/mitmproxy-ca-cert.pem" ] && break
  sleep 2
done

IP=$(hostname -I | awk '{print $1}')
if [ -f "$APP_DIR/data/mitmproxy/mitmproxy-ca-cert.pem" ]; then
  say "Done! pi-adproxy is running."
else
  warn "The proxy hasn't finished starting yet. Check:  journalctl -u adproxy -f"
fi

cat <<EOF

  Proxy:       $IP:$PROXY_PORT
  PAC URL:     http://$IP:$PAC_PORT/proxy.pac
  Certificate: http://$IP:$PAC_PORT/cert
  Setup page:  http://$IP:$PAC_PORT/

  Next: set up your phone (README > Phone setup).
  Logs: journalctl -u adproxy -f

  Make sure your router always gives the Pi the address $IP (DHCP reservation).
EOF
