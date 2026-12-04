"""The docs stay true: skills short, linked and naming every module; config.example.toml shows
every field at its default; every game file loads and has a skill."""

import re
from dataclasses import fields, is_dataclass
from pathlib import Path

import pytest

from twitchplayeragent.config import PAD_BUTTONS, Config, load_config

ROOT = Path(__file__).parent.parent
SKILLS = ROOT / ".claude" / "skills"


def field_names(obj) -> set[str]:
    names = set()
    for f in fields(obj):
        value = getattr(obj, f.name)
        names |= field_names(value) if is_dataclass(value) else {f.name}
    return names


def test_skills_have_frontmatter_stay_short_and_link_correctly():
    assert {p.parent.name for p in SKILLS.glob("*/SKILL.md")} >= {"twitchplayeragent-core", "pokemon-red", "gta6-xbox"}
    for path in SKILLS.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        if path.name == "SKILL.md":
            assert text.startswith(f"---\nname: {path.parent.name}\ndescription: "), path
        assert len(text.splitlines()) < 200, f"{path} is {len(text.splitlines())} lines"
        for link in re.findall(r"\]\((references/[^)]+)\)", text):
            assert (path.parent / link).is_file(), f"{path}: broken link {link}"


def test_core_skill_names_every_module():
    text = "\n".join(p.read_text(encoding="utf-8") for p in (SKILLS / "twitchplayeragent-core").rglob("*.md"))
    modules = [p.name for p in (ROOT / "twitchplayeragent").glob("*.py") if p.name != "__init__.py"]
    missing = [m for m in modules + ["overlay.html"] if f"`{m}`" not in text]
    assert not missing, f"Add {missing} to .claude/skills/twitchplayeragent-core"


def test_example_config_shows_every_field_at_its_default():
    text = (ROOT / "config.example.toml").read_text(encoding="utf-8")
    missing = [f for f in field_names(Config()) if not re.search(rf"^#? ?{f} =|\.{f}\]", text, re.M)]
    assert not missing, f"Document {sorted(missing)} in config.example.toml"
    cfg = load_config(ROOT / "config.example.toml")
    cfg.twitch.channel = ""  # the one placeholder
    assert cfg == Config(), "config.example.toml and the defaults in config.py differ"


@pytest.mark.parametrize("game", sorted((ROOT / "games").glob("*.toml")), ids=lambda p: p.stem)
def test_every_game_loads_and_has_a_skill(game):
    commands = load_config([ROOT / "config.example.toml", game]).game.commands
    if commands:  # the owner's rule: every controller input has a command named after itself
        buttons = {{"LS": "lsclick", "RS": "rsclick"}.get(b, b.lower()): b for b in PAD_BUTTONS}
        wrong = [n for n, b in buttons.items() if commands.get(n, {}).get("button") != b or "stick" in commands.get(n, {})]
        for name, (x, y) in {"up": (0, 1), "down": (0, -1), "left": (-1, 0), "right": (1, 0)}.items():
            for side in ("left", "right"):
                spec = commands.get(f"{side[0]}s{name}", {})
                if (spec.get("stick"), spec.get("x", 0), spec.get("y", 0)) != (side, x, y) or "button" in spec:
                    wrong.append(f"{side[0]}s{name}")
        inputs = list(buttons) + [f"{s}s{d}" for s in "lr" for d in ("up", "down", "left", "right")]
        what = lambda spec: {k: v for k, v in spec.items() if k in ("button", "stick", "x", "y")}  # noqa: E731
        for n in inputs:  # ...and hold<input> holds that same input
            hold = commands.get(f"hold{n}", {})
            if not hold.get("toggle") or what(hold) != what(commands.get(n, {})):
                wrong.append(f"hold{n}")
        analog = {"lt": ("button", "LT"), "rt": ("button", "RT"), "ls": ("stick", "left"), "rs": ("stick", "right")}
        for n, (key, value) in analog.items():  # ...and amounts and angles: rt30%, ls45at30%, holdls45
            for name in (n, f"hold{n}"):
                spec = commands.get(name, {})
                if spec.get(key) != value or not spec.get("analog") or bool(spec.get("toggle")) != (name != n):
                    wrong.append(name)
        assert not wrong, f"{game.name}: these must press (or hold) their own input: {wrong}"
    skills = "\n".join(p.read_text(encoding="utf-8") for p in SKILLS.glob("*/SKILL.md"))
    assert f"games/{game.name}" in skills, f"Add a skill for {game.name}"
