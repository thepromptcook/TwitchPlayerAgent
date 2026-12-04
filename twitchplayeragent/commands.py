"""Chat text -> commands, with the original Twitch Plays Pokémon rule that a message counts only if
the whole message (trimmed, any case) is one command. In both modes a message is one command;
democracy also takes "wait". Controller games add amounts: a trigger takes how far ("rt30%"), a
stick a direction in degrees clockwise from up, optionally with how far ("ls45", "ls45at30%")."""

from __future__ import annotations

import re
from enum import Enum

ALL_BUTTONS = ("a", "b", "up", "down", "left", "right", "start", "select")
DEFAULT_BUTTONS = frozenset(ALL_BUTTONS) - {"select"}  # select was disabled during the Red run
WAIT = "wait"  # a democracy vote for pressing nothing this round
AMOUNT = re.compile(r"([a-z]+)(\d{1,3})(?:(%)|at(\d{1,3})%)?")  # rt30%, ls45, ls45at30%


class ModeVote(Enum):
    ANARCHY = "anarchy"
    DEMOCRACY = "democracy"


def parse_mode_vote(message: str) -> ModeVote | None:
    try:
        return ModeVote(message.strip().lower())
    except ValueError:
        return None


def parse_command(message: str, allowed: frozenset[str] = DEFAULT_BUTTONS,
                  triggers: frozenset[str] = frozenset(), sticks: frozenset[str] = frozenset()) -> str | None:
    """The command in canonical form, or None if the message isn't exactly one. `triggers` also
    take "<percent>%" (0-100), `sticks` need "<degrees>" (0-360) and may add "at<percent>%"."""
    text = message.strip().lower()
    if text in allowed:
        return text
    m = AMOUNT.fullmatch(text)
    if m is None:
        return None
    name, number, percent_only, percent = m.group(1), int(m.group(2)), m.group(3), m.group(4)
    if name in triggers and percent_only and number <= 100:
        return f"{name}{number}%"
    if name in sticks and not percent_only and number <= 360 and (percent is None or int(percent) <= 100):
        return f"{name}{number}" + ("" if percent is None else f"at{int(percent)}%")
    return None
