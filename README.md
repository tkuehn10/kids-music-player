# Kids music player

A small Spotify Connect player for a kid: Raspberry Pi 3A+, Pimoroni Pirate Audio 3W
(screen, four buttons, stereo speaker amp) and a rotary encoder for volume.
Audio comes from [Spotify Soloist](https://developer.spotify.com/documentation/soloist),
Spotify's official Connect receiver for Linux. This repo adds the on-device UI and
the setup that turns a fresh SD card into a working player.

## Layout

```
app/kidplayer/      UI service: Soloist WebSocket client, screen, buttons, knob
tools/hwtest.py     hardware smoke test (screen, buttons, encoder)
system/             boot config block, systemd user units, env file template
scripts/install.sh  idempotent unit setup - run on the Pi, re-run any time
scripts/update-soloist.sh   fetch the latest Soloist build (builds expire after 90 days)
scripts/pair.sh     lock a unit to one Spotify account
ansible/            deploy this checkout to every unit with one command
```

## Hardware

| Function | BCM GPIO |
|---|---|
| I2S audio (DAC/amp) | 18, 19, 21 (20 also claimed by I2S) |
| DAC enable | 25 |
| Display SPI | 10 (MOSI), 11 (SCLK), 7 (CE1), 9 (D/C), 13 (backlight) |
| Buttons A / B / X / Y | 5 / 6 / 16 / **24** |
| Encoder A / B / switch | 17 / 27 / 22, common to GND |

Button Y is on 24, not 20 as some retailer listings say: 20 belongs to I2S.

## Controls

| Input | Position | Icon on screen | Action |
|---|---|---|---|
| A | top left | ⏮ | Previous track |
| B | bottom left | ▶ / ❚❚ | Play / pause |
| Press the knob | | ♥ on the cover | Add to / remove from Liked Songs (play/pause until set up) |
| X | top right | ⏭ | Next track |
| Y | bottom right | ☰ | Open the playlist picker (hidden if no playlists set) |
| Knob | | volume bar | Volume, capped at `MAX_VOLUME` (phones are clamped to the cap too) |
| Hold the knob 5 s | | countdown | Shut down cleanly (`POWER_HOLD_SECS`); let go early to cancel |

## Volume

Two settings in `/etc/kidplayer/env`, both applied automatically:

- `SINK_VOLUME` (default 0.8): the fixed PipeWire output level, set each time the UI
  starts. Change it here rather than with `wpctl`, or it resets on the next restart.
- `MAX_VOLUME` (default 80): the highest Soloist volume the knob or a phone can reach.

## Playlist picker

Press ☰ to open it. The selected playlist's cover and name fill the screen.

| Input | In the picker |
|---|---|
| Turn the knob | Scroll through playlists (wraps around) |
| Press the knob, or ☰ | Play the selected playlist |
| A (✕) or any other button | Close without changing anything |
| Nothing for 15 s | Closes by itself (`PICKER_TIMEOUT_SECS`) |

The playlist that's currently playing has a green outline.

### What the picker lists

With the Spotify login (see Liked Songs below) the picker fills itself from the
kid's account: **Liked Songs** first, then their playlists. It refreshes at start-up
and when ☰ opens (at most every 5 minutes), and keeps the last list for offline use.

| Setting in `/etc/kidplayer/env` | Values (default first) |
|---|---|
| `PLAYLIST_SOURCE` | `auto`: the account's playlists, or `playlists.txt` if those aren't available · `account` · `file` · `both` (`playlists.txt` first, then the account's) |
| `ACCOUNT_PLAYLISTS` | `all`: ones the kid made or follows · `owned`: only ones they made |
| `LIKED_SONGS_ENTRY` | `yes` · `no` |

`/etc/kidplayer/playlists.txt` holds one Spotify share link or URI per line,
optionally followed by `| Name`; albums, tracks and podcasts work too. Restart the
UI after editing it: `systemctl --user restart kidplayer-ui`. Names and covers for
those come from the `| Name`, Spotify's oEmbed endpoint, or what Soloist reports once
played, cached in `~/.cache/kidplayer/playlists.json`.

## Liked Songs (knob press)

Press the knob to add the playing song to the kid's Liked Songs, or press again to
take it out. A ♥ on the cover shows it's liked. Soloist can't do this, so it uses
Spotify's Web API (`PUT`/`DELETE /me/library`), which needs a one-time setup.
Until then, the knob press plays/pauses.

1. At developer.spotify.com/dashboard (logged in as you), **Create app**: any name,
   Redirect URI `http://127.0.0.1:8888/callback`, tick **Web API**. Copy the
   **Client ID**. One app serves both players.
2. In the app's **User Management**, add each kid's name and Spotify account email.
   Development Mode allows up to five users and needs the app owner on Premium.
3. On each Pi: add `SPOTIFY_CLIENT_ID=<the id>` to `/etc/kidplayer/env`, then run
   `~/kids-music-player/scripts/spotify-login.sh`. Open the link it prints, log in
   as **the kid** (the account the player is paired to), agree, then copy the address
   of the page that fails to load back into the terminal.
4. `systemctl --user restart kidplayer-ui`

The login is stored in `~/.config/kidplayer/spotify-token.json` (mode 600) and
refreshes itself. Logins made before the account-playlists feature only cover Liked
Songs: run `spotify-login.sh` again to let the picker read playlists. In the playlist picker and the Bluetooth screen the knob press
still means "select".

## Bluetooth headphones and speakers

Hold ☰ for 2 s (`BT_HOLD_SECS`) to open the Bluetooth screen; a short press still
opens the playlist picker. Bluetooth works even before Spotify is paired.

| Input | On the Bluetooth screen |
|---|---|
| Turn the knob | Move through: Speaker, paired devices (✓ = in use), Find new… |
| Knob press or ✓ | Use it: switch to the built-in speaker, connect a paired device, or search |
| ✓ on a search result | Pair, trust and connect it (put it in pairing mode first) |
| 🗑 twice | Forget the highlighted paired device |
| ✕ | Back |

Audio follows Bluetooth automatically: when a paired device switches on and
connects, sound moves to it and a small ᛒ shows on the now-playing screen; when it
goes away, sound returns to the speaker. While Bluetooth is in use the volume cap is
`BT_MAX_VOLUME` (defaults to `MAX_VOLUME`), worth setting lower for headphones.

The Pi 3A+ shares one radio between Wi-Fi and Bluetooth. Keep the Pi on 5 GHz Wi-Fi
if you can; searches use classic-Bluetooth-only scans (`scan bredr`) to keep the
radio load down.

## Screen off at night

Set `SCREEN_OFF_HOURS` in `/etc/kidplayer/env`, e.g. `SCREEN_OFF_HOURS=20:30-07:00`
(24-hour times, may cross midnight; empty keeps the screen on). In that window the
backlight is off and the panel asleep. Music keeps playing and all controls work.
In the dark the first press of anything only lights the screen, for
`SCREEN_WAKE_SECS` (default 15), since the button icons can't be seen; the next
press does its normal job. Holding the knob to shut down works straight away.
Times use the Pi's clock: check `timedatectl` shows your time zone.

## Boot and shutdown screens

| When | Screen | Drawn by |
|---|---|---|
| ~10 s after power-on | Starting… | `kidplayer-splash.service` (system unit, runs before user sessions) |
| UI up, no account | Hello! Pick this speaker in Spotify | `kidplayer-ui` |
| Shutdown begins | Goodbye! Turning off… Don't unplug yet | splash service stop, or the knob |
| Restart begins | Restarting… | splash service stop |
| Fully halted | Goodbye! Safe to unplug | `/usr/lib/systemd/system-shutdown/kidplayer-splash`, after filesystems are read-only |

The screen keeps its last image while the Pi is powered, so "Safe to unplug" stays up
after the Pi halts. The knob power-off uses a sudoers rule that allows only
`systemctl poweroff` (`/etc/sudoers.d/kidplayer-poweroff`).

To remap a button, change `actions` in `app/kidplayer/config.py`; the icons follow.
If an icon sits next to the wrong button, adjust `ICON_POS` in `app/kidplayer/display.py`.

## Set up a new unit

1. Flash **Raspberry Pi OS Lite (64-bit)** with Raspberry Pi Imager. Set the hostname
   (e.g. `rpi-music-2`), user `pi`, Wi-Fi and SSH.
2. Add the unit to `ansible/inventory.ini` (copy `inventory.example.ini`) and deploy:
   ```
   cd ansible && ansible-playbook deploy.yml -K --limit kid2
   ```
   The first run reboots the Pi to apply the boot config and creates `/etc/kidplayer/env`.
3. On the Pi, fill in `/etc/kidplayer/env` (`DEVICE_NAME`, the kid's `SOLOIST_API_KEY`)
   and add playlists to `/etc/kidplayer/playlists.txt`. Each kid generates their own
   key from Spotify for Developers.
4. Pair it to the kid's account: `~/kids-music-player/scripts/pair.sh`, then pick the
   device in Spotify on the kid's phone.
5. Deploy again (or run `scripts/install.sh` on the Pi) to start the services.

Without Ansible, the same thing by hand: copy the repo to `~/kids-music-player` on the Pi
and run `scripts/install.sh`.

## Updating

```
git pull                      # or check out a release tag
cd ansible
ansible-playbook deploy.yml -K --limit kid1   # try it on one unit
ansible-playbook deploy.yml -K                # then both (-K: the Pi sudo password)
```

Every deploy also refreshes Soloist, so builds never reach their expiry. If a unit
sits undeployed for 90 days, Soloist exits with code 10 and systemd leaves it stopped
until the next deploy.

## On the Pi

```
systemctl --user status soloist kidplayer-ui
journalctl --user -u kidplayer-ui -f
systemctl --user stop kidplayer-ui && ~/kidplayer-venv/bin/python ~/kids-music-player/tools/hwtest.py
```

## Troubleshooting notes

- **`ValueError: (22, 'Invalid argument')` from st7789:** pass pin *names*
  (`dc="GPIO9"`), not ints. Bare ints can land on the Pi 3's 8-line
  `raspberrypi-exp-gpio` chip.
- **GPIO9 shows `consumer="kernel"`:** SPI has claimed MISO. `dtoverlay=spi0-2cs,no_miso`
  (in `system/boot-config.txt`) frees it.
- **Buttons do nothing:** gpiozero closes a `Button` that isn't referenced; keep them in
  a list.
- **librespot / raspotify `error audio key`:** Spotify blocks newer accounts there. That's
  why this uses Soloist.
