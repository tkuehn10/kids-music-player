"""Wire Soloist state -> screen, and buttons/knob -> Soloist commands.

Controls:
  A               previous track    (top left)
  B               play / pause      (bottom left)
  knob press      add the song to Liked Songs, or take it out (needs
                  scripts/spotify-login.sh; without it the knob press plays/pauses)
  X               next track        (top right)
  Y               open the playlist picker (bottom right): Liked Songs, then the account's
                  playlists and/or /etc/kidplayer/playlists.txt (PLAYLIST_SOURCE)
  knob            volume, capped at MAX_VOLUME
  In the picker:  knob scrolls, knob press or Y plays, any other button cancels,
                  and it closes by itself after PICKER_TIMEOUT_SECS
  hold ☰ (2 s)    Bluetooth screen: connect/pair/forget headphones and speakers
                  (see bluetooth_menu.py); audio follows a connected device
  hold knob       shut down cleanly after POWER_HOLD_SECS (countdown on screen)
  SCREEN_OFF_HOURS  screen and backlight off in that window; the first press of
                  anything only wakes it, for SCREEN_WAKE_SECS
Button -> action mapping lives in Config.actions; the screen draws an icon
beside each button to match.
"""

import asyncio
import logging
import signal
import time

from . import bluetooth as bt
from .bluetooth_menu import BluetoothMenu
from .config import Config, load
from .controls import Controls
from .display import Display, fetch_art, liked_art
from .playlists import Playlist, PlaylistStore, is_liked
from .soloist import Soloist, track_info
from .spotify_web import SpotifyWeb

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
        self.playlists = PlaylistStore(cfg.playlists, source=cfg.playlist_source,
                                       include_liked=cfg.liked_entry)
        self._account_fetched = -1e9  # loop time of the last account playlist fetch
        self._liked_art = None
        self.picker: int | None = None  # selected index while the picker is open
        self._picker_timer: asyncio.TimerHandle | None = None
        self.picker_art: dict[str, object] = {}  # art_url -> Image or None
        self.volume_overlay_until = 0.0
        self.banner: str | None = None
        self.shutting_down = False
        self.wake_until = 0.0         # loop time until which off hours are overridden
        self.screen_powered = True    # what the panel is actually doing
        self.bt_sink: str | None = None  # node.name of the Bluetooth output in use
        self.loop = asyncio.get_running_loop()
        self.btmenu = BluetoothMenu(self)
        self.web = SpotifyWeb(cfg.spotify_client_id)
        self.liked: dict[str, bool] = {}  # track uri -> in Liked Songs

    # -- Soloist -> app ------------------------------------------------------
    def on_state(self, state: dict, event: str) -> None:
        vol = state.get("volume")
        if event in ("volume_changed", "playback_state") and vol is not None \
                and vol > self.cap():
            # Someone pushed it past the cap from a phone: pull it back.
            log.info("volume %s above cap, clamping to %s", vol, self.cap())
            asyncio.create_task(self.soloist.command("set_volume", volume=self.cap()))
        if event == "volume_changed":
            self._show_volume()
        if event in ("playback_state", "context_changed"):
            self.playlists.learn(state.get("context"))
        if event in ("playback_state", "track_changed"):
            uri = (state.get("item") or {}).get("uri", "")
            if uri.startswith("spotify:track:") and uri not in self.liked and self.web.configured:
                self.liked[uri] = False  # placeholder so we only ask once
                asyncio.create_task(self._check_liked(uri))
        self.redraw.set()

    async def _check_liked(self, uri: str) -> None:
        saved = await self.web.is_saved(uri)
        if saved is None:
            self.liked.pop(uri, None)  # try again next time it plays
        else:
            self.liked[uri] = saved
            self.redraw.set()

    # -- controls -> Soloist ---------------------------------------------------
    def on_control(self, event: str) -> None:
        asyncio.create_task(self.handle(event))

    async def handle(self, event: str) -> None:
        if self.shutting_down:
            return
        if self.cfg.screen_off:
            was_dark = not self.screen_should_be_on()
            self.wake_until = self.loop.time() + self.cfg.screen_wake_secs
            self.loop.call_later(self.cfg.screen_wake_secs + 0.1, self.redraw.set)
            if was_dark and not (event.startswith("hold") or event == "power_off"):
                # In the dark you can't see the icons, so the first press only wakes.
                self.redraw.set()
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

        if event == "enc_press":
            action = "like" if self.web.configured else "play_pause"
        else:
            action = self.cfg.actions.get(event, event)
        # Bluetooth works with or without a Spotify session.
        if event == "bt_menu":
            if self.picker is not None:
                self.close_picker()
            if self.btmenu.is_open:
                self.btmenu.close()
            else:
                await self.btmenu.open()
            return
        if self.btmenu.is_open:
            await self.btmenu.event(event, action)
            return

        s = self.soloist.state
        if not s["logged_in"]:
            return
        if self.picker is not None:
            await self.picker_event(event, action)
            return
        if action == "play_pause":
            await self.soloist.command("pause" if s["status"] == "playing" else "play")
        elif action == "like":
            await self.toggle_like()
        elif action == "next":
            await self.soloist.command("skip_next")
        elif action == "prev":
            await self.soloist.command("skip_prev")
        elif action == "playlist" and len(self.playlists):
            self.open_picker()
        elif action in ("vol_up", "vol_down"):
            current = s["volume"] if s["volume"] is not None else self.cap() // 2
            step = self.cfg.volume_step if action == "vol_up" else -self.cfg.volume_step
            new = max(0, min(self.cap(), current + step))
            s["volume"] = new  # optimistic; volume_changed confirms
            self._show_volume()
            self.redraw.set()
            await self.soloist.command("set_volume", volume=new)

    # -- playlist picker ---------------------------------------------------------
    def open_picker(self) -> None:
        asyncio.create_task(self.refresh_account_playlists())  # quietly, if stale
        current = self.playlists.index_of((self.soloist.state.get("context") or {}).get("uri"))
        self.picker = current if current is not None else 0
        self._touch_picker()

    def close_picker(self) -> None:
        self.picker = None
        if self._picker_timer:
            self._picker_timer.cancel()
            self._picker_timer = None
        self.redraw.set()

    def _touch_picker(self) -> None:
        if self._picker_timer:
            self._picker_timer.cancel()
        self._picker_timer = self.loop.call_later(self.cfg.picker_timeout_secs, self.close_picker)
        self.redraw.set()

    async def picker_event(self, event: str, action: str) -> None:
        if event in ("vol_up", "vol_down"):
            step = 1 if event == "vol_up" else -1
            self.picker = (self.picker + step) % len(self.playlists)
            self._touch_picker()
        elif event == "enc_press" or action in ("playlist", "like"):
            uri = self.playlists.items[self.picker].uri
            self.close_picker()
            if not self.soloist.state["is_active"]:
                await self.soloist.command("activate")
            await self.soloist.command("play", uri=uri)
        else:  # any other button
            self.close_picker()

    def picker_icons(self) -> dict[str, str]:
        icons = {}
        for btn, act in self.cfg.actions.items():
            if act == "playlist":
                icons[btn] = "select"
            elif act == "prev":
                icons[btn] = "cancel"
        return icons

    async def refresh_playlists(self) -> None:
        if await asyncio.to_thread(self.playlists.refresh):
            self.redraw.set()

    async def refresh_account_playlists(self, force: bool = False) -> None:
        """Fetch the account's playlists (and id, for Liked Songs), at most every 5 min."""
        if not self.web.configured or self.cfg.playlist_source == "file" and not self.cfg.liked_entry:
            return
        if not force and self.loop.time() - self._account_fetched < 300:
            return
        self._account_fetched = self.loop.time()
        user_id, items = await self.web.account_playlists(
            owned_only=self.cfg.account_playlists == "owned",
            want_playlists=self.cfg.playlist_source != "file")
        if user_id is None:
            return
        current = self.playlists.items[self.picker].uri if self.picker is not None \
            and self.picker < len(self.playlists) else None
        self.playlists.set_account(
            user_id, None if items is None else [Playlist(i["uri"], i["name"], i["art_url"])
                                                 for i in items])
        if self.picker is not None:  # keep the same playlist selected if it's still there
            if not len(self.playlists):
                self.close_picker()
            else:
                idx = self.playlists.index_of(current)
                self.picker = idx if idx is not None else min(self.picker, len(self.playlists) - 1)
        log.info("picker has %d entries", len(self.playlists))
        self.redraw.set()

    # -- Liked Songs -------------------------------------------------------------------
    async def toggle_like(self) -> None:
        uri = (self.soloist.state.get("item") or {}).get("uri", "")
        if not uri.startswith("spotify:track:"):
            self.flash("Only songs can\nbe liked")
            return
        want = not self.liked.get(uri, False)
        self.liked[uri] = want  # show it straight away
        self.flash("♥ Added to\nLiked Songs" if want else "Removed from\nLiked Songs")
        if not await self.web.set_saved(uri, want):
            self.liked[uri] = not want
            self.flash("Couldn't change\nLiked Songs")

    def flash(self, text: str, secs: float = 2.0) -> None:
        self.banner = text
        self.loop.call_later(secs, lambda: self.banner == text and self._clear_banner())
        self.redraw.set()

    # -- audio output -------------------------------------------------------------------
    def cap(self) -> int:
        return self.cfg.bt_max_volume if self.bt_sink else self.cfg.max_volume

    async def check_audio_output(self) -> None:
        """Send audio to a connected Bluetooth device, else to the built-in speaker."""
        sinks, default = await bt.sinks()
        bt_sinks = [s for s in sinks if s.bluetooth]
        if bt_sinks:
            target = bt_sinks[0]
            if target.name != self.bt_sink:  # just connected
                log.info("audio -> %s", target.description)
                await bt.use_sink(target, self.cfg.sink_volume)
                self.bt_sink = target.name
                vol = self.soloist.state.get("volume")
                if vol is not None and vol > self.cap():
                    await self.soloist.command("set_volume", volume=self.cap())
                self.redraw.set()
            elif default != target.name:
                await bt.use_sink(target)
            return
        if self.bt_sink is not None:
            log.info("audio -> speaker")
            self.bt_sink = None
            self.redraw.set()
        builtin = next((s for s in sinks if not s.bluetooth), None)
        if builtin and default and default != builtin.name:
            await bt.use_sink(builtin)

    async def use_builtin_speaker(self) -> None:
        sinks, _ = await bt.sinks()
        builtin = next((s for s in sinks if not s.bluetooth), None)
        if builtin:
            await bt.use_sink(builtin)
        self.bt_sink = None
        self.redraw.set()

    async def audio_loop(self) -> None:
        while True:
            try:
                await self.check_audio_output()
            except Exception:  # noqa: BLE001 - keep trying
                log.exception("audio output check failed")
            await asyncio.sleep(5)

    # -- screen off hours ------------------------------------------------------------
    def in_off_hours(self) -> bool:
        if not self.cfg.screen_off:
            return False
        start, end = self.cfg.screen_off
        t = time.localtime()
        now = t.tm_hour * 60 + t.tm_min
        return start <= now < end if start < end else now >= start or now < end

    def screen_should_be_on(self) -> bool:
        return (self.shutting_down or not self.in_off_hours()
                or self.loop.time() < self.wake_until)

    async def off_hours_loop(self) -> None:
        """Notice the start and end of off hours."""
        while self.cfg.screen_off:
            await asyncio.sleep(20)
            if self.screen_should_be_on() != self.screen_powered:
                self.redraw.set()

    async def set_screen(self, on: bool) -> None:
        if on == self.screen_powered:
            return
        log.info("screen %s", "on" if on else "off")
        try:
            await asyncio.to_thread(self.display.set_power, on)
            self.screen_powered = on
        except Exception:  # noqa: BLE001 - never let this take the UI down
            log.exception("screen power change failed")

    async def power_off(self) -> None:
        """Pause, say goodbye, and shut the Pi down cleanly.

        install.sh adds a sudoers rule allowing exactly this command without a password.
        """
        self.shutting_down = True
        log.info("power off requested from the knob")
        await self.set_screen(True)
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

            want = self.screen_should_be_on()
            await self.set_screen(want)
            if not want:
                if self.picker is not None:
                    self.close_picker()
                if self.btmenu.is_open:
                    self.btmenu.close()
                continue

            if self.btmenu.is_open:
                try:
                    await asyncio.to_thread(self.btmenu.render, self.display)
                except Exception:  # noqa: BLE001 - keep the UI alive
                    log.exception("bluetooth screen render failed")
                continue

            if self.picker is not None:
                await self.render_picker()
                continue

            state = self.soloist.state
            info = track_info(state.get("item"))
            url = info.art_url if info else None
            if url != self.art_url:
                self.art_url = url
                self.art = await asyncio.to_thread(fetch_art, url) if url else None

            overlay = state.get("volume") if self.loop.time() < self.volume_overlay_until else None
            hint = "Press ☰ for music" if len(self.playlists) else ""
            icons = {btn: act for btn, act in self.cfg.actions.items()
                     if act != "playlist" or len(self.playlists)}
            try:
                await asyncio.to_thread(self.display.render, state, info, self.art,
                                        overlay, self.cap(), hint, icons,
                                        self.banner, self.bt_sink is not None,
                                        self.liked.get(info.uri, False) if info else False)
            except Exception:  # noqa: BLE001 - keep the UI alive
                log.exception("render failed")


    async def render_picker(self) -> None:
        idx = self.picker
        entry = self.playlists.items[idx]
        url = entry.art_url
        if is_liked(entry.uri) and not url:
            if self._liked_art is None:
                self._liked_art = liked_art()
            url = "liked:"
            self.picker_art[url] = self._liked_art
        if url and url not in self.picker_art:
            self.picker_art[url] = await asyncio.to_thread(fetch_art, url)
            if self.picker != idx:  # knob moved while we were downloading
                self.redraw.set()
                return
        playing = self.playlists.index_of((self.soloist.state.get("context") or {}).get("uri"))
        labels = [self.playlists.label(i) for i in range(len(self.playlists))]
        try:
            await asyncio.to_thread(self.display.render_picker, labels, idx,
                                    self.picker_art.get(url) if url else None,
                                    playing, self.picker_icons())
        except Exception:  # noqa: BLE001 - keep the UI alive
            log.exception("picker render failed")


async def amain() -> None:
    cfg = load()
    app = App(cfg)
    controls = Controls(cfg, app.loop, app.on_control)
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        app.loop.add_signal_handler(sig, stop.set)

    app.redraw.set()
    tasks = [asyncio.create_task(app.soloist.run()), asyncio.create_task(app.render_loop()),
             asyncio.create_task(app.refresh_playlists()),
             asyncio.create_task(app.refresh_account_playlists(force=True)),
             asyncio.create_task(app.off_hours_loop()),
             asyncio.create_task(app.audio_loop())]
    await stop.wait()
    for t in tasks:
        t.cancel()
    controls.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(amain())
