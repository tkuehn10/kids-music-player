#!/usr/bin/env bash
# Lock this unit to one Spotify account: clears the stored session, waits for
# the kid's phone to select the device, stores that session, then restarts.
set -euo pipefail
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

set -a
# shellcheck disable=SC1091
. /etc/kidplayer/env
set +a

systemctl --user stop kidplayer-ui.service soloist.service
echo "On the kid's phone: Spotify > device picker > '$DEVICE_NAME'"
soloist --device-name "$DEVICE_NAME" --api-key "$SOLOIST_API_KEY" --pair
systemctl --user start soloist.service kidplayer-ui.service
echo "Paired."
