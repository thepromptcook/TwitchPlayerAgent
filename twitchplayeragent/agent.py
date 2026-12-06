"""Skills for AI mode, and the picture of the game that they and the planner see.

The planner (llm.py) picks steps every few seconds: commands, or skills from the game's skills file
([game].skills, e.g. games/gta6.py). A skill is a plain function that plays on its own, at frame
rate, until it returns, its time is up, or the planner picks something else:

    from twitchplayeragent.agent import skill

    @skill("drive along the GPS route until it ends", seconds=20)
    def drive_route(game):
        while True:
            frame = game.frame()                      # the latest picture, or None
            game.hold(buttons={"RT": 1.0}, sticks={"left": (0.3, 0.0)})
            game.tick()                               # next frame; raises Stop when it must end

A skill written run(game, target) aims at something: its steps read "talk_to Professor Oak". A skills
file (or package: a folder with __init__.py, e.g. games/pokemon_red/) may also define, each optional:
- state(game) -> str: what the planner reads about the game with each decision;
- options(game) -> list[str]: the steps that make sense now (default: every command and skill);
- objective(game) -> str: what to do next when the streamer set no !goal (e.g. the story);
- milestone(game) -> str: the bigger goal that step is part of, for [ai] guidance = "goals";
- suggest(game) -> list[str]: the steps that do the objective, offered first with guidance "steps";
- look(game) -> str: more detail for the streamer's !look (e.g. a map of the walls).
- progress(game) -> int: how far the game has come by its own record (Pokémon: event flags set),
  which tools/checkpoints.py reports and self-play ranks runs by.
See references/ai.md in the core skill.
"""

from __future__ import annotations

import importlib.util
import inspect
import logging
import struct
import sys
import threading
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)


class Stop(Exception):
    """Raised inside a skill when it must end; the message says why, for the planner."""


@dataclass(frozen=True)
class Frame:
    """One picture of the game, 4 bytes a pixel in `order`: "RGBA" from PyBoy, "BGRA" from a window."""

    width: int
    height: int
    data: bytes
    order: str = "RGBA"

    def rgb(self, x: int, y: int) -> tuple[int, int, int]:
        i = (y * self.width + x) * 4
        r, g, b = self.data[i], self.data[i + 1], self.data[i + 2]
        return (r, g, b) if self.order == "RGBA" else (b, g, r)

    def png(self, width: int = 1024) -> bytes:
        """The picture as a PNG at most `width` wide, scaled by whole steps so pixel art stays sharp
        (a 1920 px window comes out 960 px, a 160 px Game Boy screen 640 px)."""
        down = -(-self.width // width)
        up = min(4, width // self.width) if down == 1 else 1
        (r, b), step, rows = (0, 2) if self.order == "RGBA" else (2, 0), 4 * down, []
        for y in range(0, self.height, down):
            row = self.data[y * self.width * 4:(y + 1) * self.width * 4]
            channels = (row[r::step], row[1::step], row[b::step])
            line = bytearray(3 * len(channels[0]) * up)
            for i, channel in enumerate(channels):
                for j in range(up):
                    line[3 * j + i::3 * up] = channel
            rows += [b"\x00" + bytes(line)] * up

        def chunk(tag: bytes, payload: bytes) -> bytes:
            return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload))

        size = struct.pack(">IIBBBBB", len(line) // 3, len(rows), 8, 2, 0, 0, 0)  # 8-bit RGB
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", size) + chunk(b"IDAT", zlib.compress(b"".join(rows), 6))
                + chunk(b"IEND", b""))


class Screen:
    """The latest picture of the game: pushed by the backend every frame (PyBoy), or pulled from a
    window when asked for (`grab`, e.g. WindowCapture for Xbox Remote Play)."""

    def __init__(self, grab: Callable[[], Frame | None] | None = None) -> None:
        self.frame: Frame | None = None
        self._grab = grab

    def set(self, width: int, height: int, data: bytes) -> None:  # a Backend.on_frame
        self.frame = Frame(width, height, data)

    def get(self) -> Frame | None:
        if self._grab is not None:
            self.frame = self._grab() or self.frame
        return self.frame


class WindowCapture:
    """Pictures of a window on this PC (Windows, mss): the biggest visible one whose title contains
    `title`, e.g. the Xbox app. It must be on screen, not minimized."""

    def __init__(self, title: str) -> None:
        self.title, self._local, self._warned = title.lower(), threading.local(), ""
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()  # real pixels, so the box matches the window

    def grab(self) -> Frame | None:
        try:
            import mss  # one per thread: mss handles aren't shared between threads
        except ImportError:
            return self._warn('AI mode can\'t see the game: pip install -e ".[gamepad]" (it adds mss)')
        if sys.platform != "win32":
            return self._warn("window capture works on Windows only; AI mode plays without a picture")
        box = _window_box(self.title)
        if box is None:
            return self._warn(f"no visible window titled like {self.title!r} to capture")
        sct = getattr(self._local, "sct", None)
        if sct is None:
            sct = self._local.sct = mss.mss()
        shot = sct.grab(box)
        self._warned = ""
        return Frame(shot.width, shot.height, bytes(shot.bgra), "BGRA")

    def _warn(self, problem: str) -> None:
        if problem != self._warned:  # once per problem, not every frame
            log.warning("Capture: %s", problem)
            self._warned = problem
        return None


