#!/bin/sh
# Installed to /usr/lib/systemd/system-shutdown/kidplayer-splash by install.sh.
# systemd-shutdown runs this at the very end, after every process has stopped and
# filesystems are read-only, with $1 = poweroff | halt | reboot | kexec.
# That makes it the right moment to say "Safe to unplug".
[ "$1" = poweroff ] || [ "$1" = halt ] || exit 0
cd "@REPO_DIR@/app" || exit 0
exec timeout 15 "@VENV@/bin/python" -m kidplayer.splash "$1"
