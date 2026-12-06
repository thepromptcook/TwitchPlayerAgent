"""Pokémon Red's skills on a simulated Kanto (tests/pokemon_world.py) and simulated screens: routes,
walking, people, menus, battles, the story and what the AI may pick. The real game hasn't run them:
the owner's logs/last-run.log and !look are how they get checked there."""

import asyncio
import threading

from conftest import FakeClient, make_cfg
from pokemon_world import ROM, Kanto

from twitchplayeragent.agent import Game, Screen, load_skills, run_skill
from twitchplayeragent.backends import LogBackend
from twitchplayeragent.engine import Engine
from twitchplayeragent.llm import Planner

SKILLS, POKEMON = load_skills("games/pokemon_red")
world = POKEMON.world
TEXT = {v: k for k, v in POKEMON.ram.CHARS.items() if len(v) == 1}


def game_in(backend, seconds: float = 120) -> Game:
    game = Game(backend, Screen(), threading.Event(), seconds)
    game.wait = lambda seconds: None  # no real waiting
    return game


def test_routes_only_follow_ways_that_can_be_walked():
    """Route 1's halves meet only through the gate, like Route 2's around Viridian Forest."""
    game = game_in(Kanto())
    hops = world.route(ROM, 37, world.ways_out(game), 1)
    assert [to for _, to in hops] == [0, 12, 47, 12, 1]
    assert hops[2][0] == ("warp", 4, 10)  # into the gate from the south half


def test_travel_walks_to_another_town_through_doors_edges_and_the_gate():
    kanto = Kanto(37, 4, 5)
    assert run_skill(SKILLS["travel_to"], game_in(kanto), "Viridian City").startswith("arrived in Viridian City")
    assert kanto.map == 1
    went = [p for p in kanto.pressed if p in ("up", "down", "left", "right")]
    assert len(went) < 80  # no wandering: a planned path, not bumping around
    assert ({"up": 1}, {}) in kanto.held and kanto.held[-1] == ({}, {})  # straight stretches held, then let go


def test_talk_to_walks_next_to_someone_faces_them_and_talks():
    kanto = Kanto(40, 5, 10, last=0)
    game = game_in(kanto)
    assert "Professor Oak" in world.places(game)
    run_skill(SKILLS["talk_to"], game, "Professor Oak")
    assert (kanto.x, kanto.y, kanto.facing, kanto.pressed[-1]) == (5, 3, "up", "a")
    run_skill(SKILLS["talk_to"], game, "a Poké Ball at x 8, y 3")
    assert abs(kanto.x - 8) + abs(kanto.y - 3) == 1 and kanto.pressed[-1] == "a"


def test_travel_plays_through_a_wild_battle_and_carries_on():
    """A battle on the way used to end the walk and cost a model call; now the skill plays it."""
    kanto = Kanto(0, 9, 3)
    kanto.stops[(12, 9, 17)] = "wild"  # in Route 1's south half
    fought = []

    def play(game, wild="run"):
        fought.append(1)
        kanto.ram[0xD057] = 0
        return "the battle is over"

    real, POKEMON.battle.play = POKEMON.battle.play, play
    try:
        went = run_skill(SKILLS["travel_to"], game_in(kanto), "Viridian City")
    finally:
        POKEMON.battle.play = real
    assert went.startswith("arrived in Viridian City") and "(1 battle on the way)" in went and fought == [1]


def test_a_walk_the_game_keeps_stopping_ends_instead_of_looping():
    """Oak calls you back each time you try to leave his lab without a Pokémon."""
    kanto = Kanto(40, 5, 8, last=0)
    kanto.stops[(40, 4, 10)] = kanto.stops[(40, 5, 10)] = "oak"
    went = run_skill(SKILLS["travel_to"], game_in(kanto), "Pallet Town")
    assert went.startswith("the game stops you here every time") and kanto.map == 40


