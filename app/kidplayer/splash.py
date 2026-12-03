"""Boot and shutdown screens, drawn outside the main UI.

  python -m kidplayer.splash boot      early in boot (kidplayer-splash.service start)
  python -m kidplayer.splash stop      as shutdown begins (kidplayer-splash.service stop)
  python -m kidplayer.splash poweroff  final screen, from the systemd-shutdown hook,
                                       after filesystems are read-only
"""

import subprocess
import sys

from .display import Display


def _rebooting() -> bool:
    try:
        jobs = subprocess.run(["systemctl", "list-jobs", "--no-legend"],
                              capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "reboot.target" in jobs


def main(argv: list[str]) -> None:
    mode = argv[1] if len(argv) > 1 else "boot"
    display = Display()
    if mode == "boot":
        display.message("Starting…", "Just a moment")
    elif mode == "stop":
        if _rebooting():
            display.message("Restarting…", "Back in a minute")
        else:
            display.message("Goodbye!", "Turning off…\nDon't unplug yet")
    elif mode in ("poweroff", "halt"):
        display.message("Goodbye!", "Safe to unplug")
    # "reboot" (from the shutdown hook) keeps the "Restarting…" screen


if __name__ == "__main__":
    main(sys.argv)
