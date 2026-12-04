"""Per-unit settings, read from the environment (/etc/kidplayer/env via systemd)."""

import os
from dataclasses import dataclass, field

from . import playlists as pl


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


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
    )
