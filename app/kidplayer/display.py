"""Pirate Audio 240x240 ST7789 screen: now-playing view."""

import io
import logging
import time
import urllib.request

from PIL import Image, ImageDraw, ImageFont

from .soloist import TrackInfo

log = logging.getLogger(__name__)

W = H = 240
ART = 150
BG = (16, 24, 48)
PANEL = (40, 52, 90)
TEXT = (255, 255, 255)
SUBTEXT = (170, 185, 220)
ACCENT = (80, 200, 140)
WARN = (240, 170, 60)

ICON = (200, 210, 235)

# Icon centres next to each Pirate Audio button, with the screen at rotation=90:
# A top-left, B bottom-left, X top-right, Y bottom-right.
ICON_POS = {"A": (11, 18), "B": (11, 222), "X": (229, 18), "Y": (229, 222)}

_FONT_DIR = "/usr/share/fonts/truetype/dejavu/"


def _tri(d, x, y, w, h, right=True, fill=ICON):
    """Filled triangle in the box (x, y, w, h), pointing right or left."""
    pts = [(x, y), (x, y + h), (x + w, y + h / 2)] if right else \
          [(x + w, y), (x + w, y + h), (x, y + h / 2)]
    d.polygon(pts, fill=fill)


def draw_icon(d: ImageDraw.ImageDraw, action: str, cx: int, cy: int, playing: bool) -> None:
    """~16 px icon for a button action, centred on (cx, cy)."""
    if action == "play_pause":
        if playing:  # show what the button will do: pause
            d.rectangle((cx - 6, cy - 7, cx - 2, cy + 7), fill=ICON)
            d.rectangle((cx + 2, cy - 7, cx + 6, cy + 7), fill=ICON)
        else:
            _tri(d, cx - 5, cy - 8, 13, 16)
    elif action == "next":
        _tri(d, cx - 8, cy - 6, 7, 12)
        _tri(d, cx - 1, cy - 6, 7, 12)
        d.rectangle((cx + 6, cy - 6, cx + 8, cy + 6), fill=ICON)
    elif action == "prev":
        d.rectangle((cx - 8, cy - 6, cx - 6, cy + 6), fill=ICON)
        _tri(d, cx - 6, cy - 6, 7, 12, right=False)
        _tri(d, cx + 1, cy - 6, 7, 12, right=False)
    elif action == "playlist":
        for dy in (-6, 0, 6):
            d.rectangle((cx - 8, cy + dy - 1, cx + 8, cy + dy + 1), fill=ICON)
    elif action == "cancel":
        d.line((cx - 7, cy - 7, cx + 7, cy + 7), fill=ICON, width=3)
        d.line((cx - 7, cy + 7, cx + 7, cy - 7), fill=ICON, width=3)
    elif action == "forget":  # bin
        d.rectangle((cx - 7, cy - 7, cx + 7, cy - 5), fill=ICON)
        d.rectangle((cx - 2, cy - 9, cx + 2, cy - 7), fill=ICON)
        d.polygon([(cx - 6, cy - 4), (cx + 6, cy - 4), (cx + 5, cy + 8), (cx - 5, cy + 8)], fill=ICON)
    elif action == "select":
        d.line((cx - 8, cy, cx - 3, cy + 6, cx + 8, cy - 7), fill=ACCENT, width=4, joint="curve")


def draw_bt(d: ImageDraw.ImageDraw, cx: int, cy: int, h: int, fill=ICON, width: int = 2) -> None:
    """Bluetooth rune, h pixels tall, centred on (cx, cy)."""
    t, b, q = cy - h / 2, cy + h / 2, h / 4
    d.line((cx - q, cy - q, cx + q, cy + q, cx, b, cx, t, cx + q, cy - q, cx - q, cy + q),
           fill=fill, width=width, joint="curve")


HEART = (240, 90, 130)


def draw_heart(d: ImageDraw.ImageDraw, cx: int, cy: int, s: int, fill=HEART) -> None:
    """Filled heart about 2*s wide, centred on (cx, cy)."""
    r = s / 2
    d.ellipse((cx - s, cy - r - r / 2, cx, cy + r - r / 2), fill=fill)
    d.ellipse((cx, cy - r - r / 2, cx + s, cy + r - r / 2), fill=fill)
    d.polygon([(cx - s, cy - r / 2), (cx + s, cy - r / 2), (cx, cy + s)], fill=fill)


def _font(bold: bool, size: int):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(_FONT_DIR + name, size)
    except OSError:
        return ImageFont.load_default(size)


