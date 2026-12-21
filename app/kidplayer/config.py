"""Per-unit settings, read from the environment (/etc/kidplayer/env via systemd)."""

import os
from dataclasses import dataclass, field

from . import playlists as pl


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _hours(text: str) -> tuple[int, int] | None:
    """"21:00-07:00" -> (1260, 420) minutes after midnight. Empty or bad -> None."""
    try:
        start, end = (part.strip() for part in text.split("-"))
        mins = []
        for t in (start, end):
            h, m = t.split(":")
            h, m = int(h), int(m)
            if not (0 <= h < 24 and 0 <= m < 60):
                raise ValueError
            mins.append(h * 60 + m)
        return (mins[0], mins[1]) if mins[0] != mins[1] else None
    except ValueError:
        return None


@dataclass
class Config:
    ws_url: str
    max_volume: int
    volume_step: int
    playlists: list[pl.Playlist]
    enc_a: int
    enc_b: int
    enc_sw: int
    power_hold_secs: int
    picker_timeout_secs: int
    screen_off: tuple[int, int] | None  # (start, end) minutes after midnight
    screen_wake_secs: int
    sink_volume: float
    bt_max_volume: int
    bt_hold_secs: int
    spotify_client_id: str
    playlist_source: str
    account_playlists: str
    liked_entry: bool
    # Pirate Audio 3W buttons (BCM). Y is 24, not 20: 18-21 belong to I2S.
    buttons: dict[str, int] = field(
        default_factory=lambda: {"A": 5, "B": 6, "X": 16, "Y": 24}
    )
    # What each button does. The screen draws the matching icon next to each
    # button, so remapping a button is a change here only.
    # Actions: play_pause, next, prev, playlist
    actions: dict[str, str] = field(
        default_factory=lambda: {"A": "prev", "B": "play_pause", "X": "next", "Y": "playlist"}
    )


def load() -> Config:
    env = os.environ
    playlists = pl.load(env.get("PLAYLISTS_FILE", "/etc/kidplayer/playlists.txt"),
                        env.get("PLAYLISTS", ""))
    return Config(
        ws_url="ws://" + env.get("SOLOIST_WS", "127.0.0.1:9090"),
        max_volume=max(0, min(100, _int("MAX_VOLUME", 80))),
        volume_step=_int("VOLUME_STEP", 4),
        playlists=playlists,
        enc_a=_int("ENC_A", 17),
        enc_b=_int("ENC_B", 27),
        enc_sw=_int("ENC_SW", 22),
        power_hold_secs=max(2, _int("POWER_HOLD_SECS", 5)),
        picker_timeout_secs=max(3, _int("PICKER_TIMEOUT_SECS", 15)),
        screen_off=_hours(env.get("SCREEN_OFF_HOURS", "")),
        screen_wake_secs=max(3, _int("SCREEN_WAKE_SECS", 15)),
        sink_volume=float(env.get("SINK_VOLUME", 0.8)),
        bt_max_volume=max(0, min(100, _int("BT_MAX_VOLUME", _int("MAX_VOLUME", 80)))),
        bt_hold_secs=max(1, _int("BT_HOLD_SECS", 2)),
        spotify_client_id=env.get("SPOTIFY_CLIENT_ID", "").strip(),
        playlist_source=env.get("PLAYLIST_SOURCE", "auto").strip().lower(),
        account_playlists=env.get("ACCOUNT_PLAYLISTS", "all").strip().lower(),
        liked_entry=env.get("LIKED_SONGS_ENTRY", "yes").strip().lower() not in ("no", "0", "false", "off"),
    )
