"""TOML config -> dataclasses. What every field does, with its default, is in config.example.toml
(tests/test_docs.py keeps the two equal); [game.commands] fields are at the top of games/gta6.toml."""

from __future__ import annotations

import math
import re
import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

from .commands import ALL_BUTTONS, AMOUNT


@dataclass
class TwitchConfig:
    channel: str = ""


@dataclass
class GameConfig:
    name: str = "Pokemon Red"
    buttons: list[str] = field(default_factory=lambda: ["a", "b", "up", "down", "left", "right", "start"])
    ai_notes: str = (
        "Original Game Boy game. Each press is one tap: a tap of a direction only turns the player "
        "if they face another way, otherwise moves one tile, so to walk, use the walk skills (each "
        "walks one tile, turning first; \"walk up 5\" is walk_up five times, \"all the way left\" is "
        "walk_left until it's blocked). When the goal or chat names someone or something to reach, "
        "or a door or stairs, use go_to with that target from the status: it finds the way and faces "
        "them, then A talks to them. A direction alone is never a go_to. A moves on through text and confirms "
        "menu choices, B cancels or goes back, and start opens the menu. To get out of a building "
        "(a house, a lab, a Pokémon Center), use leave_building, which finds the way out by itself "
        "from anywhere inside. Chat may say things like \"walk into the tall grass\", \"use "
        "thunderbolt\" or \"run away\"."
    )
    commands: dict[str, dict] = field(default_factory=dict)
    skills: str = "games/pokemon_red.py"
    capture: str = ""


@dataclass
class AnarchyConfig:
    max_queue: int = 100


@dataclass
class DemocracyConfig:
    window_seconds: float = 20.0


@dataclass
class MeterConfig:
    to_democracy: float = 0.80
    to_anarchy: float = 0.50
    vote_lifetime: float = 60.0
    min_votes: int = 5
    start_mode: str = "anarchy"


@dataclass
class AIConfig:
    enabled: bool = False
    provider: str = "claude"
    model: str = ""
    effort: str = "low"
    ollama_url: str = "http://localhost:11434"
    window_seconds: float = 10.0
    max_presses: int = 9
    screenshots: bool = True


@dataclass
class PyBoyConfig:
    rom: str = "roms/pokemon_red.gb"
    state_file: str = "saves/pokemon_red.state"
    autosave_minutes: float = 5.0
    window: str = "SDL2"
    scale: int = 4
    window_keyboard: bool = False


@dataclass
class KeyboardConfig:
    keys: dict[str, str] = field(default_factory=lambda: {
        "a": "x", "b": "z", "start": "enter", "select": "backspace",
        "up": "up", "down": "down", "left": "left", "right": "right"})
    hold_ms: int = 50
    gap_ms: int = 50


@dataclass
class BackendConfig:
    type: str = "pyboy"
    hold_frames: int = 2
    release_frames: int = 2
    pyboy: PyBoyConfig = field(default_factory=PyBoyConfig)
    keyboard: KeyboardConfig = field(default_factory=KeyboardConfig)


@dataclass
class OverlayConfig:
    enabled: bool = True
    port: int = 8080
    max_lines: int = 20
    audio: bool = True
    ticker: str = ""
    ticker_file: str = "saves/ticker.txt"


# Buttons a [game.commands] entry can use -> vgamepad's XUSB_GAMEPAD_<name> ("": LT/RT, the triggers;
# MENU and VIEW are the 360 pad's START and BACK; UP DOWN LEFT RIGHT are the D-pad)
PAD_BUTTONS = {"A": "A", "B": "B", "X": "X", "Y": "Y", "LB": "LEFT_SHOULDER", "RB": "RIGHT_SHOULDER",
               "LT": "", "RT": "", "LS": "LEFT_THUMB", "RS": "RIGHT_THUMB", "MENU": "START", "VIEW": "BACK",
               "UP": "DPAD_UP", "DOWN": "DPAD_DOWN", "LEFT": "DPAD_LEFT", "RIGHT": "DPAD_RIGHT"}
COMMAND_FIELDS = {"button", "stick", "x", "y", "seconds", "toggle", "release", "analog", "description"}


def _require(rules: list[tuple[Any, str]], prefix: str = "") -> None:
    for ok, problem in rules:
        if not ok:
            raise ValueError(prefix + problem)