def test_a_blocked_walk_names_who_stands_in_the_way(monkeypatch):
    """Mt. Moon's fossils block the only way on: "no way" alone gave the AI nothing to act on."""
    from pokemon_world import MAPS
    tileset, rows, edges, warps, _ = MAPS[47]
    monkeypatch.setitem(MAPS, 47, (tileset, rows, edges, warps, [(0x3D, 2, 2), (0x3D, 3, 3)]))
    kanto = Kanto(47, 2, 3)
    why = world.walk_to(game_in(kanto), {(3, 2)})
    assert why.startswith("no way there from here: ") and why.endswith(" in the way") and why.count(" at x ") == 1


def test_ledges_are_one_way_down():
    walls = world.Walls()
    walls.tileset, walls.width, walls.height, walls.open_tiles = 0, 3, 5, {0x2C}
    walls.tiles = {(x, y): 0x2C for x in range(3) for y in range(5)}
    walls.tiles.update({(0, 2): 0x37, (1, 2): 0x37, (2, 2): 0x37})  # a ledge across the route
    assert walls.path((1, 0), {(1, 4)}) == ["down", "down", "down"]  # the middle one jumps 2
    assert walls.path((1, 4), {(1, 0)}) is None  # no way back up


def test_the_ai_gets_a_short_list_that_fits_the_moment():
    kanto = Kanto(37, 4, 5)
    game = game_in(kanto)
    free = POKEMON.options(game)
    assert "travel_to Pallet Town" in free and "talk_to Mom" in free and "walk up all the way" in free
    assert "fight" not in free and "a" not in free
    assert "Ways out you can walk to: Pallet Town. Here: Mom (2 up)." in POKEMON.state(game)
    kanto.ram[0xD057] = 1  # a wild battle: run or fight
    assert POKEMON.options(game) == ["fight", "run_away"]
    kanto.ram[0xD057] = 2  # a trainer's: one option, which the engine takes without asking
    assert POKEMON.options(game) == ["fight"]
    kanto.ram[0xD057], kanto.ram[0xC3A0 + 20 * 14 + 1] = 0, 0x80  # an "A" in a text box
    assert POKEMON.options(game) == ["advance_text"]
    kanto.ram[0xC3A0 + 20 * 14 + 1], kanto.ram[0xD355] = 0, 0x03  # the game's default options
    assert POKEMON.options(game) == ["fast_options"]
    run_skill(SKILLS["fast_options"], game)
    assert kanto.ram[0xD355] == 0xC1


def test_progress_is_the_games_own_record_of_story_flags():
    kanto = Kanto(37, 4, 5)
    game = game_in(kanto)
    before = POKEMON.progress(game)
    kanto.ram[0xD747 + 9] = 0b101  # two event flags set
    assert POKEMON.progress(game) == before + 2


def test_heal_is_offered_only_when_it_would_do_something():
    """The trained 2b healed 130 times in a row at full HP."""
    kanto = Kanto(37, 4, 5)
    game = game_in(kanto)
    give_team(kanto, hp=20)
    assert "heal" not in POKEMON.options(game)
    give_team(kanto, hp=12)
    assert "heal" in POKEMON.options(game)
    give_team(kanto, hp=20, moves=((33, 3),))  # a move nearly out of PP
    assert "heal" in POKEMON.options(game)


def give_team(kanto, level=6, hp=20, max_hp=20, moves=((33, 35),)):
    """A Bulbasaur (grass, poison) at the head of the party."""
    at = 0xD16B
    kanto.ram.update({0xD163: 1, at: 0x99, at + 1: hp >> 8, at + 2: hp & 0xFF, at + 5: 22, at + 6: 3,
                      at + 33: level, at + 34: max_hp >> 8, at + 35: max_hp & 0xFF})
    for j, (move, pp) in enumerate(moves):
        kanto.ram[at + 8 + j], kanto.ram[at + 29 + j] = move, pp


