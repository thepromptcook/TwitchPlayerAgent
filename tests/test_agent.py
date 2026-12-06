"""Skills, the screen and the game skills files, with fake frames, memory and controllers."""

import asyncio
import struct
import threading
import zlib

from conftest import FakeClient, make_cfg, msg
from twitchplayeragent.agent import Frame, Game, Screen, Skill, Stop, WindowCapture, load_skills, run_skill
from twitchplayeragent.backends import LogBackend
from twitchplayeragent.engine import Engine
from twitchplayeragent.llm import Planner


def pixels(png: bytes) -> tuple[int, int, list[bytes]]:
    """(width, height, RGB rows) of a PNG made by Frame.png."""
    width, height = struct.unpack(">II", png[16:24])
    data, i = b"", 8
    while i < len(png):
        n = struct.unpack(">I", png[i:i + 4])[0]
        data += png[i + 8:i + 8 + n] if png[i + 4:i + 8] == b"IDAT" else b""
        i += 12 + n
    raw, stride = zlib.decompress(data), 1 + 3 * width
    return width, height, [raw[y * stride + 1:(y + 1) * stride] for y in range(height)]


def test_frames_become_pngs_for_the_planner():
    red_green_blue_white = bytes([255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 255, 255, 255, 255])
    width, height, rows = pixels(Frame(2, 2, red_green_blue_white).png(width=4))  # small: scaled up 2x
    assert (width, height) == (4, 4) and rows[0].hex() == "ff0000" * 2 + "00ff00" * 2
    assert rows[3].hex() == "0000ff" * 2 + "ffffff" * 2
    window = Frame(2, 1, bytes([0, 0, 255, 255, 255, 0, 0, 255]), "BGRA")  # red, blue in a capture's order
    assert window.rgb(0, 0) == (255, 0, 0) and pixels(window.png(width=2))[2][0].hex() == "ff00000000ff"
    assert pixels(Frame(1920, 1080, bytes(1920 * 1080 * 4)).png())[:2] == (960, 540)  # a window: halved
    assert pixels(Frame(160, 144, bytes(160 * 144 * 4)).png())[:2] == (640, 576)  # a Game Boy: 4x


def test_the_screen_is_pushed_or_pulled():
    pushed = Screen()
    pushed.set(1, 1, b"\x01\x02\x03\xff")
    assert pushed.get().rgb(0, 0) == (1, 2, 3)
    pulled = Screen(lambda: Frame(1, 1, b"\x00\x00\x09\xff", "BGRA"))
    assert pulled.get().rgb(0, 0) == (9, 0, 0)
    assert WindowCapture("Xbox").grab() is None  # no mss or no Windows here: a warning, never a crash


def test_skills_end_their_own_way_and_let_go():
    backend, stop = LogBackend(), threading.Event()

    def until_stopped(game):
        game.hold(buttons={"RT": 1.0})
        while True:
            game.tick()

    assert run_skill(Skill("a", "", lambda game: "arrived"), Game(backend, Screen(), stop, 1)) == "arrived"
    assert run_skill(Skill("b", "", until_stopped), Game(backend, Screen(), stop, 0.1)) == "time up"
    assert backend.held[-2:] == [({"RT": 1.0}, {}), ({}, {})]  # held, then let go after
    stop.set()
    assert run_skill(Skill("c", "", until_stopped), Game(backend, Screen(), stop, 5)) == "stopped: the planner moved on"
    assert run_skill(Skill("d", "", lambda game: 1 / 0), Game(backend, Screen(), threading.Event(), 1)) == "failed: division by zero"
    try:
        Game(backend, Screen(), stop, 5).wait(1)
    except Stop:
        pass
    else:
        raise AssertionError("wait must stop when the planner moves on")


def route_frame(dx: int, dy: int) -> Frame:
    """A 1280x720 black window with a mission-yellow GPS line on the minimap from the player toward (dx, dy)."""
    gta = load_skills("games/gta6.py")[0]["drive_route"].run.__globals__
    width, height = 1280, 720
    data = bytearray(width * height * 4)
    left, top, right, bottom = (int(f * s) for f, s in zip(gta["MINIMAP"], (width, height) * 2))
    cx, cy = (left + right) // 2, (top + bottom) // 2
    for step in range(40):
        x, y = cx + dx * step // 40, cy + dy * step // 40
        for ox in range(-2, 3):
            for oy in range(-2, 3):  # a line 5 px wide, like the real one
                i = ((y + oy) * width + x + ox) * 4
                data[i:i + 4] = bytes([240, 200, 40, 255])
    return Frame(width, height, bytes(data))


