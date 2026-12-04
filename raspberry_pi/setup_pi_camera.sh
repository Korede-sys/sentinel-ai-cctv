#!/bin/bash
# Run this ON the Raspberry Pi itself (fresh Raspberry Pi OS Lite, 64-bit recommended).
# It installs an RTSP streaming server so the Pi's camera becomes a normal RTSP
# source your Sentinel AI backend can point at — no code changes needed there,
# just set the camera source in the app to: rtsp://<pi-ip>:8554/cam
set -e

echo "== Sentinel AI: Raspberry Pi camera setup =="

sudo apt-get update
sudo apt-get install -y git ffmpeg

# Enable the camera interface (legacy camera stack off, libcamera on by default on Bookworm)
sudo raspi-config nonint do_camera 0 || true

# MediaMTX (formerly rtsp-simple-server) turns a camera feed into an RTSP stream
ARCH=$(uname -m)
MTX_VERSION="v1.9.3"
if [ "$ARCH" = "aarch64" ]; then
  MTX_URL="https://github.com/bluenviron/mediamtx/releases/download/${MTX_VERSION}/mediamtx_${MTX_VERSION}_linux_arm64v8.tar.gz"
else
  MTX_URL="https://github.com/bluenviron/mediamtx/releases/download/${MTX_VERSION}/mediamtx_${MTX_VERSION}_linux_armv7.tar.gz"
fi

mkdir -p ~/mediamtx && cd ~/mediamtx
curl -L "$MTX_URL" -o mediamtx.tar.gz
tar -xzf mediamtx.tar.gz

cat > mediamtx.yml << 'EOF'
paths:
  cam:
    runOnInit: >
      rpicam-vid -t 0 --width 1280 --height 720 --framerate 20
      --codec yuv420 --inline --listen -o - |
      ffmpeg -f rawvideo -pix_fmt yuv420p -s 1280x720 -r 20 -i -
      -c:v libx264 -preset ultrafast -tune zerolatency
      -f rtsp rtsp://localhost:$RTSP_PORT/cam
    runOnInitRestart: yes
EOF

echo "== Setting up as a systemd service so it survives reboots =="
sudo tee /etc/systemd/system/mediamtx.service > /dev/null << EOF
[Unit]
Description=MediaMTX RTSP camera server
After=network.target

[Service]
ExecStart=$HOME/mediamtx/mediamtx $HOME/mediamtx/mediamtx.yml
Restart=always
User=$USER

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable mediamtx
sudo systemctl start mediamtx

PI_IP=$(hostname -I | awk '{print $1}')
echo ""
echo "Done. Your camera is now streaming at:"
echo "  rtsp://${PI_IP}:8554/cam"
echo ""
echo "In the Sentinel AI web app, start the camera with that URL as the source."
echo "Keep this on your local/home network only — do not port-forward 8554 to the internet."