def _window_box(title: str) -> dict | None:
    """The screen box of the biggest visible window whose title contains `title` (Windows)."""
    import ctypes
    from ctypes import wintypes

    user32, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            text = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, text, n + 1)
            rect, corner = wintypes.RECT(), wintypes.POINT(0, 0)
            if title in text.value.lower() and user32.GetClientRect(hwnd, ctypes.byref(rect)):
                user32.ClientToScreen(hwnd, ctypes.byref(corner))  # the game area, without the title bar
                found.append({"left": corner.x, "top": corner.y, "width": rect.right, "height": rect.bottom})
        return True

    user32.EnumWindows(visit, 0)
    return max(found, key=lambda box: box["width"] * box["height"], default=None)


class Game:
    """What a skill sees and does. Every wait checks whether the skill must end, and raises Stop."""

    def __init__(self, backend, screen: Screen, stop: threading.Event, seconds: float, fps: float = 15) -> None:
        self.backend, self.screen, self.fps, self._stop = backend, screen, fps, stop
        self._deadline = time.monotonic() + seconds
        self._next = time.monotonic()

    def frame(self) -> Frame | None:
        return self.screen.get()

    def press(self, *commands: str) -> None:
        """Commands in the game's chat words (`a`, `rt30%`, `holdlsup`), one after another."""
        for command in commands:
            self._check()
            self.backend.press(command)

    def hold(self, buttons: dict[str, float] | None = None, sticks: dict[str, tuple[float, float]] | None = None) -> None:
        """Hold exactly these inputs until the next hold, e.g. buttons={"RT": 0.8}, sticks={"left":
        (x, y)}; nothing releases everything. Controller games only."""
        self.backend.hold(buttons or {}, sticks or {})

    def memory(self, address: int) -> int:
        """A byte of the game's memory (PyBoy only)."""
        return self.backend.memory(address)

    def poke(self, address: int, value: int) -> None:
        """Set a byte of the game's memory (PyBoy only)."""
        self.backend.poke(address, value)

    @property
    def rom(self) -> bytes:
        """The cartridge (PyBoy only): data the game keeps there, like map headers and layouts."""
        return self.backend.rom()

    def wait(self, seconds: float) -> None:
        """Waits `seconds` of game time: emulator frames where the backend counts them (PyBoy), so
        a faster emulator waits less, else the clock. Never longer than twice the time, plus a bit."""
        until = None if getattr(self.backend, "frames", None) is None else self.backend.frames + round(60 * seconds)
        end = time.monotonic() + (seconds if until is None else 2 * seconds + 0.5)
        while True:
            self._check()
            left = end - time.monotonic()
            if left <= 0 or until is not None and self.backend.frames >= until:
                return
            time.sleep(min(0.05 if until is None else 0.005, left))

    def tick(self) -> None:
        """Wait for the next frame, `fps` times a second."""
        self._next = max(self._next + 1 / self.fps, time.monotonic())
        self.wait(self._next - time.monotonic())

    def _check(self) -> None:
        if self._stop.is_set():
            raise Stop("stopped: the planner moved on")
        if time.monotonic() > self._deadline:
            raise Stop("time up")


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    run: Callable[..., str | None]
    seconds: float = 20.0

    @property
    def takes_target(self) -> bool:
        return len(inspect.signature(self.run).parameters) > 1


def skill(description: str, seconds: float = 20.0):
    """Marks a function in a skills file as a skill the planner may pick, with what it does (the
    planner reads this) and how long it may run at most."""

    def mark(run):
        run.skill = Skill(run.__name__, description, run, seconds)
        return run

    return mark


def load_skills(path: str):
    """The skills in a skills file or package, and the module itself (for its optional hooks)."""
    if not path:
        return {}, None
    where = Path(path)
    file = where / "__init__.py" if where.is_dir() else where
    if not file.is_file():
        raise SystemExit(f"Skills not found: {path} (set [game].skills, or \"\" for none)")
    name = f"skills_{where.stem}"
    spec = importlib.util.spec_from_file_location(
        name, file, submodule_search_locations=[str(where)] if where.is_dir() else None)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # a package's relative imports look it up there
    spec.loader.exec_module(module)
    found = [getattr(v, "skill", None) for v in vars(module).values()]
    return {s.name: s for s in found if isinstance(s, Skill)}, module


def run_skill(chosen: Skill, game: Game, target: str = "") -> str:
    """Runs a skill to its end and says how it ended. Always lets go of the controller after."""
    try:
        return (chosen.run(game, target) if chosen.takes_target else chosen.run(game)) or "done"
    except Stop as stop:
        return str(stop)
    except Exception as exc:  # a broken skill mustn't stop the stream
        log.exception("Skill %s failed", chosen.name)
        return f"failed: {exc}"
    finally:
        try:
            game.hold()
        except NotImplementedError:  # a backend that can't hold had nothing held
            pass
        except Exception:  # letting go must never stop the engine
            log.exception("Couldn't let go of the controller after %s", chosen.name)
