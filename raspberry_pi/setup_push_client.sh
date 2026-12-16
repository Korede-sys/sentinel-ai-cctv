#!/bin/bash
# Run this ON the Raspberry Pi to install the Sentinel AI push client as a
# permanent, auto-restarting service. Run setup_pi_camera.sh instead if you
# want the older local-network RTSP approach — this script is for the
# cloud-backend push model (works from anywhere with internet, no port
# forwarding or local-network requirement).
set -e

echo "== Sentinel AI: Raspberry Pi push-client setup =="

if [ -z "$1" ] || [ -z "$2" ]; then
  echo "Usage: ./setup_push_client.sh <backend-url> <owner-password>"
  echo "Example: ./setup_push_client.sh https://your-droplet-ip:8000 MySecurePassword123"
  exit 1
fi

BACKEND_URL="$1"
OWNER_PASSWORD="$2"

sudo apt-get update
sudo apt-get install -y python3-pip python3-opencv python3-picamera2

pip3 install --break-system-packages requests opencv-python-headless

INSTALL_DIR="$HOME/sentinel-ai-cctv"
mkdir -p "$INSTALL_DIR"
cp "$(dirname "$0")/pi_push_client.py" "$INSTALL_DIR/"

sudo tee /etc/sentinel-pi.env > /dev/null << EOF
SENTINEL_BACKEND_URL=${BACKEND_URL}
SENTINEL_OWNER_PASSWORD=${OWNER_PASSWORD}
SENTINEL_CAMERA_SOURCE=picamera2
EOF
sudo chmod 600 /etc/sentinel-pi.env

sudo tee /etc/systemd/system/sentinel-pi.service > /dev/null << EOF
[Unit]
Description=Sentinel AI - Raspberry Pi camera push client
After=network-online.target
Wants=network-online.target

[Service]
EnvironmentFile=/etc/sentinel-pi.env
ExecStart=/usr/bin/python3 ${INSTALL_DIR}/pi_push_client.py
WorkingDirectory=${INSTALL_DIR}
Restart=always
RestartSec=5
User=${USER}

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable sentinel-pi
sudo systemctl restart sentinel-pi

echo ""
echo "Done. The Pi is now pushing its camera feed to:"
echo "  ${BACKEND_URL}"
echo ""
echo "Check it's working with: sudo systemctl status sentinel-pi"
echo "Watch its logs with:     sudo journalctl -u sentinel-pi -f"
