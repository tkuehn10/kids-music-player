#!/usr/bin/env bash
# One-time Spotify login so the knob press can like/unlike songs.
# Needs SPOTIFY_CLIENT_ID in /etc/kidplayer/env (see README: "Liked Songs").
set -euo pipefail
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
set -a
# shellcheck disable=SC1091
. /etc/kidplayer/env
set +a
cd "$REPO_DIR/app"
exec "$HOME/kidplayer-venv/bin/python" -m kidplayer.spotify_login
