"""Where presses end up. press(command) blocks until it's pressed and released; the engine calls
it from a worker thread, one press at a time. Design notes and past bugs: the core skill's
references/io.md."""

from __future__ import annotations

import faulthandler
import logging
import queue
import threading
import time
from pathlib import Path

from .config import PAD_BUTTONS, Config, KeyboardConfig, PyBoyConfig, command_spec

log = logging.getLogger(__name__)


class Backend:
    needs_main_thread = False  # True: run_main_loop(stop) owns the main thread (SDL needs it)
    on_frame = None  # set by __main__ to Overlay.set_frame / Overlay.add_audio when the
    on_audio = None  # backend has the game's picture and sound (PyBoy)

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def press(self, command: str) -> None:
        raise NotImplementedError

    def hold(self, buttons: dict[str, float], sticks: dict[str, tuple[float, float]]) -> None:
        """Hold exactly these inputs until the next call (skills steer with it)."""
        raise NotImplementedError(f"{type(self).__name__} can't hold inputs; skills for it use press")

    def memory(self, address: int) -> int:
        """One byte of the game's memory (skills and the planner read state with it)."""
        raise NotImplementedError(f"{type(self).__name__} can't read the game's memory")

    def poke(self, address: int, value: int) -> None:
        """Set one byte of the game's memory (Pokémon: its own options, fast text)."""
        raise NotImplementedError(f"{type(self).__name__} can't change the game's memory")

    def rom(self) -> bytes:
        """The cartridge, for data a game keeps there (Pokémon's map headers and layouts)."""
        raise NotImplementedError(f"{type(self).__name__} has no cartridge")

    def save_state(self, name: str) -> None:
        """!save <name>: keep the game as it is now, to start from it again later."""
        log.info("%s can't save the game", type(self).__name__)


class LogBackend(Backend):
    """--dry-run: only records presses and holds."""

    def __init__(self, delay: float = 0.0) -> None:
        self.delay, self.pressed, self.held = delay, [], []

    def hold(self, buttons: dict[str, float], sticks: dict[str, tuple[float, float]]) -> None:
        self.held.append((dict(buttons), dict(sticks)))

    def press(self, command: str) -> None:
        self.pressed.append(command)
        time.sleep(self.delay)


class KeyboardBackend(Backend):
    """Keys into a focused external emulator (mGBA), like the 2014 stream."""

    def __init__(self, cfg: KeyboardConfig) -> None:
        self.cfg = cfg

    def start(self) -> None:
        try:  # Windows: many emulators ignore virtual-key events, so DirectInput scan codes
            import pydirectinput  # type: ignore

            pydirectinput.PAUSE = 0
            self._down, self._up = pydirectinput.keyDown, pydirectinput.keyUp
        except ImportError:
            try:
                from pynput.keyboard import Controller, Key  # type: ignore
            except ImportError as exc:
                raise SystemExit('Keyboard backend needs pydirectinput or pynput: pip install -e ".[keyboard]"') from exc
            kb = Controller()
            key = lambda k: getattr(Key, k) if len(k) > 1 and hasattr(Key, k) else k  # noqa: E731
            self._down, self._up = (lambda k: kb.press(key(k))), (lambda k: kb.release(key(k)))

    def press(self, command: str) -> None:
        key = self.cfg.keys.get(command)
        if key is not None:
            self._down(key)
            time.sleep(self.cfg.hold_ms / 1000)
            self._up(key)
            time.sleep(self.cfg.gap_ms / 1000)


