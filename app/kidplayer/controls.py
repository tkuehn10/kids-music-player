"""Buttons and rotary encoder -> named events delivered on the asyncio loop."""

import asyncio
from typing import Callable

from gpiozero import Button, RotaryEncoder

from .config import Config


class Controls:
    """Emits: "A", "B", "X", "Y", "vol_up", "vol_down", "enc_press",
    and for a long knob press: "hold:<secs>" each second, then "power_off" at
    POWER_HOLD_SECS, or "hold_cancel" if released early.

    A short knob press fires "enc_press" on *release*, so the start of a long
    press doesn't toggle play/pause.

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

        self._hold_secs = cfg.power_hold_secs
        self._held = False
        self._fired = False
        sw = Button(cfg.enc_sw, bounce_time=0.05, hold_time=1, hold_repeat=True)
        sw.when_pressed = self._sw_pressed
        sw.when_held = lambda: self._sw_held(sw)
        sw.when_released = self._sw_released
        self._devices.append(sw)

    def _sw_pressed(self) -> None:
        self._held = False
        self._fired = False

    def _sw_held(self, sw: Button) -> None:  # called every second while held
        self._held = True
        secs = round(sw.held_time)
        if secs >= self._hold_secs:
            if not self._fired:
                self._fired = True
                self._emit("power_off")
        else:
            self._emit(f"hold:{secs}")

    def _sw_released(self) -> None:
        if not self._held:
            self._emit("enc_press")
        elif not self._fired:
            self._emit("hold_cancel")

    def _emit(self, event: str) -> None:
        self._loop.call_soon_threadsafe(self._handler, event)

    def close(self) -> None:
        for dev in self._devices:
            dev.close()
