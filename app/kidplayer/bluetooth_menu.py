"""The Bluetooth screen, opened by holding ☰ for BT_HOLD_SECS (default 2 s).

  Knob            move up and down the list
  Knob press / ✓  use the highlighted item: the built-in speaker, a paired device,
                  or "Find new…" (search, then pick a device to pair and connect)
  ✕               back (from search to the list, from the list to now playing)
  🗑  (twice)      forget the highlighted paired device
"""

import asyncio
import logging

from . import bluetooth as bt

log = logging.getLogger(__name__)

IDLE_CLOSE_SECS = 30
RESULT_SECS = 2.5


class BluetoothMenu:
    def __init__(self, app):
        self.app = app
        self.is_open = False
        self.mode = "list"          # list | scanning | busy | result
        self.idx = 0
        self.devices: list[bt.Device] = []
        self.forget_armed: int | None = None
        self.message = ("", "")
        self.scanner: bt.Scanner | None = None
        self._timer: asyncio.TimerHandle | None = None

    # -- open / close ------------------------------------------------------------------
    async def open(self) -> None:
        self.is_open, self.mode, self.idx, self.forget_armed = True, "list", 0, None
        self._busy("Bluetooth", "Loading…")
        await self._reload()
        self.mode = "list"
        self._touch()

    def close(self) -> None:
        if self.scanner:
            self.scanner.stop()
            self.scanner = None
        self.is_open = False
        if self._timer:
            self._timer.cancel()
            self._timer = None
        self.app.redraw.set()

    def _touch(self) -> None:
        if self._timer:
            self._timer.cancel()
        self._timer = self.app.loop.call_later(IDLE_CLOSE_SECS, self._idle)
        self.app.redraw.set()

    def _idle(self) -> None:
        if self.mode in ("busy",) or (self.mode == "scanning" and self.scanner
                                      and self.scanner.running):
            self._touch()
        else:
            self.close()

    async def _reload(self) -> None:
        self.devices = await bt.paired()

    # -- rows ---------------------------------------------------------------------------
    def rows(self) -> list[tuple[str, bool]]:
        """(label, ticked) for the current mode."""
        if self.mode == "scanning":
            return [(d.name, False) for d in self.scanner.found] if self.scanner else []
        using_bt = any(d.connected for d in self.devices)
        rows = [("Speaker", not using_bt)]
        for i, d in enumerate(self.devices, start=1):
            label = "Forget it?" if self.forget_armed == i else d.name
            rows.append((label, d.connected))
        rows.append(("Find new…", False))
        return rows

    def highlighted_device(self) -> bt.Device | None:
        if self.mode == "list" and 1 <= self.idx <= len(self.devices):
            return self.devices[self.idx - 1]
        return None

    # -- input ------------------------------------------------------------------------------
    async def event(self, event: str, action: str) -> None:
        if self.mode == "busy":
            return
        if self.mode == "result":
            self.mode = "list"
            self._touch()
            return
        self._touch()
        n = len(self.rows())
        if event in ("vol_up", "vol_down"):
            if n:
                self.idx = (self.idx + (1 if event == "vol_up" else -1)) % n
            self.forget_armed = None
        elif event == "enc_press" or action in ("playlist", "like"):
            await self._select()
        elif action == "next" and self.highlighted_device():
            await self._forget()
        else:  # back
            self.forget_armed = None
            if self.mode == "scanning":
                self.scanner.stop()
                self.scanner = None
                self.mode, self.idx = "list", len(self.devices) + 1
            else:
                self.close()

    async def _select(self) -> None:
        self.forget_armed = None
        if self.mode == "scanning":
            if not self.scanner.found:
                if not self.scanner.running:
                    self.scanner.start()
                return
            dev = self.scanner.found[min(self.idx, len(self.scanner.found) - 1)]
            self._busy(f"Pairing", f"{dev.name}…")
            await self._disconnect_all()
            ok = await bt.pair_and_connect(dev.mac)  # while the scan is still running
            self.scanner.stop()
            self.scanner = None
            await self._finish(ok, dev.name)
            return

        if self.idx == 0:  # built-in speaker
            self._busy("Switching", "to the speaker…")
            await self._disconnect_all()
            await self.app.use_builtin_speaker()
            await self._finish(True, "Speaker")
        elif self.idx == len(self.devices) + 1:  # Find new…
            self.mode, self.idx = "scanning", 0
            self.scanner = bt.Scanner(self.app.redraw.set, {d.mac for d in self.devices})
            self.scanner.start()
        else:
            dev = self.devices[self.idx - 1]
            if dev.connected:
                self.close()
                return
            self._busy("Connecting", f"{dev.name}…")
            await self._disconnect_all()
            await self._finish(await bt.connect(dev.mac), dev.name)

    async def _forget(self) -> None:
        if self.forget_armed != self.idx:
            self.forget_armed = self.idx
            return
        dev = self.highlighted_device()
        self.forget_armed = None
        self._busy("Forgetting", f"{dev.name}…")
        await bt.remove(dev.mac)
        await self._reload()
        self.mode, self.idx = "list", min(self.idx, len(self.devices))
        self._touch()

    async def _disconnect_all(self) -> None:
        for d in await bt.paired():
            if d.connected:
                await bt.disconnect(d.mac)

    def _busy(self, title: str, subtitle: str) -> None:
        self.mode, self.message = "busy", (title, subtitle)
        self.app.redraw.set()

    async def _finish(self, ok: bool, name: str) -> None:
        self.message = ("Connected!", name) if ok else ("Couldn't connect", "Is it switched on\nand in pairing mode?")
        self.mode = "result"
        await self._reload()
        await self.app.check_audio_output()
        self.app.redraw.set()
        if ok:
            self.app.loop.call_later(RESULT_SECS, self._close_if_result)
        else:
            self.app.loop.call_later(RESULT_SECS + 1, self._back_if_result)

    def _close_if_result(self) -> None:
        if self.is_open and self.mode == "result":
            self.close()

    def _back_if_result(self) -> None:
        if self.is_open and self.mode == "result":
            self.mode, self.idx = "list", 0
            self._touch()

    # -- rendering ----------------------------------------------------------------------------
    def icons(self) -> dict[str, str]:
        if self.mode in ("busy", "result"):
            return {}
        icons = {}
        for btn, act in self.app.cfg.actions.items():
            if act == "prev":
                icons[btn] = "cancel"
            elif act == "playlist":
                icons[btn] = "select"
            elif act == "next" and self.highlighted_device():
                icons[btn] = "forget"
        return icons

    def render(self, display) -> None:
        if self.mode in ("busy", "result"):
            display.message(*self.message)
            return
        if self.mode == "scanning":
            running = self.scanner and self.scanner.running
            title = "Searching…" if running else "Search finished"
            empty = ("Put headphones in\npairing mode" if running
                     else "Nothing found\nPress ✓ to try again")
        else:
            title, empty = "Bluetooth", ""
        display.render_list(title, self.rows(), self.idx, self.icons(), empty)