class GamepadBackend(Backend):
    """A virtual Xbox 360 controller (vgamepad + ViGEmBus) for [game.commands] games. Toggled
    buttons and stick positions stay held; a momentary command acts on top for `seconds`, so
    `left` steers while `drive` keeps the accelerator down."""

    GAP = 0.05  # seconds between commands

    def __init__(self, commands: dict[str, dict]) -> None:
        self.commands, self.pad = commands, None
        self.held: dict[str, float] = {}  # toggled buttons -> how far (below 1 only for triggers)
        self.sticks: dict[str, tuple[float, float]] = {}  # toggled stick positions

    def start(self) -> None:
        try:
            import vgamepad
        except ImportError as exc:
            raise SystemExit('Controller games need vgamepad: pip install -e ".[gamepad]" '
                             "(Windows; it also installs the ViGEmBus driver)") from exc
        self.xusb = {b: getattr(vgamepad.XUSB_BUTTON, "XUSB_GAMEPAD_" + x) for b, x in PAD_BUTTONS.items() if x}
        self.pad = vgamepad.VX360Gamepad()
        self._apply({}, {})
        log.info("Virtual Xbox controller connected. If the Xbox app was already open, quit it "
                 "completely (tray icon or Task Manager) and reopen it so Remote Play sees it.")

    def stop(self) -> None:
        if self.pad is not None:  # let go of everything when the bot exits
            self.pad.reset()
            self.pad.update()

    def press(self, command: str) -> None:
        spec = command_spec(self.commands, command)
        if spec is None:
            return
        buttons = {spec["button"]: float(spec.get("value", 1.0))} if "button" in spec else {}
        sticks = {spec["stick"]: (float(spec.get("x", 0)), float(spec.get("y", 0)))} if "stick" in spec else {}
        if spec.get("release"):
            self.held.clear()
            self.sticks.clear()
        elif spec.get("toggle"):
            if buttons.items() <= self.held.items() and sticks.items() <= self.sticks.items():  # repeated: off
                for name in buttons:
                    del self.held[name]
                for stick in sticks:
                    del self.sticks[stick]
            else:  # on; a new amount or direction on the same input replaces the old one
                self.held.update(buttons)
                self.sticks.update(sticks)
        else:  # momentary, on top of what's toggled
            self._apply({**self.held, **buttons}, {**self.sticks, **sticks})
            time.sleep(float(spec.get("seconds", 0.1)))
        self._apply(self.held, self.sticks)
        time.sleep(self.GAP)

    def hold(self, buttons: dict[str, float], sticks: dict[str, tuple[float, float]]) -> None:
        self.held, self.sticks = dict(buttons), dict(sticks)
        self._apply(self.held, self.sticks)

    def _apply(self, buttons: dict[str, float], sticks: dict[str, tuple[float, float]]) -> None:
        pad = self.pad
        for name, button in self.xusb.items():
            (pad.press_button if buttons.get(name) else pad.release_button)(button=button)
        pad.left_trigger_float(value_float=buttons.get("LT", 0.0))
        pad.right_trigger_float(value_float=buttons.get("RT", 0.0))
        pad.left_joystick_float(*sticks.get("left", (0.0, 0.0)))
        pad.right_joystick_float(*sticks.get("right", (0.0, 0.0)))
        pad.update()


