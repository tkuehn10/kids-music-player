"""Spotify Web API, used only for Liked Songs (Soloist can't like tracks).

Set up once per player with scripts/spotify-login.sh, which stores a refresh
token in ~/.config/kidplayer/spotify-token.json. The login must be done with the
same Spotify account the player is paired to, or likes go to the wrong account.

Endpoints (Feb 2026 generic library API, scopes user-library-read/-modify):
  GET    /v1/me/library/contains?uris=...   -> [true]
  PUT    /v1/me/library?uris=...            save (a track -> Liked Songs)
  DELETE /v1/me/library?uris=...            remove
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
SCOPES = "user-library-read user-library-modify"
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
