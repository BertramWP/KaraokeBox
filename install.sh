#!/usr/bin/env bash
# Run on the Arduino UNO Q (Debian) as root:  sudo ./install.sh
set -e
[ -f config.json ] || { echo "Copy config.example.json to config.json and fill it in first."; exit 1; }
apt-get update
apt-get install -y network-manager python3-flask python3-requests python3-pip cage chromium
pip3 install --break-system-packages segno
id karaoke >/dev/null 2>&1 || useradd -m -G video,render,input,tty karaoke
install -d /opt/karaoke-box /var/lib/karaoke-box
cp -r server.py config.json display /opt/karaoke-box/
# captive portal: while the box is a hotspot, every domain resolves to the box
install -d /etc/NetworkManager/dnsmasq-shared.d
echo "address=/#/10.42.0.1" > /etc/NetworkManager/dnsmasq-shared.d/karaoke-captive.conf
cp systemd/*.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable karaoke-server karaoke-display
systemctl set-default graphical.target
echo "Done. Reboot to start the Karaoke Box."
