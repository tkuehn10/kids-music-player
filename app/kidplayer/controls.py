"""Buttons and rotary encoder -> named events delivered on the asyncio loop."""

import asyncio
from typing import Callable

from gpiozero import Button, RotaryEncoder

from .config import Config


class Controls:
    """Emits: "A", "B", "X", "Y", "vol_up", "vol_down", "enc_press".

    gpiozero callbacks run on background threads, so every event is handed
    to the asyncio loop with call_soon_threadsafe.
    """

    def __init__(self, cfg: Config, loop: asyncio.AbstractEventLoop,
                 handler: Callable[[str], None]):
        self._loop = loop
        self._handler = handler
        self._devices = []  # keep references, or gpiozero closes the pins

        for name, pin in cfg.buttons.items():
            b = Button(pin, bounce_time=0.05)
            b.when_pressed = lambda n=name: self._emit(n)
            self._devices.append(b)

        enc = RotaryEncoder(cfg.enc_a, cfg.enc_b, max_steps=0)
        # If the knob turns the "wrong" way, swap ENC_A and ENC_B in the env file.
        enc.when_rotated_clockwise = lambda: self._emit("vol_up")
        enc.when_rotated_counter_clockwise = lambda: self._emit("vol_down")
        self._devices.append(enc)

        sw = Button(cfg.enc_sw, bounce_time=0.05)
        sw.when_pressed = lambda: self._emit("enc_press")
        self._devices.append(sw)

    def _emit(self, event: str) -> None:
        self._loop.call_soon_threadsafe(self._handler, event)

    def close(self) -> None:
        for dev in self._devices:
            dev.close()