class PyBoyBackend(Backend):
    """Runs the ROM in PyBoy on the main thread. press() queues a (command, done) job, and the
    loop holds the button for exact frames."""

    needs_main_thread = True

    def __init__(self, cfg: PyBoyConfig, hold_frames: int = 2, release_frames: int = 2) -> None:
        self.cfg = cfg
        self.hold_frames = max(1, hold_frames)  # not `hold`: that's Backend.hold()
        self.total = self.hold_frames + max(0, release_frames)
        self._jobs: queue.Queue[tuple[str, threading.Event]] = queue.Queue()
        self._saves: queue.Queue[str] = queue.Queue()  # !save names, written between frames
        self._running = threading.Event()
        self._pyboy = None
        self._rom: bytes | None = None
        self._held: set[str] = set()  # buttons a skill holds down (walking a straight stretch)
        self.frames = 0  # frames run: skills wait in game time with it (Game.wait)
        self.speed = cfg.speed  # emulation speed, 0 = as fast as it goes

    def hold(self, buttons: dict[str, float], sticks: dict[str, tuple[float, float]]) -> None:
        self._held = {b for b, amount in buttons.items() if amount}  # applied on the next frame

    def memory(self, address: int) -> int:
        if self._pyboy is None:
            raise NotImplementedError("the emulator isn't running")
        return self._pyboy.memory[address]

    def poke(self, address: int, value: int) -> None:
        if self._pyboy is None:
            raise NotImplementedError("the emulator isn't running")
        self._pyboy.memory[address] = value

    def rom(self) -> bytes:
        if self._rom is None:
            self._rom = Path(self.cfg.rom).read_bytes()
        return self._rom

    def save_state(self, name: str) -> None:
        self._saves.put(name)

    def press(self, command: str) -> None:
        if not self._running.wait(timeout=30):
            log.warning("Emulator not running; dropped %s", command)
            return
        done = threading.Event()
        self._jobs.put((command, done))
        done.wait(timeout=10)

    def _save(self, pyboy, path: Path | None = None) -> None:
        path = path or Path(self.cfg.state_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "wb") as fh:
            pyboy.save_state(fh)
        tmp.replace(path)  # atomic: a crash mid-save keeps the last good state
        log.info("Saved emulator state to %s", path)

    def _open(self):
        try:
            from pyboy import PyBoy
        except ImportError as exc:
            raise SystemExit('PyBoy is not installed: pip install -e ".[pyboy]"') from exc
        rom = Path(self.cfg.rom)
        if not rom.is_file():
            raise SystemExit(f"ROM not found at {rom}. Put your own ROM there or set [backend.pyboy].rom.")
        # no_input: only chat plays. sound_volume only scales the window's own playback, so
        # muting it keeps the overlay's sound and stops Desktop Audio doubling it.
        pyboy = PyBoy(str(rom), window=self.cfg.window, scale=self.cfg.scale,
                      no_input=not self.cfg.window_keyboard, sound_volume=0 if self.on_audio else 100)
        pyboy.set_emulation_speed(self.cfg.speed)  # 1: real time
        state = Path(self.cfg.state_file)
        if state.is_file():
            with open(state, "rb") as fh:
                pyboy.load_state(fh)
            log.info("Loaded emulator state from %s", state)
        return pyboy

    def _publish(self, pyboy) -> None:
        """This frame's picture and sound to the overlay."""
        if self.on_frame is not None:
            screen = pyboy.screen.ndarray  # a live (144, 160, 4) RGBA view: tobytes() copies it
            self.on_frame(screen.shape[1], screen.shape[0], screen.tobytes())
        if self.on_audio is not None:
            sound = pyboy.sound  # this frame's samples, interleaved stereo int8
            self.on_audio(sound.sample_rate, bytes(sound.raw_buffer[: sound.raw_buffer_head]))

    def run_main_loop(self, stop: threading.Event) -> None:
        pyboy = self._pyboy = self._open()
        pump = _window_pump() if self.cfg.window == "SDL2" and not self.cfg.window_keyboard else None
        saves = Path(self.cfg.state_file).parent
        saves.mkdir(parents=True, exist_ok=True)
        hang_report = open(saves / "hang-report.txt", "w")  # every thread's stack after a 10 s stall
        autosave = self.cfg.autosave_minutes * 60
        next_save = time.monotonic() + autosave
        job, frame, ticks, down = None, 0, 0, set()  # frame: frames since the job's button went down
        self._running.set()
        log.info("Game is running. Close the game window or press Ctrl+C to save and quit.")
        try:
            while not stop.is_set():
                if job is None and not self._jobs.empty():
                    job, frame = self._jobs.get_nowait(), 0
                    pyboy.button_press(job[0])
                held = self._held
                for button in held - down:
                    pyboy.button_press(button)
                for button in down - held:
                    pyboy.button_release(button)
                down = set(held)
                if not pyboy.tick() or (pump and pump()):
                    break  # window closed, or Ctrl+C
                ticks += 1
                self.frames = ticks
                if self.speed == 1 or ticks % 4 == 0:  # faster than real time, every frame is wasted work
                    self._publish(pyboy)
                if job is not None:
                    frame += 1
                    if frame == self.hold_frames:
                        pyboy.button_release(job[0])
                    if frame >= self.total:
                        job[1].set()
                        job = None
                while not self._saves.empty():  # !save: start from here later with [backend.pyboy] state_file
                    name = "".join(c for c in self._saves.get_nowait() if c.isalnum() or c in "-_") or "saved"
                    self._save(pyboy, saves / f"{name}.state")
                if ticks % 60 == 0:  # once a second
                    faulthandler.dump_traceback_later(10, file=hang_report)
                    if autosave > 0 and time.monotonic() >= next_save:
                        self._save(pyboy)
                        next_save = time.monotonic() + autosave
        finally:
            faulthandler.cancel_dump_traceback_later()
            hang_report.close()
            self._running.clear()
            stop.set()
            if job is not None:
                job[1].set()
            while not self._jobs.empty():
                self._jobs.get_nowait()[1].set()
            self._save(pyboy)
            self._pyboy = None
            pyboy.stop()


def _window_pump():
    """Reads and drops the SDL window's events, True on quit (close button, Ctrl+C): no_input
    stops PyBoy reading them, and an unread window goes "Not Responding"."""
    try:
        import sdl2.ext  # PySDL2, installed with PyBoy
    except ImportError:
        return None
    return lambda: any(e.type == sdl2.SDL_QUIT for e in sdl2.ext.get_events())


def make_backend(cfg: Config) -> Backend:
    b = cfg.backend
    if b.type == "pyboy":
        return PyBoyBackend(b.pyboy, b.hold_frames, b.release_frames)
    if b.type == "keyboard":
        return KeyboardBackend(b.keyboard)
    return GamepadBackend(cfg.game.commands) if b.type == "gamepad" else LogBackend()
