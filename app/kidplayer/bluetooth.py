"""Bluetooth audio: pairing via bluetoothctl, output switching via PipeWire.

Everything here shells out (bluetoothctl, pw-dump, wpctl) rather than talking
D-Bus directly: those tools are what we tested by hand, and they keep this small.
"""

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger(__name__)

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|[\x01\x02\r]")
MAC = r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}"


@dataclass
class Device:
    mac: str
    name: str
    connected: bool = False


async def _run(*args: str, timeout: float = 20, merge_stderr: bool = True) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT if merge_stderr else asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, ""
    return proc.returncode, _ANSI.sub("", out.decode(errors="replace"))


async def btctl(*args: str, timeout: float = 20) -> str:
    _, out = await _run("bluetoothctl", *args, timeout=timeout)
    return _ANSI.sub("", out)


def _placeholder(mac: str, name: str) -> bool:
    """bluetoothctl shows nameless devices as their address with dashes."""
    return not name or name.replace("-", ":").upper() == mac


def _is_audio(info: str) -> bool | None:
    """True/False from `bluetoothctl info`, None if it can't tell yet."""
    if "UUID: Audio Sink" in info or re.search(r"Icon: audio", info):
        return True
    if re.search(r"Icon: \S+", info):
        return False  # phone, computer, input-...
    return None


async def paired() -> list[Device]:
    out = await btctl("devices", "Paired")
    devices = []
    for m in re.finditer(rf"^Device ({MAC}) (.+)$", out, re.M):
        mac, name = m.group(1), m.group(2).strip()
        info = await btctl("info", mac)
        devices.append(Device(mac, name, "Connected: yes" in info))
    return devices


async def connect(mac: str) -> bool:
    out = await btctl("connect", mac, timeout=25)
    return "Connection successful" in out


async def disconnect(mac: str) -> None:
    await btctl("disconnect", mac)


async def remove(mac: str) -> None:
    await btctl("remove", mac)


async def pair_and_connect(mac: str) -> bool:
    out = await btctl("pair", mac, timeout=35)
    if "Pairing successful" not in out and "AlreadyExists" not in out:
        log.warning("pairing %s failed: %s", mac, out.strip()[-200:])
        return False
    await btctl("trust", mac)
    return await connect(mac)


class Scanner:
    """Runs `bluetoothctl --timeout N scan bredr` and collects audio devices.

    Pairing has to happen while this is running: bluetoothctl forgets devices it
    found shortly after the scan stops. Discovery stops when the process exits.
    """

    def __init__(self, on_change: Callable[[], None], exclude: set[str]):
        self.on_change = on_change
        self.exclude = exclude          # already-paired addresses
        self.found: list[Device] = []
        self.running = False
        self._names: dict[str, str] = {}
        self._audio: dict[str, bool | None] = {}
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None

    def start(self, secs: int = 45) -> None:
        self.stop()
        self.found, self._names, self._audio = [], {}, {}
        self.running = True
        self._task = asyncio.create_task(self._run(secs))

    def stop(self) -> None:
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
        self.running = False

    async def _run(self, secs: int) -> None:
        try:
            self._proc = await asyncio.create_subprocess_exec(
                "bluetoothctl", "--timeout", str(secs), "scan", "bredr",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            assert self._proc.stdout
            async for raw in self._proc.stdout:
                self._line(_ANSI.sub("", raw.decode(errors="replace")).strip())
            await self._proc.wait()
        except OSError as e:
            log.warning("bluetooth scan failed: %s", e)
        self.running = False
        self.on_change()

    def _line(self, line: str) -> None:
        m = re.search(rf"\[NEW\] Device ({MAC}) (.+)$", line) or \
            re.search(rf"\[CHG\] Device ({MAC}) (?:Name|Alias): (.+)$", line)
        if not m:
            return
        mac, name = m.group(1), m.group(2).strip()
        if mac in self.exclude or _placeholder(mac, name):
            return
        self._names[mac] = name
        if mac not in self._audio:
            self._audio[mac] = None
            asyncio.create_task(self._classify(mac))
        self._publish()

    async def _classify(self, mac: str) -> None:
        # Class/icon can arrive a moment after the name: look twice.
        for delay in (0.5, 3):
            await asyncio.sleep(delay)
            kind = _is_audio(await btctl("info", mac, timeout=5))
            if kind is not None:
                self._audio[mac] = kind
                break
        self._publish()

    def _publish(self) -> None:
        # Unknown kinds stay listed: better to show a speaker we couldn't classify.
        self.found = [Device(mac, name) for mac, name in self._names.items()
                      if self._audio.get(mac) is not False]
        self.on_change()


# -- PipeWire outputs ---------------------------------------------------------------

@dataclass
class Sink:
    id: int
    name: str           # node.name, e.g. bluez_output.89_D5_CD_AF_AB_C3.1
    description: str

    @property
    def bluetooth(self) -> bool:
        return self.name.startswith("bluez_output.")


async def sinks() -> tuple[list[Sink], str | None]:
    """All audio outputs, and the node.name of the current default output."""
    rc, out = await _run("pw-dump", timeout=10, merge_stderr=False)
    if rc != 0:
        return [], None
    try:
        objects = json.loads(out)
    except ValueError:
        return [], None
    found, default = [], None
    for obj in objects:
        if obj.get("type") == "PipeWire:Interface:Node":
            props = (obj.get("info") or {}).get("props") or {}
            if props.get("media.class") == "Audio/Sink":
                found.append(Sink(obj["id"], props.get("node.name", ""),
                                  props.get("node.description", "")))
        elif obj.get("type") == "PipeWire:Interface:Metadata" and \
                (obj.get("props") or {}).get("metadata.name") == "default":
            for entry in obj.get("metadata") or []:
                if entry.get("key") == "default.audio.sink":
                    value = entry.get("value")
                    default = value.get("name") if isinstance(value, dict) else None
    return found, default


async def use_sink(sink: Sink, volume: float | None = None) -> None:
    await _run("wpctl", "set-default", str(sink.id), timeout=5)
    if volume is not None:
        await _run("wpctl", "set-volume", str(sink.id), f"{volume:g}", timeout=5)