def test_the_story_works_out_the_next_step_from_the_save():
    kanto = Kanto(0, 9, 10)
    game = game_in(kanto)
    step = POKEMON.story.next_step
    assert step(game)[1] == ["travel_to Route 1"]
    kanto.ram[0xD747] = 1  # followed Oak into his lab
    assert step(game)[1] == ["travel_to Oak's Lab"]
    assert POKEMON.suggest(game) == ["travel_to Oak's Lab"]  # offered first with [ai] guidance = "steps"
    kanto.map, kanto.x, kanto.y = 40, 5, 6
    assert step(game)[1] == ["talk_to a Poké Ball at x 8, y 3", "answer yes"]  # Bulbasaur
    kanto.ram[0xD747 + 0x22 // 8] = 0b1100  # got a starter, battled the rival
    give_team(kanto, hp=5)
    assert step(game) == ("Heal your team first: BULBASAUR has 5/20 HP.", ["heal"])
    give_team(kanto)
    assert step(game)[1] == ["travel_to Viridian Mart"]
    for event in (0x39, 0x25):  # the parcel, the Pokédex
        address = 0xD747 + event // 8
        kanto.ram[address] = kanto.ram.get(address, 0) | 1 << event % 8
    assert step(game)[1] == ["travel_to Route 2", "train"]  # level 6, TACKLE only: needs 19 for Brock
    give_team(kanto, level=13, moves=((33, 35), (22, 10)))  # VINE WHIP: 13 is enough
    assert step(game)[1] == ["travel_to Pewter Gym"]


class Screens(LogBackend):
    """Simulated battle screens: the battle menu, the move list (with TYPE/), a question."""

    MENU = {"FIGHT": (14, 9), "PKMN": (14, 15), "ITEM": (16, 9), "RUN": (16, 15)}

    def __init__(self, moves=((33, 35), (145, 30)), enemy_types=(5, 4), hp=40) -> None:
        super().__init__()
        self.page, self.at, self.used, self.hp, self.moves = "menu", "FIGHT", [], hp, list(moves)
        self.disabled: set[int] = set()
        self.ram = {0xD057: 1, 0xD019: 21, 0xD01A: 21, 0xCFEA: enemy_types[0], 0xCFEB: enemy_types[1],
                    0xCFE5: 0x27, 0xCFF4: 0, 0xCFF5: 40, 0xD163: 1, 0xD18D: 0, 0xD18E: 30, 0xD16D: 20}
        for i, (move, pp) in enumerate(self.moves):
            self.ram[0xD01C + i], self.ram[0xD02D + i] = move, pp

    def rom(self):
        return ROM

    def screen(self) -> dict[tuple[int, int], int]:
        tiles = {}

        def write(r, c, text):
            for i, ch in enumerate(text):
                tiles[(r, c + i)] = TEXT.get(ch, 0x7F)

        if self.page == "menu":
            for label, (r, c) in self.MENU.items():
                if label == "PKMN":
                    tiles[(r, c + 1)], tiles[(r, c + 2)] = 0xE1, 0xE2
                else:
                    write(r, c + 1, label)
            r, c = self.MENU[self.at]
            tiles[(r, c)] = 0xED
        elif self.page == "moves":
            write(8, 1, "TYPE/")
            for i, (move, _) in enumerate(self.moves):
                write(12 + i, 6, POKEMON.ram.MOVES[move])
            tiles[(12 + self.at, 5)] = 0xED
        elif self.page == "text":
            write(14, 1, "Enemy fainted!")
        return tiles

    def memory(self, address):
        if 0xC3A0 <= address < 0xC3A0 + 360:
            r, c = divmod(address - 0xC3A0, 20)
            return self.screen().get((r, c), 0x7F)
        if address in (0xCFE6, 0xCFE7):
            return self.hp >> 8 if address == 0xCFE6 else self.hp & 0xFF
        return self.ram.get(address, 0)

    def press(self, command):
        super().press(command)
        if self.page == "menu":
            r, c = self.MENU[self.at]
            moved = {"up": (r - 2, c), "down": (r + 2, c), "left": (r, c - 6), "right": (r, c + 6)}.get(command)
            self.at = next((k for k, v in self.MENU.items() if v == moved), self.at) if moved else self.at
            if command == "a" and self.at == "FIGHT":
                self.page, self.at = "moves", 0
            elif command == "a" and self.at == "RUN":
                self.ram[0xD057] = 0
        elif self.page == "moves":
            if command in ("up", "down"):
                self.at = max(0, min(len(self.moves) - 1, self.at + (1 if command == "down" else -1)))
            elif command == "a":
                move = self.moves[self.at][0]
                if move in self.disabled:  # "TACKLE is disabled!": back to the list, nothing spent
                    self.page, self.at = "menu", "FIGHT"
                    return
                self.used.append(move)
                self.ram[0xD02D + self.at] -= 1
                self.hp = max(0, self.hp - (20 if move == 145 else 5))
                self.page, self.at = ("text", 0) if self.hp == 0 else ("menu", "FIGHT")
        elif self.page == "text" and command == "a":
            self.ram[0xD057] = 0


def test_a_move_the_game_refuses_is_left_for_another():
    """Super Nerd Miguel's Grimer disables a move: choosing it again forever ran the clock out."""
    battle = Screens()
    battle.disabled = {145}  # BUBBLE, the strongest
    assert run_skill(SKILLS["fight"], game_in(battle)).startswith("the battle is over")
    assert set(battle.used) == {33}  # TACKLE did it


def test_fight_uses_the_strongest_move_for_the_opponent():
    """BUBBLE (water, 20) on a rock/ground Pokémon is 4x: stronger than TACKLE (normal, 35, halved)."""
    battle = Screens()
    assert POKEMON.battle.best_move(game_in(battle)) == 1
    assert run_skill(SKILLS["fight"], game_in(battle)).startswith("the battle is over")
    assert battle.used == [145, 145]


def test_run_away_picks_run_in_the_battle_menu():
    battle = Screens()
    assert run_skill(SKILLS["run_away"], game_in(battle)) == "got away"
    assert battle.pressed[-1] == "a" and battle.at == "RUN"


def test_the_story_drives_the_ai_and_it_cant_call_it_done():
    """No !goal: the AI works on the story step from the game's flags, picks from the game's list,
    and `done` isn't offered (the game says when a step is done)."""
    e = Engine(make_cfg(ai={"enabled": True, "window_seconds": 0.05}))
    client = FakeClient({"summary": "Done: nothing. Still to do: go north.", "steps": ["travel_to Route 1"]})
    e.planner = Planner(e.cfg, client, e.skills)
    kanto = Kanto(37, 4, 5)

    async def chat():
        while not client.calls or e.busy:
            await asyncio.sleep(0.02)
        return
        yield

    import twitchplayeragent.agent as agent
    real_wait, agent.Game.wait = agent.Game.wait, lambda self, seconds: None
    try:
        asyncio.run(asyncio.wait_for(e.run(chat(), kanto), timeout=10))
    finally:
        agent.Game.wait = real_wait
    sent = client.calls[0]
    enum = sent["tools"][0]["input_schema"]["properties"]["steps"]["items"]["enum"]
    assert "travel_to Route 1" in enum and "done" not in enum and "fight" not in enum
    assert "<goal>Walk north out of Pallet Town" in sent["messages"][0]["content"]
    assert kanto.map == 12  # it walked there


def test_crossing_an_edge_lands_where_the_game_puts_you():
    """Real values from the owner's cartridge: Route 3's north edge leads to Route 4 with y alignment
    17 and x alignment 206 (-50). Taking the whole far edge as the arrival skipped Mt. Moon."""
    assert world.arrive("up", (60, 0), 17, 206) == (10, 17)
    assert world.arrive("down", (10, 17), 0, 50) == (60, 0)
    assert world.arrive("right", (39, 12), 248, 0) == (0, 4)  # Pewter City east to Route 3: y - 8


class OakStopsYou(Kanto):
    """Pallet Town's scene: Oak's text, him walking up (a script moves him: wd730 bit 0), his
    warning, then you're free. A clears a text box; each look at wd730 lets the walk go on."""

    def __init__(self) -> None:
        super().__init__(37, 4, 5)
        self.stages = ["text", "scene", "scene", "scene", "text", "free"]

    def memory(self, address: int) -> int:
        stage = self.stages[0]
        if address == 0xC3A0 + 20 * 14 + 1:
            return 0x80 if stage == "text" else 0  # an "A" in the text box
        if address == 0xD730 and stage == "scene":
            self.stages.pop(0)
            return 0x01
        return super().memory(address)

    def press(self, command: str) -> None:
        super().press(command)
        if command == "a" and self.stages[0] == "text":
            self.stages.pop(0)


def test_text_and_scenes_are_played_through_without_asking_the_model():
    """The owner's 9b read Oak's first line, saw the walk end, then answered "carry on" for minutes
    while his warning sat on screen. Text and scenes now have one option, which the engine runs."""
    oak = OakStopsYou()
    game = game_in(oak)
    assert POKEMON.options(game) == ["advance_text"]
    assert "waited through a scene" in run_skill(SKILLS["advance_text"], game)
    assert oak.stages == ["free"] and POKEMON.suggest(game) == ["travel_to Route 1"]

    e = Engine(make_cfg(ai={"enabled": True, "window_seconds": 0.05}))
    client = FakeClient({"summary": "Going north.", "steps": ["walk up"]})
    e.planner = Planner(e.cfg, client, e.skills)
    oak = OakStopsYou()

    async def chat():
        while not client.calls:
            await asyncio.sleep(0.02)
        return
        yield

    import twitchplayeragent.agent as agent
    real_wait, agent.Game.wait = agent.Game.wait, lambda self, seconds: None
    try:
        asyncio.run(asyncio.wait_for(e.run(chat(), oak), timeout=10))
    finally:
        agent.Game.wait = real_wait
    assert oak.stages == ["free"]  # played through before the model was asked anything
    assert "Nothing is running now: answer at least one step." in client.calls[0]["messages"][0]["content"]


def test_guidance_sets_how_much_the_story_helps():
    """"steps": the next step, offered first; "goals": only the milestone, and the model chooses."""
    sent = {}
    for guidance in ("steps", "goals", "none"):
        e = Engine(make_cfg(ai={"enabled": True, "guidance": guidance}))
        client = FakeClient({"summary": "ok", "steps": ["walk up"]})
        e.planner = Planner(e.cfg, client, e.skills)
        asyncio.run(e._decide(Kanto(37, 4, 5)))
        call = client.calls[0]
        sent[guidance] = (call["messages"][0]["content"], call["tools"][0]["input_schema"]["properties"]["steps"]["items"]["enum"])
    assert "<goal>Walk north out of Pallet Town" in sent["steps"][0] and sent["steps"][1][0] == "travel_to Route 1"
    assert "<goal>Meet Professor Oak" in sent["goals"][0] and sent["goals"][1][0] != "travel_to Route 1"
    assert "travel_to Pewter Gym" in sent["goals"][1]  # anywhere can be gone to without a suggestion
    assert "<goal>Play the game to its end" in sent["none"][0]


def test_a_new_move_replaces_one_that_doesnt_hit_never_the_reverse():
    """A plain "yes" forgot Ivysaur's Tackle for PoisonPowder in the owner's run: Vine Whip's 10 PP
    were then all it had."""
    kanto = Kanto()
    game = game_in(kanto)
    learn = POKEMON.battle.worth_learning
    give_team(kanto, moves=((33, 35), (39, 30)))  # TACKLE, TAIL WHIP
    assert learn(game, "make room for / VINE WHIP?") and not learn(game, "make room for / TAIL WHIP?")
    give_team(kanto, moves=((33, 35), (22, 10)))  # both hit: keep them
    assert not learn(game, "make room for / VINE WHIP?")