def check_command(name: str, spec: Any) -> None:
    """One [game.commands] entry."""
    if not isinstance(spec, dict):
        raise ValueError(f"command {name!r}: write it as a table, e.g. {{ button = \"A\" }}")
    _require([
        (re.fullmatch(r"[a-z]+", name) and name not in ("wait", "anarchy", "democracy"),
         "use lowercase letters only, not wait, anarchy or democracy"),
        (set(spec) <= COMMAND_FIELDS, f"unknown fields {sorted(set(spec) - COMMAND_FIELDS)}"),
        (spec.get("button", "A") in PAD_BUTTONS, f"button must be one of {list(PAD_BUTTONS)}"),
        (spec.get("stick", "left") in ("left", "right"), "stick must be 'left' or 'right'"),
        (all(-1 <= float(spec.get(k, 0)) <= 1 for k in "xy"), "x and y must be between -1 and 1"),
        (float(spec.get("seconds", 0.1)) > 0, "seconds must be positive"),
        (spec.get("release") or "button" in spec or "stick" in spec, "needs a button, a stick, or release = true"),
        (not spec.get("analog") or ("stick" in spec and not {"button", "x", "y"} & set(spec))
         or (spec.get("button") in ("LT", "RT") and "stick" not in spec),
         "analog = true needs an LT or RT button, or a stick without x and y"),
    ], f"command {name!r}: ")


def controller_inputs() -> dict[str, dict]:
    """The commands every controller game gets, the owner's rule: each input named after itself (a,
    rt, lsclick, menu, the D-pad's up, lsup...), the triggers with amounts (rt30%), the sticks at an
    angle (ls45at30%), and hold<name> of each. A game's [game.commands] override them by name."""
    layer = {{"LS": "lsclick", "RS": "rsclick"}.get(b, b.lower()): {"button": b} for b in PAD_BUTTONS}
    layer["lt"]["analog"] = layer["rt"]["analog"] = True
    for side, seconds in (("left", 0.6), ("right", 0.3)):
        layer[f"{side[0]}s"] = {"stick": side, "analog": True, "seconds": seconds,
                                "description": f"the {side} stick toward an angle, chat only: {side[0]}s45at30%"}
        for name, (x, y) in {"up": (0, 1), "down": (0, -1), "left": (-1, 0), "right": (1, 0)}.items():
            layer[f"{side[0]}s{name}"] = {"stick": side, "x": x, "y": y, "seconds": seconds}
    holds = {f"hold{n}": {k: v for k, v in s.items() if k not in ("seconds", "description")} | {"toggle": True}
             for n, s in layer.items()}
    return layer | holds


def command_spec(commands: dict[str, dict], command: str) -> dict | None:
    """The [game.commands] entry a parsed command presses, with its amounts applied: "rt30%" is RT
    at 30 %, "ls45at30%" the left stick toward 45 degrees (clockwise from up), 30 % of the way."""
    if command in commands:
        return commands[command]
    m = AMOUNT.fullmatch(command)
    spec = commands.get(m.group(1), {}) if m else {}
    if not spec.get("analog"):
        return None
    number = int(m.group(2))
    if "button" in spec:  # a trigger: how far
        return {**spec, "value": number / 100}
    amount, angle = int(m.group(4) or 100) / 100, math.radians(number)
    return {**spec, "x": round(amount * math.sin(angle), 3), "y": round(amount * math.cos(angle), 3)}


def describe_command(spec: dict) -> str:
    """What a command does on the controller, for the log: "A for 0.1s", "D-pad up for 0.1s",
    "left stick left for 0.6s", "right stick 45° 30% on/off", "RT 30% for 0.1s"."""
    if spec.get("release"):
        return "let go of everything"
    parts = []
    if "button" in spec:
        b = spec["button"]
        names = {"LS": "left stick click", "RS": "right stick click", "UP": "D-pad up", "DOWN": "D-pad down",
                 "LEFT": "D-pad left", "RIGHT": "D-pad right"}
        value = float(spec.get("value", 1))
        parts.append(names.get(b, b) + ("" if value >= 1 else f" {value:.0%}"))
    if "stick" in spec:
        x, y = float(spec.get("x", 0)), float(spec.get("y", 0))
        degrees, amount = round(math.degrees(math.atan2(x, y))) % 360, math.hypot(x, y)
        direction = {0: "up", 90: "right", 180: "down", 270: "left"}.get(degrees, f"{degrees}°")
        push = "centered" if amount < 0.005 else direction + ("" if amount > 0.995 else f" {amount:.0%}")
        parts.append(f"{spec['stick']} stick {push}")
    how = "on/off" if spec.get("toggle") else f"for {float(spec.get('seconds', 0.1)):g}s"
    return f"{' + '.join(parts)} {how}"


