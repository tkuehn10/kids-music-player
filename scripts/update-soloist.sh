#!/usr/bin/env bash
# Install the latest Soloist build if it differs from the installed one.
# Builds expire 90 days after their build date (exit code 10), so every deploy runs this.
# Usage: update-soloist.sh [--no-restart]
set -euo pipefail

case "$(uname -m)" in
  aarch64) arch=arm64 ;;
  *) echo "Unsupported architecture $(uname -m): use the 64-bit Raspberry Pi OS" >&2; exit 1 ;;
esac
URL="https://soloist-builds.spotifycdn.com/soloist_release_${arch}.tar.gz"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
curl --fail --silent --show-error --location -o "$work/soloist.tar.gz" "$URL"
tar -xzf "$work/soloist.tar.gz" -C "$work"

if cmp -s "$work/soloist" /usr/local/bin/soloist 2>/dev/null; then
  echo "    Soloist up to date ($(/usr/local/bin/soloist --version))"
  exit 0
fi

sudo install -m 755 "$work/soloist" /usr/local/bin/soloist
echo "    installed Soloist $(/usr/local/bin/soloist --version)"

if [[ "${1:-}" != "--no-restart" ]]; then
  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
  systemctl --user restart soloist.service || true
fi
