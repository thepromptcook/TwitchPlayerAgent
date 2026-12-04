"""Skills, the screen and the game skills files, with fake frames, memory and controllers."""

import asyncio
import struct
import threading
import zlib

from conftest import make_cfg, msg
from test_llm import FakeClient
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
    skills, state = load_skills("games/gta6.py")
    assert {"drive_route", "run_route", "shoot_nearest", "pick_lock"} <= set(skills)
    route = skills["drive_route"].run.__globals__["route_angle"]
    assert 80 < route(route_frame(40, 0)) < 100  # to the right on the minimap: 90 degrees
    assert 170 < route(route_frame(0, 40)) < 190  # behind (down on the minimap)
    assert route(Frame(1280, 720, bytes(1280 * 720 * 4))) is None  # no route drawn
    backend = LogBackend()
    game = Game(backend, Screen(lambda: route_frame(40, 0)), threading.Event(), 0.3)
    assert "toward 9" in state(game)
    assert run_skill(skills["drive_route"], game) == "time up"
    buttons, sticks = backend.held[0]
    assert sticks["left"][0] > 0.9 and 0 < buttons["RT"] < 1  # steer right, ease off the gas


class FakeMemory(LogBackend):
    def __init__(self, ram):
        super().__init__()
        self.ram = ram

    def memory(self, address):
        return self.ram.get(address, 0)

    def press(self, command):
        super().press(command)
        if command == "a" and self.pressed.count("a") == 2:  # the second A gets away
            self.ram[0xD057] = 0


def test_pokemon_reads_memory_and_runs_from_battles():
    skills, state = load_skills("games/pokemon_red.py")
    ram = {0xD35E: 12, 0xD362: 5, 0xD361: 9, 0xD057: 1, 0xD163: 2, 0xD18C: 9, 0xD16D: 23, 0xD18E: 27, 0xD356: 0b11}
    backend = FakeMemory(ram)
    game = Game(backend, Screen(), threading.Event(), 15)
    assert state(game) == ("In Route 1 at x 5, y 9 (x grows to the right, y downward). Exits: none. People and things here: none. In a "
                           "wild battle. 2 Pokémon, the first level 9 with 23/27 HP. Badges: 2.")
    game.wait, game.fps = lambda seconds: None, 1000  # no real waiting in a test
    assert run_skill(skills["run_away"], game) == "got away"
    assert backend.pressed == ["down", "right", "a", "a"]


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


def test_the_planner_hears_when_its_steps_changed_nothing():
    e = Engine(make_cfg(ai={"enabled": True, "window_seconds": 0.05, "screenshots": False}))
    e.game_state = lambda game: "Map 38, x 3, y 6."  # walking into a wall: the state never changes
    client = FakeClient(*[{"summary": "go right", "steps": ["right"]}] * 3)
    e.planner = Planner(e.cfg, client, e.skills)

    async def chat():
        for text in ("go right", "right!", "right"):
            yield msg("ash", text)
            await asyncio.sleep(0.12)

    asyncio.run(asyncio.wait_for(e.run(chat(), LogBackend()), timeout=5))
    statuses = [call["messages"][0]["content"].split("<status>")[1] for call in client.calls]
    assert "changed nothing" not in statuses[0] and "changed nothing" in statuses[1]


class Room(LogBackend):
    """A fake Pokémon room: the player turns on the first tap, then walks until x reaches 6."""

    def __init__(self):
        super().__init__()
        self.ram, self.facing = {0xD35E: 38, 0xD362: 3, 0xD361: 6}, "up"

    def memory(self, address):
        return self.ram.get(address, 0)

    def press(self, command):
        super().press(command)
        if command != self.facing:
            self.facing = command  # a tap toward another way only turns
        elif self.ram[0xD362] < 6:
            self.ram[0xD362] += 1


