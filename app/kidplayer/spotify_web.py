"""Spotify Web API, used only for Liked Songs (Soloist can't like tracks).

Set up once per player with scripts/spotify-login.sh, which stores a refresh
token in ~/.config/kidplayer/spotify-token.json. The login must be done with the
same Spotify account the player is paired to, or likes go to the wrong account.

Endpoints (Feb 2026 generic library API, scopes user-library-read/-modify):
  GET    /v1/me/library/contains?uris=...   -> [true]
  PUT    /v1/me/library?uris=...            save (a track -> Liked Songs)
  DELETE /v1/me/library?uris=...            remove
and for the picker (scopes playlist-read-private/-collaborative):
  GET    /v1/me                             the account's id (for Liked Songs)
  GET    /v1/me/playlists                   playlists the account owns or follows
"""

import asyncio
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = ("user-library-read user-library-modify "
          "playlist-read-private playlist-read-collaborative")
REDIRECT_URI = "http://127.0.0.1:8888/callback"


def token_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "kidplayer" / "spotify-token.json"


def save_token(data: dict, path: Path | None = None) -> None:
    path = path or token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.chmod(0o600)
    tmp.replace(path)


def token_request(fields: dict) -> dict:
    """POST to the token endpoint (blocking). PKCE: client_id, no secret."""
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(TOKEN_URL, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.load(r)
    data["expires_at"] = time.time() + int(data.get("expires_in", 3600)) - 60
    return data


class SpotifyWeb:
    def __init__(self, client_id: str, path: Path | None = None):
        self.client_id = client_id
        self.path = path or token_path()
        self._token: dict | None = None

    @property
    def configured(self) -> bool:
        return bool(self.client_id) and self.path.exists()

    def _access_token(self) -> str:
        if self._token is None:
            self._token = json.loads(self.path.read_text())
        if time.time() >= self._token.get("expires_at", 0):
            fresh = token_request({"grant_type": "refresh_token", "client_id": self.client_id,
                                   "refresh_token": self._token["refresh_token"]})
            # Spotify may rotate the refresh token; keep the old one if it doesn't.
            fresh.setdefault("refresh_token", self._token["refresh_token"])
            self._token = fresh
            save_token(fresh, self.path)
        return self._token["access_token"]

    def _call(self, method: str, path: str, uris: list[str]):
        url = f"{API}{path}?uris=" + urllib.parse.quote(",".join(uris), safe=",:")
        return self._request(method, url)

    def _request(self, method: str, url: str):
        for attempt in (1, 2):
            req = urllib.request.Request(url, method=method, headers={
                "Authorization": f"Bearer {self._access_token()}"})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    raw = r.read()
                    return json.loads(raw) if raw.strip() else None
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 1:  # token went stale early: refresh once
                    self._token["expires_at"] = 0
                    continue
                raise

    def _me_id(self) -> str:
        return self._request("GET", f"{API}/me")["id"]

    def _my_playlists(self, user_id: str, owned_only: bool) -> list[dict]:
        """All pages of /me/playlists -> [{uri, name, art_url}], in library order."""
        out, url = [], f"{API}/me/playlists?limit=50"
        for _ in range(20):  # 1000 playlists is plenty
            page = self._request("GET", url) or {}
            for it in page.get("items") or []:
                if not it or not it.get("uri"):
                    continue
                if owned_only and (it.get("owner") or {}).get("id") != user_id:
                    continue
                images = sorted((i for i in it.get("images") or [] if i.get("url")),
                                key=lambda i: i.get("width") or 0)
                art = next((i["url"] for i in images if (i.get("width") or 0) >= 150),
                           images[-1]["url"] if images else None)
                out.append({"uri": it["uri"], "name": it.get("name", ""), "art_url": art})
            url = page.get("next")
            if not url:
                break
        return out

    async def account_playlists(self, owned_only: bool, want_playlists: bool = True
                                ) -> tuple[str | None, list[dict] | None]:
        """(user id, playlists). Either is None if it couldn't be fetched."""
        try:
            user_id = await asyncio.to_thread(self._me_id)
        except Exception as e:  # noqa: BLE001 - offline etc: keep what we have
            log.warning("fetching Spotify account: %s", e)
            return None, None
        if not want_playlists:
            return user_id, None
        try:
            return user_id, await asyncio.to_thread(self._my_playlists, user_id, owned_only)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                log.warning("can't read playlists (HTTP %s): re-run scripts/spotify-login.sh "
                            "to allow it", e.code)
            else:
                log.warning("fetching playlists: %s", e)
        except Exception as e:  # noqa: BLE001
            log.warning("fetching playlists: %s", e)
        return user_id, None

    async def is_saved(self, uri: str) -> bool | None:
        try:
            result = await asyncio.to_thread(self._call, "GET", "/me/library/contains", [uri])
            return bool(result[0]) if result else None
        except Exception as e:  # noqa: BLE001 - liked state is cosmetic
            log.warning("checking liked state of %s: %s", uri, e)
            return None

    async def set_saved(self, uri: str, saved: bool) -> bool:
        try:
            await asyncio.to_thread(self._call, "PUT" if saved else "DELETE", "/me/library", [uri])
            return True
        except Exception as e:  # noqa: BLE001 - report failure on screen
            log.warning("%s %s: %s", "saving" if saved else "removing", uri, e)
            return False
