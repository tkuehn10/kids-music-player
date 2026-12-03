"""Per-unit settings, read from the environment (/etc/kidplayer/env via systemd)."""

import os
from dataclasses import dataclass, field


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass
class Config:
    ws_url: str
    max_volume: int
    volume_step: int
    playlists: list[str]
    enc_a: int
    enc_b: int
    enc_sw: int
    # Pirate Audio 3W buttons (BCM). Y is 24, not 20: 18-21 belong to I2S.
    buttons: dict[str, int] = field(
        default_factory=lambda: {"A": 5, "B": 6, "X": 16, "Y": 24}
    )


def load() -> Config:
    env = os.environ
    playlists = [p.strip() for p in env.get("PLAYLISTS", "").split(",") if p.strip()]
    return Config(
        ws_url="ws://" + env.get("SOLOIST_WS", "127.0.0.1:9090"),
        max_volume=max(0, min(100, _int("MAX_VOLUME", 70))),
        volume_step=_int("VOLUME_STEP", 4),
        playlists=playlists,
        enc_a=_int("ENC_A", 17),
        enc_b=_int("ENC_B", 27),
        enc_sw=_int("ENC_SW", 22),
    )