def test_pokemon_walks_one_tile_at_a_time():
    """The owner's 9b wrote "walk up 5 squares" as walk_up five times."""
    skills = load_skills("games/pokemon_red.py")[0]
    game = Game(Room(), Screen(), threading.Event(), 10)
    game.wait = lambda seconds: None
    outcomes = [run_skill(skills["walk_right"], game) for _ in range(4)]
    assert outcomes[0].startswith("now at x 4") and outcomes[2].startswith("now at x 6")
    assert outcomes[3].startswith("blocked: something is in the way right of x 6")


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


class RedsHouse(LogBackend):
    """Red's house as Pokémon Red stores it: 2F and 1F are 4x4 blocks (8x8 steps), the stairs at
    x 7, y 1 on both floors, the doormat at x 2-3, y 7 on 1F (from pret/pokered), furniture made up.
    Like the game: a tap toward another way only turns the player, stairs warp when stepped on, the
    doormat needs a push down off the map's edge."""

    WALLS = {38: {(0, 1), (1, 1), (2, 1), (3, 5), (4, 5), (0, 6), (0, 7), (6, 6), (6, 7)},
             37: {(0, 1), (1, 1), (3, 1), (3, 4), (4, 4), (3, 5), (4, 5), (5, 4)}}  # 5, 4: Mom
    EXITS = {38: [(7, 1, 37)], 37: [(2, 7, 0xFF), (3, 7, 0xFF), (7, 1, 38)]}

    def __init__(self, map_id, x, y):
        super().__init__()
        self.map, self.x, self.y, self.facing = map_id, x, y, "down"

    def memory(self, address):
        exits = self.EXITS.get(self.map, [])
        fields = {0xD35E: self.map, 0xD362: self.x, 0xD361: self.y, 0xD365: 0, 0xD368: 4, 0xD369: 4,
                  0xD3AE: len(exits)}
        if 0xD3AF <= address < 0xD3AF + 4 * len(exits):
            n, field = divmod(address - 0xD3AF, 4)
            x, y, to = exits[n]
            return (y, x, 1, to)[field]
        return fields.get(address, 0)

    def press(self, command):
        super().press(command)
        if self.map == 0 or command not in ("up", "down", "left", "right"):
            return
        if command != self.facing:
            self.facing = command
            return
        dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[command]
        x, y = self.x + dx, self.y + dy
        if not (0 <= x < 8 and 0 <= y < 8):
            if (self.x, self.y, 0xFF) in self.EXITS[self.map]:
                self.map, self.x, self.y = 0, 5, 6  # out the door into Pallet Town
            return
        if (x, y) not in self.WALLS[self.map]:
            self.x, self.y = x, y
            stairs = [to for ex, ey, to in self.EXITS[self.map] if (ex, ey) == (x, y) and to != 0xFF]
            if stairs:
                self.map = stairs[0]  # arrive on the other floor's stairs


def test_pokemon_leaves_the_house_from_anywhere_inside():
    skills, state = load_skills("games/pokemon_red.py")
    house = RedsHouse(37, 6, 6)
    assert state(Game(house, Screen(), threading.Event(), 5)) == (
        "In Red's house 1F at x 6, y 6 (x grows to the right, y downward). Exits: x 2, y 7 (4 left and "
        "1 down) to outside, Pallet Town; x 3, y 7 (3 left and 1 down) to outside, Pallet Town; x 7, y 1 "
        "(1 right and 5 up) to Red's house 2F. People and things here: none. You're inside: leave_building gets you outside from anywhere "
        "in here. Not in a battle. No Pokémon yet. Badges: 0.")
    for floor in (38, 37):
        for x in range(8):
            for y in range(8):
                if (x, y) in RedsHouse.WALLS[floor]:
                    continue
                house = RedsHouse(floor, x, y)
                game = Game(house, Screen(), threading.Event(), 90)
                game.wait = lambda seconds: None
                assert run_skill(skills["leave_building"], game) == "outside, in Pallet Town", (floor, x, y)


