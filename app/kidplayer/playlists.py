"""The playlists the picker offers: parsing, names and covers, and a small cache.

Playlists come from /etc/kidplayer/playlists.txt, one per line:

    https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=abc | Car songs
    spotify:album:4aawyAB9vmqN3uQ7FjRGTy
    # comment lines are ignored

A share link or a spotify: URI both work; "| Name" is optional. Names and
covers are found, best first, from: the name written in the file, Spotify's
public oEmbed endpoint, then whatever Soloist reports once it has been played.
Found names and covers are cached so they're there straight after a reboot.
"""

import json
import logging
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .soloist import cover_url, entity_name

log = logging.getLogger(__name__)

_KINDS = "playlist|album|track|show|episode"
_URI = re.compile(rf"spotify:({_KINDS}):([A-Za-z0-9]{{22}})")
_LINK = re.compile(rf"open\.spotify\.com/(?:intl-[a-z-]+/)?({_KINDS})/([A-Za-z0-9]{{22}})")


@dataclass
class Playlist:
    uri: str
    name: str = ""
    art_url: str | None = None
    user_named: bool = False


def to_uri(text: str) -> str | None:
    """'https://open.spotify.com/playlist/<id>?si=..' or 'spotify:playlist:<id>' -> URI."""
    m = _URI.search(text) or _LINK.search(text)
    return f"spotify:{m.group(1)}:{m.group(2)}" if m else None


def parse(lines: list[str]) -> list[Playlist]:
    out: list[Playlist] = []
    seen: set[str] = set()
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        target, _, name = line.partition("|")
        uri = to_uri(target)
        if not uri:
            log.warning("not a Spotify link or URI, skipping: %r", line)
            continue
        if uri in seen:
            continue
        seen.add(uri)
        out.append(Playlist(uri, name.strip(), None, bool(name.strip())))
    return out


def load(path: str, env_value: str = "") -> list[Playlist]:
    """playlists.txt first, then anything in the older PLAYLISTS env setting."""
    lines: list[str] = []
    try:
        lines = Path(path).read_text().splitlines()
    except FileNotFoundError:
        pass
    lines += env_value.split(",")
    return parse(lines)


def _oembed(uri: str) -> tuple[str, str | None]:
    _, kind, pid = uri.split(":")
    link = f"https://open.spotify.com/{kind}/{pid}"
    url = "https://open.spotify.com/oembed?url=" + urllib.parse.quote(link, safe="")
    with urllib.request.urlopen(url, timeout=5) as r:
        data = json.load(r)
    return data.get("title") or "", data.get("thumbnail_url")


class PlaylistStore:
    def __init__(self, items: list[Playlist], cache_path: Path | None = None):
        self.items = items
        self.cache_path = cache_path or Path(
            os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "kidplayer" / "playlists.json"
        try:
            cache = json.loads(self.cache_path.read_text())
        except (OSError, ValueError):
            cache = {}
        for p in items:
            c = cache.get(p.uri, {})
            p.name = p.name or c.get("name", "")
            p.art_url = c.get("art_url")

    def __len__(self) -> int:
        return len(self.items)

    def label(self, i: int) -> str:
        return self.items[i].name or f"Playlist {i + 1}"

    def index_of(self, uri: str | None) -> int | None:
        return next((i for i, p in enumerate(self.items) if p.uri == uri), None)

    def refresh(self) -> bool:
        """Blocking: look up missing names/covers via oEmbed. Returns True if anything changed."""
        changed = False
        for p in self.items:
            if p.name and p.art_url:
                continue
            try:
                title, thumb = _oembed(p.uri)
            except Exception as e:  # noqa: BLE001 - lookups are best-effort
                log.info("no oEmbed details for %s: %s", p.uri, e)
                continue
            if title and not p.name:
                p.name, changed = title, True
            if thumb and not p.art_url:
                p.art_url, changed = thumb, True
        if changed:
            self.save()
        return changed

    def learn(self, context: dict | None) -> bool:
        """Fill in a name/cover from a Soloist context entity (the thing now playing)."""
        i = self.index_of((context or {}).get("uri"))
        if i is None:
            return False
        p = self.items[i]
        changed = False
        name, art = entity_name(context), cover_url(context)
        if name and not p.user_named and name != p.name:
            p.name, changed = name, True
        if art and art != p.art_url:
            p.art_url, changed = art, True
        if changed:
            self.save()
        return changed

    def save(self) -> None:
        data = {p.uri: {"name": "" if p.user_named else p.name, "art_url": p.art_url}
                for p in self.items}
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(data, indent=1))
        except OSError as e:
            log.warning("couldn't save playlist cache: %s", e)
