"""Hardware smoke test: screen, four buttons and the rotary encoder.

Stop the UI service first:  systemctl --user stop kidplayer-ui
Run:                        ~/kidplayer-venv/bin/python tools/hwtest.py
"""

from signal import pause

from gpiozero import Button, RotaryEncoder
from PIL import Image, ImageDraw
from st7789 import ST7789

disp = ST7789(port=0, cs=1, dc="GPIO9", backlight="GPIO13", rotation=90,
              spi_speed_hz=80_000_000)


def show(text):
    print(text)
    img = Image.new("RGB", (240, 240), (20, 40, 90))
    ImageDraw.Draw(img).text((20, 110), text, fill="white", font_size=28)
    disp.display(img)


show("Hello!")
devices = []  # keep references, or gpiozero closes the pins
for name, pin in {"A": 5, "B": 6, "X": 16, "Y": 24}.items():
    b = Button(pin)
    b.when_pressed = lambda n=name: show(f"Button {n}")
    devices.append(b)

enc = RotaryEncoder(17, 27, max_steps=0)
enc.when_rotated = lambda: show(f"Knob {enc.steps}")
sw = Button(22)
sw.when_pressed = lambda: show("Knob press")
devices += [enc, sw]

pause()