def test_walking_stops_on_the_doormat():
    """The owner's 9b walked along the bottom row across the doormat into the corner."""
    skills = load_skills("games/pokemon_red.py")[0]
    game = Game(RedsHouse(37, 0, 7), Screen(), threading.Event(), 10)
    game.wait = lambda seconds: None
    assert run_skill(skills["walk_right"], game) == "now at x 1, y 7"
    assert run_skill(skills["walk_right"], game) == (
        "now at x 2, y 7 (on the way out: leave_building goes through it)")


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
    assert "done" in e.planner.steps and "the goal is cleared" in e.planner.system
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


class OaksLab(LogBackend):
    """Professor Oak's lab as Pokémon Red stores it (5x6 blocks: 10x12 steps, the doormat at x 4-5,
    y 11, people and things from pret/pokered's OaksLab objects; the shelves are made up): sprite
    state at C100/C200 (positions + 4), the story's hidden ones in the missable list and flags."""

    SPRITES = [(0x02, 4, 3), (0x3D, 6, 3), (0x3D, 7, 3), (0x3D, 8, 3), (0x03, 5, 2), (0x41, 2, 1),
               (0x41, 3, 1), (0x03, 5, 10), (0x0D, 1, 9), (0x20, 2, 10), (0x20, 8, 10)]
    HIDDEN = {8: 0x2B}  # the Oak who walks in with you, not here now
    WALLS = {(0, 6), (1, 6), (2, 6), (3, 6), (6, 6), (7, 6), (8, 6), (9, 6)} | {(x, 0) for x in range(10)}

    def __init__(self, x=5, y=11):
        super().__init__()
        self.map, self.x, self.y, self.facing = 40, x, y, "up"

    def memory(self, address):
        if self.map != 40:
            return {0xD35E: self.map, 0xD362: 5, 0xD361: 12}.get(address, 0)
        fields = {0xD35E: 40, 0xD362: self.x, 0xD361: self.y, 0xD365: 0, 0xD368: 6, 0xD369: 5, 0xD3AE: 2,
                  0xD4E1: len(self.SPRITES), 0xD5A6 + 0x2B // 8: 1 << 0x2B % 8}
        if 0xD3AF <= address < 0xD3AF + 8:
            n, field = divmod(address - 0xD3AF, 4)
            return ((11, 4, 1, 0xFF), (11, 5, 1, 0xFF))[n][field]
        if 0xD5CE <= address < 0xD5CE + 2 * len(self.HIDDEN) + 1:
            pairs = [b for sprite, flag in self.HIDDEN.items() for b in (sprite, flag)] + [0xFF]
            return pairs[address - 0xD5CE]
        n, field = divmod(address - 0xC100, 16)
        if 1 <= n <= len(self.SPRITES) and field == 0:
            return self.SPRITES[n - 1][0]
        n, field = divmod(address - 0xC200, 16)
        if 1 <= n <= len(self.SPRITES) and field in (4, 5):
            return self.SPRITES[n - 1][2 if field == 4 else 1] + 4
        return fields.get(address, 0)

    def press(self, command):
        super().press(command)
        if self.map != 40 or command not in ("up", "down", "left", "right"):
            return
        if command != self.facing:
            self.facing = command
            return
        dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[command]
        x, y = self.x + dx, self.y + dy
        if y == 12 and self.x in (4, 5):
            self.map = 0  # out the door into Pallet Town
        shown = {(sx, sy) for n, (_, sx, sy) in enumerate(self.SPRITES, 1) if n not in self.HIDDEN}
        if 0 <= x < 10 and 0 <= y < 12 and (x, y) not in self.WALLS | shown:
            self.x, self.y = x, y


def test_pokemon_knows_who_is_here_and_goes_to_them():
    """The owner's 9b walked up 4 tiles in Oak's lab and stopped 5 short: Oak was off the top of
    the screen. The status now names who's where, and go_to walks there by itself."""
    skills, state = load_skills("games/pokemon_red.py")
    lab = OaksLab()
    game = Game(lab, Screen(), threading.Event(), 60)
    game.wait = lambda seconds: None
    told = state(game)
    assert "People and things here: a scientist at x 2, y 10 (3 left and 1 up); " in told
    assert "Professor Oak at x 5, y 2 (9 up)" in told and told.count("Professor Oak at") == 1  # one's hidden
    aims = skills["go_to"].targets(game)
    assert {"Professor Oak", "Blue (your rival)", "a Poké Ball at x 7, y 3", "the way out to Pallet Town"} <= set(aims)
    assert run_skill(skills["go_to"], game, "Professor Oak") == (
        "next to Professor Oak and facing them: A talks to them or picks it up")
    assert (lab.x, lab.y, lab.facing) == (5, 3, "up")
    assert run_skill(skills["go_to"], game, "a Poké Ball at x 7, y 3").startswith("next to a Poké Ball at x 7, y 3")
    assert (lab.x, lab.y, lab.facing) == (7, 4, "up")
    assert run_skill(skills["go_to"], game, "the way out to Pallet Town") == "went through to Pallet Town"


def test_the_ai_picks_a_target_and_the_engine_aims_the_skill(monkeypatch):
    monkeypatch.setattr(Game, "wait", lambda self, seconds: None)  # no real walking time
    e = Engine(make_cfg(ai={"enabled": True, "window_seconds": 0.05, "screenshots": False}))
    client = FakeClient({"summary": "Done: nothing. Still to do: go to Oak.", "steps": ["go_to Professor Oak"]},
                        {"summary": "Done: next to Oak. Still to do: nothing.", "steps": ["done"]})
    e.planner = Planner(e.cfg, client, e.skills)
    assert "go_to" not in e.planner.steps and "- go_to <target>: walk next to" in e.planner.system
    e.set_goal("walk up to Professor Oak")
    lab = OaksLab()

    async def chat():
        while e.goal:
            await asyncio.sleep(0.02)
        return
        yield

    asyncio.run(asyncio.wait_for(e.run(chat(), lab), timeout=10))
    sent = client.calls[0]
    assert "go_to Professor Oak" in sent["tools"][0]["input_schema"]["properties"]["steps"]["items"]["enum"]
    assert "Steps with a target right now: go_to Blue (your rival); go_to a Poké Ball at x 6, y 3; " in sent["messages"][0]["content"]
    assert (lab.x, lab.y) == (5, 3) and "go_to Professor Oak once: next to Professor Oak" in client.calls[1]["messages"][0]["content"]


def test_a_goal_is_dropped_when_a_skill_ends_the_same_way_three_times():
    """Oak wasn't in the owner's lab yet: the 9b chose go_to a Pokédex nine times over."""
    e = Engine(make_cfg(ai={"enabled": True, "window_seconds": 0.05, "screenshots": False}))
    e.skills["nudge"] = Skill("nudge", "", lambda game: "next to a Pokédex", 3)
    client = FakeClient(*[{"summary": "walk up to Oak", "steps": ["nudge"]}] * 5)
    e.planner = Planner(e.cfg, client, e.skills)
    e.set_goal("walk up to professor oak")
    assert "isn't in the status), answer just done too" in e.planner.system

    async def chat():
        while e.goal:
            await asyncio.sleep(0.02)
        return
        yield

    asyncio.run(asyncio.wait_for(e.run(chat(), LogBackend()), timeout=5))
    assert len(client.calls) == 3 and not e.queue


def test_pokemon_walks_all_the_way_in_one_step():
    """'go all the way left' took the owner's 9b a decision per tile."""
    skills = load_skills("games/pokemon_red.py")[0]
    game = Game(Room(), Screen(), threading.Event(), 10)
    game.wait = lambda seconds: None
    assert run_skill(skills["walk_right_all_the_way"], game) == (
        "walked 3 tiles, then blocked: something is in the way right of x 6, y 6")