def test_gta_reads_the_route_and_steers_along_it():
    skills, gta = load_skills("games/gta6.py")
    assert {"drive_route", "run_route", "shoot_nearest", "pick_lock"} <= set(skills)
    route = skills["drive_route"].run.__globals__["route_angle"]
    assert 80 < route(route_frame(40, 0)) < 100  # to the right on the minimap: 90 degrees
    assert 170 < route(route_frame(0, 40)) < 190  # behind (down on the minimap)
    assert route(Frame(1280, 720, bytes(1280 * 720 * 4))) is None  # no route drawn
    backend = LogBackend()
    game = Game(backend, Screen(lambda: route_frame(40, 0)), threading.Event(), 0.3)
    assert "toward 9" in gta.state(game)
    assert run_skill(skills["drive_route"], game) == "time up"
    buttons, sticks = backend.held[0]
    assert sticks["left"][0] > 0.9 and 0 < buttons["RT"] < 1  # steer right, ease off the gas


def test_goal_skills_and_interruption_in_the_engine():
    e = Engine(make_cfg(ai={"enabled": True}))
    assert "run_away" in e.skills and "run_away" in e.planner.steps  # from games/pokemon_red.py
    e.handle(msg("viewer", "!goal beat brock"), 0)
    assert e.goal == ""  # viewers can't
    e.handle(msg("me", "!GOAL  beat   Brock ", mod=True), 0)
    assert e.goal == "beat Brock" and e.planner.buffer == []  # never game input
    e.running = "run_away"  # as if the press worker were running it
    e.apply_ai("keep running", ["run_away", "a"])
    assert not e._stop_skill.is_set() and list(e.queue) == ["a"]  # same skill: it carries on
    e.apply_ai("carry on", [])
    assert list(e.queue) == ["a"]  # no steps: nothing changes
    e.apply_ai("fight instead", ["a", "a"])
    assert e._stop_skill.is_set() and list(e.queue) == ["a", "a"]  # a new plan stops the skill
    assert e.overlay_state(0)["summary"] == "fight instead  (run_away)"
    e.handle(msg("me", "!goal", mod=True), 0)
    assert e.goal == ""


def test_the_engine_runs_a_skill_step_and_keeps_how_it_went():
    e = Engine(make_cfg(ai={"enabled": True, "window_seconds": 0.05}))
    e.skills["spin"] = Skill("spin", "spin around", lambda game: game.wait(0.05) or "spun")
    e.planner = Planner(e.cfg, FakeClient({"summary": "spin, then A", "steps": ["spin", "a"]}), e.skills)

    async def chat():
        yield msg("ash", "do a spin")

    backend = LogBackend()
    asyncio.run(asyncio.wait_for(e.run(chat(), backend), timeout=5))
    assert backend.pressed == ["a"] and e.outcome == "spin: spun"  # the planner hears it next time
    assert e._status() == "Last skill: spin: spun." and e._status() == ""  # said once


def test_with_a_goal_the_ai_decides_again_as_soon_as_its_steps_are_done():
    e = Engine(make_cfg(ai={"enabled": True, "window_seconds": 10, "screenshots": False}))
    e.set_goal("walk out of the house")
    client = FakeClient(*[{"summary": "walk", "steps": ["a"]}] * 10)
    e.planner = Planner(e.cfg, client, e.skills)

    async def chat():  # ends once the AI decided twice: with a 10 s window that's a timeout if it waits
        yield msg("ash", "go")
        while len(client.calls) < 2:
            await asyncio.sleep(0.02)

    asyncio.run(asyncio.wait_for(e.run(chat(), LogBackend()), timeout=5))


def test_skills_on_the_real_pyboy_backend_end_cleanly():
    """The owner's crash: PyBoyBackend.hold was an int (frames), so letting go after a skill raised."""
    from twitchplayeragent.backends import PyBoyBackend
    from twitchplayeragent.config import PyBoyConfig

    game = Game(PyBoyBackend(PyBoyConfig()), Screen(), threading.Event(), 1)
    assert run_skill(Skill("walk", "", lambda game: "walked 2 tiles"), game) == "walked 2 tiles"


