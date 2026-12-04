import pytest

from twitchplayeragent.commands import ALL_BUTTONS, DEFAULT_BUTTONS, ModeVote, parse_command, parse_mode_vote


@pytest.mark.parametrize("msg,expected", [
    ("up", "up"), ("A", "a"), ("  Start ", "start"), ("left", "left"),
    ("select", None),  # disabled by default, as in the Red run
    ("up2", None), ("upleft", None), ("start9", None),  # one command per message, no repeats
    ("go up", None), ("upp", None), ("", None), ("anarchy", None), ("wait", None),
])
def test_buttons(msg, expected):
    assert parse_command(msg) == expected


def test_select_can_be_enabled():
    assert parse_command("select", frozenset(ALL_BUTTONS)) == "select"
    assert "select" not in DEFAULT_BUTTONS


def test_mode_votes():
    assert parse_mode_vote("Democracy") is ModeVote.DEMOCRACY
    assert parse_mode_vote(" anarchy ") is ModeVote.ANARCHY
    assert parse_mode_vote("vote democracy") is None


GTA = dict(allowed=frozenset({"up", "lsup", "lsclick", "rt", "holdrt", "aim", "a"}),
           triggers=frozenset({"rt", "holdrt"}), sticks=frozenset({"ls", "holdls"}))


@pytest.mark.parametrize("msg,expected", [
    ("lsup", "lsup"), ("AIM", "aim"), ("rt", "rt"), ("holdrt", "holdrt"), ("lsclick", "lsclick"),
    ("rt30%", "rt30%"), ("HoldRT100%", "holdrt100%"), ("rt030%", "rt30%"),  # how hard: % required
    ("rt30", None), ("rt101%", None), ("a30%", None),  # a trigger has no angle; over 100; not a trigger
    ("ls45", "ls45"), ("ls45at30%", "ls45at30%"), ("holdls360", "holdls360"), ("ls045at030%", "ls45at30%"),
    ("ls45at30", None), ("ls45%", None), ("ls361", None), ("ls45at101%", None), ("ls", None), ("ls 45", None),
    ("up30", None),
])
def test_a_controller_game(msg, expected):
    assert parse_command(msg, **GTA) == expected
