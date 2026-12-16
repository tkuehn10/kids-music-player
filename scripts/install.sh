#!/usr/bin/env bash
# Idempotent setup for one player unit. Safe to re-run after every code change.
# Run as the normal user (pi), not root; it uses sudo where needed.
# Prints REBOOT_REQUIRED on the last line if /boot/firmware/config.txt changed.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$HOME/kidplayer-venv"
ENV_FILE=/etc/kidplayer/env
BOOT_CFG=/boot/firmware/config.txt
REBOOT=0

if [[ $EUID -eq 0 ]]; then
  echo "Run as your normal user, not root." >&2
  exit 1
fi
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

echo "==> Packages"
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
  pipewire pipewire-pulse wireplumber pipewire-bin \
  bluez libspa-0.2-bluetooth \
  python3-venv python3-gpiozero python3-lgpio python3-pil python3-spidev python3-numpy \
  fonts-dejavu-core gpiod rsync curl >/dev/null

echo "==> Boot config"
tmp="$(mktemp)"
# Drop our old block and any hand-added copies of the same lines, then append the block.
sed -e '/^# >>> kidplayer/,/^# <<< kidplayer/d' \
    -e '/^dtparam=spi=on/d' \
    -e '/^dtoverlay=spi0-2cs/d' \
    -e '/^dtoverlay=hifiberry-dac/d' \
    -e '/^gpio=25=op,dh/d' \
    -e 's/^dtparam=audio=on/dtparam=audio=off/' \
    "$BOOT_CFG" > "$tmp"
cat "$REPO_DIR/system/boot-config.txt" >> "$tmp"
if ! cmp -s "$tmp" "$BOOT_CFG"; then
  sudo cp "$BOOT_CFG" "$BOOT_CFG.bak"
  sudo cp "$tmp" "$BOOT_CFG"
  echo "    updated (backup at $BOOT_CFG.bak)"
  REBOOT=1
fi
rm -f "$tmp"

echo "==> Python environment"
[[ -d "$VENV" ]] || python3 -m venv --system-site-packages "$VENV"
"$VENV/bin/pip" install -q --upgrade -r "$REPO_DIR/app/requirements.txt"

echo "==> Per-unit settings"
if [[ ! -f "$ENV_FILE" ]]; then
  sudo install -d -m 755 /etc/kidplayer
  sudo install -m 600 -o "$USER" -g "$USER" "$REPO_DIR/system/kidplayer.env.example" "$ENV_FILE"
  echo "    created $ENV_FILE - edit it (DEVICE_NAME, SOLOIST_API_KEY)"
fi
if [[ ! -f /etc/kidplayer/playlists.txt ]]; then
  sudo install -m 644 -o "$USER" -g "$USER" "$REPO_DIR/system/playlists.example.txt" \
    /etc/kidplayer/playlists.txt
  echo "    created /etc/kidplayer/playlists.txt - add the kid's playlists"
fi

echo "==> Soloist"
"$REPO_DIR/scripts/update-soloist.sh" --no-restart

echo "==> Bluetooth audio"
sudo rfkill unblock bluetooth || true
sudo systemctl enable --now --quiet bluetooth.service
wp_dir="$HOME/.config/wireplumber/wireplumber.conf.d"
mkdir -p "$wp_dir"
if ! cmp -s "$REPO_DIR/system/wireplumber/50-bluez-headless.conf" "$wp_dir/50-bluez-headless.conf"; then
  cp "$REPO_DIR/system/wireplumber/50-bluez-headless.conf" "$wp_dir/"
  systemctl --user restart wireplumber.service || true
  echo "    WirePlumber Bluetooth config updated"
fi

echo "==> Boot/shutdown screens and knob power-off"
render() {  # fill in the @...@ placeholders in a template
  sed -e "s|@REPO_DIR@|$REPO_DIR|g" -e "s|@VENV@|$VENV|g" -e "s|@USER@|$USER|g" "$1"
}
render "$REPO_DIR/system/systemd/kidplayer-splash.service" \
  | sudo tee /etc/systemd/system/kidplayer-splash.service >/dev/null
sudo install -d -m 755 /usr/lib/systemd/system-shutdown  # not created by default
render "$REPO_DIR/system/shutdown-hook.sh" \
  | sudo install -m 755 -o root -g root /dev/stdin /usr/lib/systemd/system-shutdown/kidplayer-splash
sudo systemctl daemon-reload
sudo systemctl enable --quiet kidplayer-splash.service
# Let the UI (running as $USER) power the Pi off, and nothing else.
sudoers_tmp="$(mktemp)"
echo "$USER ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff" > "$sudoers_tmp"
if sudo visudo -cqf "$sudoers_tmp"; then
  sudo install -m 440 -o root -g root "$sudoers_tmp" /etc/sudoers.d/kidplayer-poweroff
else
  echo "!!  sudoers rule failed validation; knob power-off won't work" >&2
fi
rm -f "$sudoers_tmp"

echo "==> Services"
unit_dir="$HOME/.config/systemd/user"
mkdir -p "$unit_dir"
for unit in soloist.service kidplayer-ui.service; do
  render "$REPO_DIR/system/systemd/$unit" > "$unit_dir/$unit"
done
sudo loginctl enable-linger "$USER"   # user services run at boot with nobody logged in
systemctl --user daemon-reload
systemctl --user enable --quiet soloist.service kidplayer-ui.service

if grep -q '^SOLOIST_API_KEY=$' "$ENV_FILE"; then
  echo "!!  SOLOIST_API_KEY is empty in $ENV_FILE - not starting services"
elif [[ $REBOOT -eq 0 ]]; then
  systemctl --user restart soloist.service kidplayer-ui.service
  echo "    services restarted"
fi

[[ $REBOOT -eq 1 ]] && echo "REBOOT_REQUIRED"
exit 0