def test_a_goal_runs_to_done_with_what_was_done_counted():
    """The owner's '!goal walk down 8 squares then left 1 square': the 9b planned 8 down, then lost
    count and walked on, and a new plan 3 s in dropped the rest of one. Each decision now sees
    what's done so far, a plan runs to its end, and done ends the goal."""
    e = Engine(make_cfg(ai={"enabled": True, "window_seconds": 0.3, "screenshots": False}))
    pos = {"x": 17, "y": 2}

    def walker(axis, d):
        def run(game):
            game.wait(0.05)  # 8 of them outlast a 0.3 s window
            pos[axis] += d
            return f"now at x {pos['x']}, y {pos['y']}"
        return run

    e.skills["walk_down"] = Skill("walk_down", "", walker("y", 1), 3)
    e.skills["walk_left"] = Skill("walk_left", "", walker("x", -1), 3)
    client = FakeClient({"summary": "Nothing done yet: 8 down, then 1 left.", "steps": ["walk_down"] * 8},
                        {"summary": "8 down done, 1 left to go.", "steps": ["walk_left"]},
                        {"summary": "8 down and 1 left: done.", "steps": ["done"]},
                        {"summary": "never asked", "steps": ["walk_down"]})
    e.planner = Planner(e.cfg, client, e.skills)
    e.set_goal("walk down 8 squares then left 1 square")

    async def chat():  # no chat: the goal alone drives it, until it's reached
        while e.goal:
            await asyncio.sleep(0.02)
        return
        yield

    asyncio.run(asyncio.wait_for(e.run(chat(), LogBackend()), timeout=5))
    seen = [c["messages"][0]["content"] for c in client.calls]
    assert len(seen) == 3 and e.goal == "" and pos == {"x": 16, "y": 10}
    assert "<done_so_far>nothing yet</done_so_far>" in seen[0]
    assert "<done_so_far>walk_down 8 times: now at x 17, y 10</done_so_far>" in seen[1]
    assert ("<done_so_far>walk_down 8 times: now at x 17, y 10; then walk_left once: now at x 16, y 10"
            "</done_so_far>") in seen[2]
    assert "walk_down x8" in e.recent[0]  # the overlay counts repeats too


def test_done_and_no_steps_with_a_goal():
    e = Engine(make_cfg(ai={"enabled": True}))
    assert "done" in e.planner.schema["properties"]["steps"]["items"]["enum"] and "answer just done" in e.planner.system
    e.set_goal("press a then stop")
    e.apply_ai("one last press", ["a", "done"])
    assert e.goal and list(e.queue) == ["a", "done"]  # cleared when done is reached, after the a
    e.queue.clear()
    e.apply_ai("nothing to do", [])  # a goal, nothing running or waiting, no steps: nothing left
    assert list(e.queue) == ["done"]
    e.queue.clear()
    e.running = "walk_down"
    e.apply_ai("let it walk", [])  # a skill still running: carry on
    assert not e.queue


def test_a_goal_is_dropped_when_a_skill_ends_the_same_way_three_times():
    """Oak wasn't in the owner's lab yet: the 9b chose go_to a Pokédex nine times over."""
    e = Engine(make_cfg(ai={"enabled": True, "window_seconds": 0.05, "screenshots": False}))
    e.skills["nudge"] = Skill("nudge", "", lambda game: "next to a Pokédex", 3)
    client = FakeClient(*[{"summary": "walk up to Oak", "steps": ["nudge"]}] * 5)
    e.planner = Planner(e.cfg, client, e.skills)
    e.set_goal("walk up to professor oak")
    assert "or it can't be done here, answer just done" in e.planner.system

    async def chat():
        while e.goal:
            await asyncio.sleep(0.02)
        return
        yield

    asyncio.run(asyncio.wait_for(e.run(chat(), LogBackend()), timeout=5))
    assert len(client.calls) == 3 and not e.queue


def test_a_step_the_ai_got_stuck_on_is_off_the_list_for_a_while():
    """A note saying "try something else" didn't stop the 2b: the step itself goes away."""
    e = Engine(make_cfg(ai={"enabled": True}))
    e.give_up("heal ended the same way 3 times in a row", "heal")
    assert e.banned == {"heal": 10} and "Try something else" in e.stuck