def liked_art() -> Image.Image:
    """Our own Liked Songs cover: purple-blue gradient with a white heart."""
    img = Image.new("RGB", (ART, ART))
    d = ImageDraw.Draw(img)
    top, bottom = (80, 30, 200), (130, 190, 230)
    for y in range(ART):
        t = y / (ART - 1)
        d.line((0, y, ART, y), fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    draw_heart(d, ART // 2, ART // 2 - 4, 34, fill=(255, 255, 255))
    return img


def fetch_art(url: str) -> Image.Image | None:
    """Blocking download; call via asyncio.to_thread."""
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            img = Image.open(io.BytesIO(r.read())).convert("RGB")
        return img.resize((ART, ART), Image.LANCZOS)
    except Exception as e:  # noqa: BLE001 - art is cosmetic, never fatal
        log.warning("album art %s: %s", url, e)
        return None


class Display:
    def __init__(self):
        from st7789 import ST7789  # imported here so the module loads off-Pi

        # Pin *names*, not ints: bare ints can resolve to the 8-line
        # raspberrypi-exp-gpio chip on a Pi 3 and fail with EINVAL.
        self._disp = ST7789(
            port=0, cs=1, dc="GPIO9", backlight="GPIO13",
            rotation=90, spi_speed_hz=80_000_000,
        )
        self.f_title = _font(True, 21)
        self.f_sub = _font(False, 17)
        self.f_big = _font(True, 26)

    def set_power(self, on: bool) -> None:
        """Backlight and panel together. Off = backlight off and the ST7789 asleep."""
        d = self._disp
        if on:
            d.command(0x11)  # SLPOUT
            time.sleep(0.12)  # datasheet: wait 120 ms after sleep out
            d.command(0x29)  # DISPON
            d.set_backlight(True)
        else:
            d.set_backlight(False)
            d.command(0x28)  # DISPOFF
            d.command(0x10)  # SLPIN

    def message(self, title: str, subtitle: str = "") -> None:
        """Full-screen message (boot, shutdown, errors)."""
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.text((W // 2, 100), title, font=self.f_big, fill=TEXT, anchor="mm")
        if subtitle:
            d.multiline_text((W // 2, 155), subtitle, font=self.f_sub, fill=SUBTEXT,
                             anchor="mm", align="center")
        self._disp.display(img)

    def render_picker(self, labels: list[str], idx: int, art, playing_idx: int | None,
                      icons: dict[str, str]) -> None:
        """Playlist picker: the selected playlist's cover and name, knob to scroll."""
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        mid = W // 2
        d.text((mid, 16), "Choose music", font=self.f_sub, fill=SUBTEXT, anchor="mm")

        x0, y0 = (W - ART) // 2, 32
        if art is not None:
            img.paste(art, (x0, y0))
        else:
            d.rounded_rectangle((x0, y0, x0 + ART, y0 + ART), radius=14, fill=PANEL)
            d.text((mid, y0 + ART // 2), "♪", font=self.f_big, fill=SUBTEXT, anchor="mm")
        if idx == playing_idx:
            d.rounded_rectangle((x0 - 3, y0 - 3, x0 + ART + 3, y0 + ART + 3),
                                radius=8, outline=ACCENT, width=3)

        if len(labels) > 1:  # chevrons hint that the knob scrolls
            cy = y0 + ART // 2
            d.line((30, cy - 12, 20, cy, 30, cy + 12), fill=ICON, width=4)
            d.line((210, cy - 12, 220, cy, 210, cy + 12), fill=ICON, width=4)

        d.text((mid, 200), self._fit(d, labels[idx], self.f_title, 228),
               font=self.f_title, fill=TEXT, anchor="mm")

        n = len(labels)
        if n <= 9:  # position dots, between the two bottom icons
            gap = 14
            start = mid - gap * (n - 1) // 2
            for i in range(n):
                r = 4 if i == idx else 2
                cx = start + i * gap
                d.ellipse((cx - r, 222 - r, cx + r, 222 + r),
                          fill=TEXT if i == idx else SUBTEXT)
        else:
            d.text((mid, 222), f"{idx + 1} / {n}", font=self.f_sub, fill=SUBTEXT, anchor="mm")

        for button, action in icons.items():
            if button in ICON_POS:
                draw_icon(d, action, *ICON_POS[button], False)
        self._disp.display(img)

    def render_list(self, title: str, rows: list[tuple[str, bool]], idx: int,
                    icons: dict[str, str], empty: str = "") -> None:
        """Scrolling list (Bluetooth screen). rows: (label, ticked)."""
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        mid = W // 2
        draw_bt(d, 52, 17, 16, fill=SUBTEXT)
        d.text((mid + 6, 17), title, font=self.f_sub, fill=SUBTEXT, anchor="mm")

        if not rows:
            d.multiline_text((mid, 120), empty, font=self.f_sub, fill=TEXT,
                             anchor="mm", align="center", spacing=6)
        else:
            row_h, top, visible = 34, 38, 5
            first = max(0, min(idx - visible // 2, len(rows) - visible))
            for i in range(first, min(first + visible, len(rows))):
                label, ticked = rows[i]
                y = top + (i - first) * row_h
                if i == idx:
                    d.rounded_rectangle((14, y, 226, y + row_h - 4), radius=8,
                                        fill=PANEL, outline=ACCENT, width=2)
                colour = TEXT if i == idx else SUBTEXT
                d.text((26, y + (row_h - 4) // 2), self._fit(d, label, self.f_sub, 166),
                       font=self.f_sub, fill=colour, anchor="lm")
                if ticked:
                    cy = y + (row_h - 4) // 2
                    d.line((198, cy, 203, cy + 6, 214, cy - 7), fill=ACCENT, width=4, joint="curve")
            if first > 0:
                d.polygon([(mid - 6, 34), (mid + 6, 34), (mid, 29)], fill=SUBTEXT)
            if first + visible < len(rows):
                d.polygon([(mid - 6, 211), (mid + 6, 211), (mid, 216)], fill=SUBTEXT)

        for button, action in icons.items():
            if button in ICON_POS:
                draw_icon(d, action, *ICON_POS[button], False)
        self._disp.display(img)

    @staticmethod
    def _fit(d: ImageDraw.ImageDraw, text: str, font, width: int) -> str:
        if d.textlength(text, font=font) <= width:
            return text
        while text and d.textlength(text + "…", font=font) > width:
            text = text[:-1]
        return text.rstrip() + "…"

    def render(self, state: dict, info: TrackInfo | None, art, volume_overlay: int | None,
               max_volume: int, hint: str = "", icons: dict[str, str] | None = None,
               banner: str | None = None, bluetooth: bool = False,
               liked: bool = False) -> None:
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        mid = W // 2

        if not state.get("connected"):
            d.multiline_text((mid, 110), "Starting…", font=self.f_big, fill=TEXT, anchor="mm")
        elif not state.get("logged_in"):
            d.multiline_text((mid, 95), "Hello!", font=self.f_big, fill=TEXT, anchor="mm")
            d.multiline_text((mid, 150), "Pick this speaker\nin Spotify", font=self.f_sub,
                             fill=SUBTEXT, anchor="mm", align="center")
        elif info is None or state.get("status") == "idle":
            d.multiline_text((mid, 100), "Ready", font=self.f_big, fill=TEXT, anchor="mm")
            if hint:
                d.multiline_text((mid, 150), hint, font=self.f_sub, fill=SUBTEXT,
                                 anchor="mm", align="center")
        else:
            x0, y0 = (W - ART) // 2, 6
            if art is not None:
                img.paste(art, (x0, y0))
            else:
                d.rounded_rectangle((x0, y0, x0 + ART, y0 + ART), radius=14, fill=PANEL)
                d.text((mid, y0 + ART // 2), "♪", font=self.f_big, fill=SUBTEXT, anchor="mm")
            if liked:  # badge on the cover's bottom-right corner
                bx, by = x0 + ART - 16, y0 + ART - 16
                d.ellipse((bx - 15, by - 15, bx + 15, by + 15), fill=(0, 0, 0))
                draw_heart(d, bx, by - 1, 10)
            if state.get("status") == "paused":
                cx, cy = mid, y0 + ART // 2
                d.rounded_rectangle((cx - 30, cy - 30, cx + 30, cy + 30), radius=10, fill=(0, 0, 0))
                d.rectangle((cx - 15, cy - 18, cx - 5, cy + 18), fill=TEXT)
                d.rectangle((cx + 5, cy - 18, cx + 15, cy + 18), fill=TEXT)
            d.text((mid, 176), self._fit(d, info.name, self.f_title, 228),
                   font=self.f_title, fill=TEXT, anchor="mm")
            d.text((mid, 202), self._fit(d, info.artists, self.f_sub, 228),
                   font=self.f_sub, fill=SUBTEXT, anchor="mm")

        if icons and state.get("logged_in"):
            playing = state.get("status") == "playing"
            for button, action in icons.items():
                if button in ICON_POS:
                    draw_icon(d, action, *ICON_POS[button], playing)

        if bluetooth and volume_overlay is None and state.get("logged_in"):
            draw_bt(d, W // 2, 224, 14)  # playing through Bluetooth

        if volume_overlay is not None:
            x1, x2, y1, y2 = 30, 210, 216, 228  # clear of the B and Y icons
            d.rounded_rectangle((x1, y1, x2, y2), radius=6, fill=PANEL)
            filled = x1 + int((x2 - x1) * volume_overlay / 100)
            colour = WARN if volume_overlay >= max_volume else ACCENT
            if filled > x1 + 4:
                d.rounded_rectangle((x1, y1, filled, y2), radius=6, fill=colour)
            cap = x1 + int((x2 - x1) * max_volume / 100)
            d.line((cap, y1 - 3, cap, y2 + 3), fill=TEXT, width=2)

        if banner:
            d.rounded_rectangle((24, 78, 216, 162), radius=14, fill=(0, 0, 0),
                                outline=WARN, width=3)
            d.multiline_text((W // 2, 120), banner, font=self.f_sub, fill=TEXT,
                             anchor="mm", align="center", spacing=6)

        self._disp.display(img)
