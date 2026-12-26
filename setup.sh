#!/usr/bin/env bash
set -e

echo "=========================================================="
echo "  Apple TV Smart VPN Gateway - Automatisk Installationsscript"
echo "=========================================================="
echo ""

# 1. Tjek og installer Docker hvis det mangler
if ! command -v docker &> /dev/null; then
    echo "[1/5] Docker er ikke installeret. Installerer Docker nu..."
    curl -fsSL https://get.docker.com -o /tmp/get-docker.sh
    sudo sh /tmp/get-docker.sh
    sudo usermod -aG docker "$USER"
    rm -f /tmp/get-docker.sh
    echo "[OK] Docker installeret."
else
    echo "[1/5] Docker er allerede installeret."
fi

# 2. Aktiver IP Forwarding på systemet
echo "[2/5] Sikrer at IP-forwarding er aktiveret..."
sudo sysctl -w net.ipv4.ip_forward=1 > /dev/null
echo "net.ipv4.ip_forward = 1" | sudo tee /etc/sysctl.d/99-ip-forward.conf > /dev/null
echo "[OK] IP-forwarding aktiveret og gjort permanent."

# 3. Kør script til at hente NordVPN nøgler og oprette konfiguration
echo "[3/5] Genererer Smart Gateway konfiguration (config.json)..."
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ -n "$1" ]; then
    python3 "$SCRIPT_DIR/generate-nordvpn-configs.py" "$1"
else
    python3 "$SCRIPT_DIR/generate-nordvpn-configs.py"
fi

# 4. Start Smart Gateway
echo "[4/5] Starter Smart Gateway containeren..."
cd "$SCRIPT_DIR"
docker compose up -d

# 5. Opsæt daglig systemd user-timer til automatisk opdatering af døde VPN-servere
echo "[5/5] Opsætter daglig systemd-timer (smart-vpn-refresh.timer)..."
if command -v systemctl &> /dev/null && systemctl --user status &> /dev/null; then
    UNIT_DIR="$HOME/.config/systemd/user"
    mkdir -p "$UNIT_DIR"
    cat > "$UNIT_DIR/smart-vpn-refresh.service" <<EOF
[Unit]
Description=Opdater døde NordVPN-servere i Smart VPN Gateway
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=$SCRIPT_DIR
Environment="PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin"
ExecStart=/usr/bin/python3 $SCRIPT_DIR/generate-nordvpn-configs.py --refresh --restart
EOF

    cat > "$UNIT_DIR/smart-vpn-refresh.timer" <<EOF
[Unit]
Description=Dagligt tjek af NordVPN-servere for Smart VPN Gateway

[Timer]
OnCalendar=*-*-* 04:00:00
RandomizedDelaySec=15m
Persistent=true

[Install]
WantedBy=timers.target
EOF

    systemctl --user daemon-reload
    systemctl --user enable --now smart-vpn-refresh.timer
    sudo loginctl enable-linger "$USER" || true
    echo "[OK] Daglig systemd-timer aktiveret."
else
    echo "[SKIP] systemctl --user er ikke tilgængelig — timer blev ikke oprettet."
fi

echo ""
echo "=========================================================="
echo "  Installation fuldført!"
echo "=========================================================="
LOCAL_IP=$(hostname -I | awk '{print $1}')
echo "Din Raspberry Pi's IP-adresse er: $LOCAL_IP"
echo ""
echo "Indstil nu dit Apple TV:"
echo "  1. Gå til Indstillinger -> Netværk -> Konfigurer IP -> Manuelt"
echo "     - Router (Gateway): $LOCAL_IP"
echo "  2. Konfigurer DNS -> Manuelt"
echo "     - DNS-server: $LOCAL_IP"
echo ""
echo "Se live logs med:"
echo "  cd $SCRIPT_DIR && docker compose logs -f"
echo "=========================================================="
