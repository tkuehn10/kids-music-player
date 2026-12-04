"""Wire Soloist state -> screen, and buttons/knob -> Soloist commands.

Controls:
  A               previous track    (top left)
  B / knob press  play / pause      (bottom left)
  X               next track        (top right)
  Y               next playlist     (bottom right), from PLAYLISTS in the env file
  knob            volume, capped at MAX_VOLUME
  hold knob       shut down cleanly after POWER_HOLD_SECS (countdown on screen)
Button -> action mapping lives in Config.actions; the screen draws an icon
beside each button to match.
"""

import asyncio
import logging
import signal

from .config import Config, load
from .controls import Controls
from .display import Display, fetch_art
from .soloist import Soloist, track_info

log = logging.getLogger("kidplayer")

VOLUME_OVERLAY_SECS = 2.0


class App:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.display = Display()
        self.soloist = Soloist(cfg.ws_url, self.on_state)
        self.redraw = asyncio.Event()
        self.art_url: str | None = None
        self.art = None
        self.playlist_idx = -1
        self.volume_overlay_until = 0.0
        self.banner: str | None = None
        self.shutting_down = False
        self.loop = asyncio.get_running_loop()

    # -- Soloist -> app ------------------------------------------------------
    def on_state(self, state: dict, event: str) -> None:
        vol = state.get("volume")
        if event in ("volume_changed", "playback_state") and vol is not None \
                and vol > self.cfg.max_volume:
            # Someone pushed it past the cap from a phone: pull it back.
            log.info("volume %s above cap, clamping to %s", vol, self.cfg.max_volume)
            asyncio.create_task(self.soloist.command("set_volume", volume=self.cfg.max_volume))
        if event == "volume_changed":
            self._show_volume()
        self.redraw.set()

    # -- controls -> Soloist ---------------------------------------------------
    def on_control(self, event: str) -> None:
        asyncio.create_task(self.handle(event))

    async def handle(self, event: str) -> None:
        if self.shutting_down:
            return
        # Power controls work even with no Spotify session.
        if event.startswith("hold:"):
            left = self.cfg.power_hold_secs - int(event.split(":")[1])
            self.banner = f"Keep holding\nto turn off… {left}"
            self.redraw.set()
            return
        if event == "hold_cancel":
            self.banner = None
            self.redraw.set()
            return
        if event == "power_off":
            await self.power_off()
            return

        s = self.soloist.state
        if not s["logged_in"]:
            return
        action = "play_pause" if event == "enc_press" else self.cfg.actions.get(event, event)
        if action == "play_pause":
            await self.soloist.command("pause" if s["status"] == "playing" else "play")
        elif action == "next":
            await self.soloist.command("skip_next")
        elif action == "prev":
            await self.soloist.command("skip_prev")
        elif action == "playlist" and self.cfg.playlists:
            self.playlist_idx = (self.playlist_idx + 1) % len(self.cfg.playlists)
            if not s["is_active"]:
                await self.soloist.command("activate")
            await self.soloist.command("play", uri=self.cfg.playlists[self.playlist_idx])
        elif action in ("vol_up", "vol_down"):
            current = s["volume"] if s["volume"] is not None else self.cfg.max_volume // 2
            step = self.cfg.volume_step if action == "vol_up" else -self.cfg.volume_step
            new = max(0, min(self.cfg.max_volume, current + step))
            s["volume"] = new  # optimistic; volume_changed confirms
            self._show_volume()
            self.redraw.set()
            await self.soloist.command("set_volume", volume=new)

    async def power_off(self) -> None:
        """Pause, say goodbye, and shut the Pi down cleanly.

        install.sh adds a sudoers rule allowing exactly this command without a password.
        """
        self.shutting_down = True
        log.info("power off requested from the knob")
        if self.soloist.state["status"] == "playing":
            await self.soloist.command("pause")
        await asyncio.to_thread(self.display.message, "Goodbye!", "Turning off…\nDon't unplug yet")
        proc = await asyncio.create_subprocess_exec("sudo", "-n", "/usr/bin/systemctl", "poweroff")
        if await proc.wait() != 0:
            log.error("poweroff failed (exit %s) - is the sudoers rule installed?", proc.returncode)
            self.shutting_down = False
            self.banner = "Couldn't turn off"
            self.loop.call_later(3, self._clear_banner)
            self.redraw.set()

    def _clear_banner(self) -> None:
        self.banner = None
        self.redraw.set()

    def _show_volume(self) -> None:
        self.volume_overlay_until = self.loop.time() + VOLUME_OVERLAY_SECS
        self.loop.call_later(VOLUME_OVERLAY_SECS + 0.05, self.redraw.set)

    # -- rendering ---------------------------------------------------------------
    async def render_loop(self) -> None:
        while True:
            await self.redraw.wait()
            await asyncio.sleep(0.05)  # coalesce bursts of events into one frame
            self.redraw.clear()
            if self.shutting_down:
                continue  # leave the goodbye screen up

            state = self.soloist.state
            info = track_info(state.get("item"))
            url = info.art_url if info else None
            if url != self.art_url:
                self.art_url = url
                self.art = await asyncio.to_thread(fetch_art, url) if url else None

            overlay = state.get("volume") if self.loop.time() < self.volume_overlay_until else None
            hint = "Press ☰ for music" if self.cfg.playlists else ""
            icons = {btn: act for btn, act in self.cfg.actions.items()
                     if act != "playlist" or self.cfg.playlists}
            try:
                await asyncio.to_thread(self.display.render, state, info, self.art,
                                        overlay, self.cfg.max_volume, hint, icons,
                                        self.banner)
            except Exception:  # noqa: BLE001 - keep the UI alive
                log.exception("render failed")


async def amain() -> None:
    cfg = load()
    app = App(cfg)
    controls = Controls(cfg, app.loop, app.on_control)
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        app.loop.add_signal_handler(sig, stop.set)

    app.redraw.set()
    tasks = [asyncio.create_task(app.soloist.run()), asyncio.create_task(app.render_loop())]
    await stop.wait()
    for t in tasks:
        t.cancel()
    controls.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(amain())
