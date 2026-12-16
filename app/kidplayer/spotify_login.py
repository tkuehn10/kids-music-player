"""One-time Spotify login for Liked Songs, run over SSH: scripts/spotify-login.sh

Uses the Authorization Code flow with PKCE, so no client secret is stored.
The redirect goes to http://127.0.0.1:8888/callback on whatever computer you
open the link on. Nothing is listening there, so that page fails to load:
that's expected. Copy its full address back into this terminal.
"""

import base64
import hashlib
import os
import secrets
import sys
import urllib.parse

from .spotify_web import REDIRECT_URI, SCOPES, save_token, token_path, token_request


def main() -> int:
    client_id = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
    if not client_id:
        print("SPOTIFY_CLIENT_ID is empty in /etc/kidplayer/env - see the README.")
        return 1

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT_URI,
        "scope": SCOPES, "code_challenge_method": "S256", "code_challenge": challenge,
        "state": state, "show_dialog": "true",
    })

    print("\n1. Open this link on a phone or computer, and log in with the KID'S")
    print("   Spotify account (the one this player is paired to):\n")
    print(url)
    print("\n2. After you agree, the browser goes to a page that won't load.")
    print("   Copy that page's whole address and paste it here.\n")
    pasted = input("Address: ").strip()

    query = urllib.parse.parse_qs(urllib.parse.urlparse(pasted).query)
    if query.get("error"):
        print(f"Spotify said: {query['error'][0]}")
        return 1
    if query.get("state", [""])[0] != state or "code" not in query:
        print("That doesn't look like the right address (missing code or wrong state).")
        return 1

    token = token_request({
        "grant_type": "authorization_code", "code": query["code"][0],
        "redirect_uri": REDIRECT_URI, "client_id": client_id, "code_verifier": verifier,
    })
    save_token(token)
    print(f"\nDone. Saved to {token_path()}")
    print("Restart the UI:  systemctl --user restart kidplayer-ui")
    return 0


if __name__ == "__main__":
    sys.exit(main())