@dataclass
class Config:
    twitch: TwitchConfig = field(default_factory=TwitchConfig)
    game: GameConfig = field(default_factory=GameConfig)
    anarchy: AnarchyConfig = field(default_factory=AnarchyConfig)
    democracy: DemocracyConfig = field(default_factory=DemocracyConfig)
    meter: MeterConfig = field(default_factory=MeterConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    backend: BackendConfig = field(default_factory=BackendConfig)
    overlay: OverlayConfig = field(default_factory=OverlayConfig)

    @property
    def allowed_commands(self) -> frozenset[str]:
        """Chat words that press something as typed: the [game.commands] names (bar analog sticks,
        which need a direction), else [game].buttons."""
        if self.game.commands:
            return frozenset(self.game.commands) - self.analog("stick")
        return frozenset(b.lower() for b in self.game.buttons)

    def analog(self, part: str) -> frozenset[str]:
        """Commands with analog = true on a "button" (a trigger: rt30%) or a "stick" (ls45at30%)."""
        return frozenset(n for n, s in self.game.commands.items() if s.get("analog") and part in s)

    def validate(self) -> None:
        game, backend, meter, ai = self.game, self.backend.type, self.meter, self.ai
        for name, spec in game.commands.items():
            check_command(name, spec)
        bad_buttons = sorted(set(self.allowed_commands) - set(ALL_BUTTONS))
        _require([
            (backend in ("pyboy", "keyboard", "gamepad", "log"),
             "[backend].type must be 'pyboy', 'keyboard', 'gamepad' or 'log'"),
            (not game.commands or backend in ("gamepad", "log"), "[game.commands] need [backend].type = 'gamepad'"),
            (game.commands or backend != "gamepad", "[backend].type 'gamepad' needs a [game.commands] table"),
            (game.commands or not bad_buttons, f"unknown buttons in [game].buttons: {bad_buttons}"),
            (meter.start_mode in ("anarchy", "democracy"), "[meter].start_mode must be 'anarchy' or 'democracy'"),
            (0 < meter.to_democracy <= 1 and 0 < meter.to_anarchy <= 1, "[meter] thresholds must be between 0 and 1"),
            (ai.provider in ("claude", "ollama"), "[ai].provider must be 'claude' or 'ollama'"),
            (ai.window_seconds > 0 and ai.max_presses >= 1, "[ai] window_seconds and max_presses must be positive"),
        ])


def load_config(paths: str | Path | list | None = None) -> Config:
    """TOML files merged in order, later winning: [config.toml, games/gta6.toml] keeps your channel
    and overlay but plays GTA VI. A [game.commands] table is replaced whole, never mixed."""
    paths = [paths] if isinstance(paths, (str, Path)) else list(paths or [])
    data: dict[str, Any] = {}
    for path in paths:
        try:
            text = Path(path).read_text(encoding="utf-8")
            _merge(data, tomllib.loads(text))
        except OSError as exc:
            raise SystemExit(f"Can't read the config file {path}: {exc.strerror}") from None
        except tomllib.TOMLDecodeError as exc:
            raise SystemExit(_explain_toml_error(path, text, exc)) from None
    try:
        cfg = _build(Config, data)
        cfg.validate()
        if cfg.game.commands:  # a controller game: every input by its own name, then the game's commands
            cfg.game.commands = controller_inputs() | cfg.game.commands
    except (TypeError, ValueError) as exc:
        raise SystemExit(f"Config error in {' + '.join(map(str, paths)) or 'defaults'}: {exc}") from None
    return cfg


def _merge(base: dict, extra: dict) -> None:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict) and key != "commands":
            _merge(base[key], value)
        else:
            base[key] = value


def _build(cls: type, data: dict[str, Any], section: str = "") -> Any:
    """A dataclass from a TOML table; nested tables become nested dataclasses."""
    unknown = set(data) - {f.name for f in fields(cls)}
    if unknown:
        where = f"[{section}]" if section else "the top level"
        raise ValueError(f"unknown keys in {where}: {sorted(unknown)} (delete them, or check the spelling)")
    defaults, kwargs = cls(), {}
    for key, value in data.items():
        default = getattr(defaults, key)
        nested = is_dataclass(default) and isinstance(value, dict)
        kwargs[key] = _build(type(default), value, f"{section}.{key}".lstrip(".")) if nested else value
    return cls(**kwargs)


def _explain_toml_error(path: str | Path, text: str, exc: tomllib.TOMLDecodeError) -> str:
    """The error, the line it's on, and a hint for the two usual mistakes."""
    msg = f"Could not read {path}: {exc}"
    m = re.search(r"line (\d+)", str(exc))
    lines = text.splitlines()
    if not m or not 0 < int(m.group(1)) <= len(lines):
        return msg
    line = lines[int(m.group(1)) - 1]
    msg += f"\n  line {m.group(1)}:  {line.strip()}"
    value = line.partition("=")[2].strip()
    if any(q in line for q in "“”‘’"):
        msg += '\n  Hint: that line has curly quotes. Use plain straight quotes: "like this"'
    elif value and value[0] not in "\"'[{" and not value[0].isdigit() and value.split()[0] not in ("true", "false"):
        msg += '\n  Hint: text values need quotes, e.g.  channel = "yourname"'
    return msg
