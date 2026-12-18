#!/bin/sh
# Lend this Linux laptop's model to Otto, with an on/off switch in the app menu.
#
#   sh deploy/linux/install-lend.sh                  lend whenever the laptop is on
#   sh deploy/linux/install-lend.sh --only-on-power  ...but not while on battery
#   sh deploy/linux/install-lend.sh --remove         undo
#
# Adds a user service (no sudo) that starts with your login, and two menu entries:
# "Otto: use my laptop" and "Otto: leave my laptop alone".
# Ollama itself stays private on 127.0.0.1; only the gate (port 11435) is reachable.
set -eu
REPO=$(cd "$(dirname "$0")/../.." && pwd)
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
PY=$(command -v python3)

if [ "${1:-}" = "--remove" ]; then
    systemctl --user disable --now otto-lend.service 2>/dev/null || true
    rm -f "$UNIT_DIR/otto-lend.service" "$APPS/otto-lend-on.desktop" "$APPS/otto-lend-off.desktop"
    systemctl --user daemon-reload
    echo "Removed. (A firewall rule you added for port 11435 stays: sudo ufw delete allow 11435/tcp)"
    exit 0
fi

mkdir -p "$UNIT_DIR" "$APPS"
cat > "$UNIT_DIR/otto-lend.service" <<EOF
[Unit]
Description=Lend this computer's model to Otto (switch: python3 -m sim.lend off/on)
After=network-online.target

[Service]
WorkingDirectory=$REPO
ExecStart=$PY -m sim.lend serve ${1:-}
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF

for state in on off; do
    if [ $state = on ]; then name="Otto: use my laptop"; icon=media-playback-start
    else name="Otto: leave my laptop alone"; icon=media-playback-pause; fi
    cat > "$APPS/otto-lend-$state.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$name
Comment=Whether Otto may think with this laptop's model
Exec=sh -c 'cd "$REPO" && "$PY" -m sim.lend $state'
Icon=$icon
Terminal=false
Categories=Utility;
EOF
done

systemctl --user daemon-reload
systemctl --user enable --now otto-lend.service
echo "The gate runs on port 11435 and starts with your login."
echo "Switch it from the app menu (search 'Otto'), or: python3 -m sim.lend off / on"
echo
echo "Let the PC reach it (once, needs sudo), only from your home network:"
echo "  sudo ufw allow from 192.168.0.0/16 to any port 11435 proto tcp"
