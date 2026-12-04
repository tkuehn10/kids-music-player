"""Client for Soloist's local WebSocket API (soloist --ws 127.0.0.1:9090).

Protocol: JSON text frames. Commands are {"type": "command", "command": ..., ...}.
Soloist pushes auth_state / playback_state on connect, then granular events.
"""

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Callable

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

log = logging.getLogger(__name__)


@dataclass
class TrackInfo:
    uri: str
    name: str
    artists: str
    art_url: str | None


def _name(entity: dict | None) -> str:
    return ((entity or {}).get("decorations", {}).get("identity", {}).get("name")) or ""


def cover_url(entity: dict | None) -> str | None:
    """Best-sized cover image URL of a Soloist entity (track, playlist, album...)."""
    covers = (entity or {}).get("decorations", {}).get("visual_identity", {}).get("cover", [])
    by_size = {c.get("size"): c.get("url") for c in covers if c.get("url")}
    return next(
        (by_size[s] for s in ("default", "large", "small", "xlarge") if s in by_size),
        covers[0].get("url") if covers else None,
    )


def entity_name(entity: dict | None) -> str:
    return _name(entity)


def track_info(item: dict | None) -> TrackInfo | None:
    """Pull the bits the screen needs out of a Soloist track/episode entity."""
    if not item:
        return None
    deco = item.get("decorations", {})
    artists = ", ".join(
        n for n in (_name(c.get("entity")) for c in deco.get("creators", [])) if n
    )
    return TrackInfo(item.get("uri", ""), _name(item), artists, cover_url(item))


class Soloist:
    def __init__(self, url: str, on_change: Callable[[dict, str], None]):
        self.url = url
        self.on_change = on_change
        self._ws = None
        self.state: dict = {
            "connected": False,
            "logged_in": False,
            "is_active": False,
            "status": "idle",  # idle | playing | paused | buffering
            "item": None,
            "context": None,
            "volume": None,
        }

    async def run(self) -> None:
        """Connect, keep state current, reconnect forever."""
        while True:
            try:
                async with connect(self.url) as ws:
                    self._ws = ws
                    self.state["connected"] = True
                    log.info("connected to %s", self.url)
                    async for raw in ws:
                        try:
                            self._handle(json.loads(raw))
                        except (ValueError, TypeError):
                            log.warning("bad message: %r", raw[:200])
            except (OSError, ConnectionClosed) as e:
                log.warning("soloist connection: %s", e)
            self._ws = None
            self.state.update(connected=False, logged_in=False)
            self.on_change(self.state, "disconnected")
            await asyncio.sleep(2)

    def _handle(self, msg: dict) -> None:
        t = msg.get("type")
        s = self.state
        if t == "auth_state":
            s["logged_in"] = bool(msg.get("logged_in"))
            s["is_active"] = bool(msg.get("is_active"))
        elif t == "playback_state":
            for k in ("status", "item", "context", "volume", "is_active"):
                if k in msg:
                    s[k] = msg[k]
        elif t == "track_changed":
            s["item"] = msg.get("item")
        elif t == "playback_changed":
            s["status"] = msg.get("status", s["status"])
        elif t == "volume_changed":
            s["volume"] = msg.get("volume")
        elif t == "device_changed":
            s["is_active"] = bool(msg.get("is_active"))
        elif t == "context_changed":
            s["context"] = msg.get("context")
        elif t == "error":
            log.warning("soloist error: %s", msg.get("message"))
            return
        else:
            return  # command_result, position_sync, queue_changed, options_changed
        self.on_change(s, t)

    async def command(self, name: str, **fields) -> None:
        if self._ws is None:
            log.info("ignoring %s: not connected", name)
            return
        await self._ws.send(json.dumps({"type": "command", "command": name, **fields}))
