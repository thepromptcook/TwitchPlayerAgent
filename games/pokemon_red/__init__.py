"""Pokémon Red for AI mode: skills that walk, talk and fight from what the game's memory and
cartridge say, and what the planner reads each turn. A small local model only picks the next step
from a short list that fits the moment; the skills play everything on the way (text, scenes,
battles) and stop only when there's a choice to make or something's wrong.

- ram.py: memory addresses and readers (position, people, the screen's text, team, battle, bag)
- world.py: walls from memory and cartridge, paths, routes across maps, walking
- menus.py, battle.py: text boxes and menus by their words; the strongest move
- story.py: the next step, from the game's own event flags, the team and the map
- data.py: names (maps, moves, species, items, sprites), the type chart, the font
"""

from __future__ import annotations

from twitchplayeragent.agent import skill

from . import battle, story, world
from .data import MAPS
from .menus import advance_text as read_text
from .menus import choose, question
from .ram import (BATTLE_MON, DIRECTIONS, ENEMY_MON, EVENT_FLAGS, FAST, MAP, OPTIONS, bag, badges, cursor, facing,
                  fighter, find, in_battle, money, party, position, scene, screen_text, text_up, tiles)
from .world import map_name, map_number, places

SIDES = {"up": "north", "down": "south", "left": "west", "right": "east"}
LANDMARKS = [name for number, name in enumerate(MAPS) if name and (  # travel_to any of them from anywhere
    number < 0x25 or any(kind in name for kind in ("Gym", "Pokémon Center", "Mart"))
    or name in ("Oak's Lab", "Red's House 1F", "Viridian Forest", "Mt. Moon 1F"))]
HEALERS = {"Red's House 1F": "Mom"}  # and every Pokémon Center's nurse


def choice_up(game) -> bool:
    """A yes/no question or a menu is on screen: the model chooses."""
    rows = tiles(game)
    return question(rows) or cursor(rows) is not None and "▼" not in screen_text(game)


def play_through(game, wild: str = "run") -> str:
    """Reads text, waits out scenes and plays battles until you can walk again, or a question or a
    menu needs a choice. Says what happened ("" when nothing did)."""
    said = []
    for _ in range(12):
        if in_battle(game):
            said.append(battle.play(game, wild))
            team = party(game)
            if team and battle.weak(team[0], game.rom) and not in_battle(game):  # stop here: heal before
                break  # walking on into the next trainer (the owner's Ivysaur blacked out that way)
        elif (text_up(game) or scene(game)) and not choice_up(game):
            said.append(read_text(game))
        else:
            break
        if said[-1].startswith(("still going", "time up")):  # something the skills don't know: stop
            break
    return "; ".join(s for s in said if s != "no text")


def after(game) -> str:
    """What talking or answering led to."""
    return play_through(game) or (f"asks: {screen_text(game)}" if choice_up(game) else "nothing happened")


def keep_going(game, attempt, weak_stops: bool = True) -> str:
    """Runs a walk (`attempt()` says how it ended) again after each interruption is played through.
    Stops when it's done, at a question or a menu, when the lead is weak, after a blackout, or when
    the same interruption comes back at the same spot (Oak won't let you leave without a Pokémon)."""
    seen, battles = set(), 0
    for _ in range(30):
        ended = attempt()
        if not world.interrupted(game):  # "" when a walk got there
            return ended + (f" ({battles} {'battle' if battles == 1 else 'battles'} on the way)" if ended and battles else "")
        here, fought = (game.memory(MAP), position(game)), in_battle(game)
        happened = play_through(game)
        fought = fought or "battle" in happened  # a trainer's text, then their battle: a battle all the same
        if happened:
            world.log.info("  %s", happened[-160:])  # each battle and text on the way, as it happens
        battles += bool(fought)
        if choice_up(game):
            return f"stopped: {happened or screen_text(game)}"
        if fought and game.memory(MAP) != here[0]:  # only losing moves you during a battle
            return f"blacked out and woke up in {map_name(game.memory(MAP))}"
        team = party(game)
        if weak_stops and fought and team and battle.weak(team[0], game.rom):
            return f"stopped after a battle: {team[0].told()}: heal"
        again = (*here, happened[-40:])  # the same text at the same spot: Oak calling you back
        if not fought and "battle" not in happened and again in seen:
            return f"the game stops you here every time: {happened[-200:]}"
        seen.add(again)
    x, y = position(game)  # where it got to: a long trip that's still moving isn't stuck
    return f"took too long: got as far as {map_name(game.memory(MAP))} at x {x}, y {y} ({battles} battles on the way)"


@skill("walk to another place (a town, route, building or floor) along the ways the maps connect, playing "
       "every battle and text on the way", seconds=600)
def travel_to(game, place):
    number = map_number(place)
    if number is None:
        return f"there's no place called {place}"
    world.CLOSED.clear()
    return keep_going(game, lambda: world.travel(game, number))


@skill("walk to someone or something on this map, face them and talk (or check it); battles they start "
       "are played", seconds=300)
def talk_to(game, target):
    def name_now() -> str | None:  # people walk about: where they are now
        spots = places(game)
        if target in spots:
            return target
        x, y = position(game)
        same = [t for t in spots if t.split(" at x ")[0] == target.split(" at x ")[0]]
        return min(same, key=lambda t: abs(spots[t][0] - x) + abs(spots[t][1] - y)) if same else None

    if name_now() is None:
        return f"{target} isn't here"
    walked = keep_going(game, lambda: world.go_next_to(game, places(game)[name_now()]) if name_now() else "gone")
    if walked:
        return walked
    game.press("a")
    game.wait(0.3)
    return after(game)


@skill("answer the yes/no question on screen (answer yes, answer no), then play on")
def answer(game, choice):
    if not question(tiles(game)):
        return "no question on screen"
    choose(game, choice.strip().upper())
    return after(game)


@skill("walk to the nearest Pokémon Center (or Mom) and heal your team", seconds=600)
def heal(game):
    healer = lambda name: "Pokémon Center" in name or name in HEALERS
    here = game.memory(MAP)
    went, goal = "no Pokémon Center I can get to", here
    for goal in ([here] if healer(map_name(here)) else world.nearest(game, healer)[:3]):
        if game.memory(MAP) != goal:  # the closest may be cut off by people (Mt. Moon's fossils): the next
            world.CLOSED.clear()
            went = keep_going(game, lambda: world.travel(game, goal), weak_stops=False)  # weak: that's why
        if game.memory(MAP) == goal:
            break
    else:
        return went
    who = HEALERS.get(map_name(goal), "the nurse")
    if who not in places(game):
        return f"{who} isn't here"
    walked = keep_going(game, lambda: world.go_next_to(game, places(game)[who]), weak_stops=False)
    if walked:
        return walked
    game.press("a")
    game.wait(0.5)
    said = read_text(game, answer="yes")  # Mom just heals; the nurse asks with a HEAL / CANCEL menu
    if find(tiles(game), "HEAL"):
        choose(game, "HEAL")
        said = read_text(game)
    lead = party(game)[0]
    return ("healed: " if lead.hp == lead.max_hp else f"didn't heal ({said}): ") + lead.told()


@skill("fight wild Pokémon in the tall grass here (anywhere in a cave) until your first Pokémon grows a "
       "level or gets weak", seconds=600)
def train(game):
    team = party(game)
    if not team:
        return "no Pokémon to train"
    field, start = world.wild_cells(game), team[0].level
    if not field:
        return f"no wild Pokémon to walk to in {map_name(game.memory(MAP))}: travel_to a route with tall grass"
    walked = keep_going(game, lambda: world.walk_to(game, field))
    if walked:
        return f"couldn't get to the wild Pokémon: {walked}"
    for turn in range(200):
        if in_battle(game) or text_up(game) or scene(game):
            fought, was = in_battle(game), game.memory(MAP)
            happened = play_through(game, wild="fight")  # training: wild ones are the point
            lead = party(game)[0]
            if fought and game.memory(MAP) != was:
                return f"blacked out and woke up in {map_name(game.memory(MAP))}"
            if lead.level > start:
                return f"{lead.name} grew to level {lead.level}"
            if fought and battle.weak(lead, game.rom):
                return f"{lead.told()}: heal"
            if choice_up(game):
                return f"stopped: {happened}"
            continue
        x, y = position(game)
        nearby = [d for d, (dx, dy) in DIRECTIONS.items() if (x + dx, y + dy) in field]
        if not nearby:
            if keep_going(game, lambda: world.walk_to(game, field)):
                return "lost the way back to the wild Pokémon"
            continue
        world.step(game, nearby[turn % len(nearby)])  # back and forth
    return "no wild Pokémon came out"


@skill("walk one step a way (walk up), or all the way until something blocks it (walk left all the way)")
def walk(game, how):
    direction, _, far = how.partition(" ")
    if direction not in DIRECTIONS:
        return f"which way is {direction}?"
    moved, here = 0, game.memory(MAP)
    while moved < (40 if far else 1):
        if world.interrupted(game) or not world.step(game, direction):
            break
        moved += 1
        if game.memory(MAP) != here:
            return f"walked {moved}, into {map_name(game.memory(MAP))}"
    x, y = position(game)
    return f"walked {moved} {'step' if moved == 1 else 'steps'} {direction}, now at x {x}, y {y}" + (
        "" if far or moved else ": something is in the way")


@skill("fight this battle to its end, with the strongest move each turn", seconds=300)
def fight(game):
    return battle.fight(game) + (f"; {play_through(game)}" if text_up(game) or scene(game) else "")


@skill("run from a wild battle (not from a trainer's)")
def run_away(game):
    return battle.run_away(game)


@skill("press A through the text on screen and wait out any scene until you can walk; stops at a "
       "yes/no question or a menu")
def advance_text(game):
    return play_through(game) or "no text"


@skill("set the game's own options for speed: fast text, no battle animations, no switching prompt")
def fast_options(game):
    game.poke(OPTIONS, FAST)
    return "fast text on, battle animations off"


def objective(game) -> str:
    """What the story says to do next (the AI's goal when the streamer set no !goal)."""
    return story.next_step(game)[0]


def milestone(game) -> str:
    """The part of the story that step belongs to ("Beat Brock..."), for [ai] guidance = "goals"."""
    return story.milestone(game)


def progress(game) -> int:
    """How far the game has come, by its own record: the event flags set (story beats, trainers
    beaten, badges). Self-play ranks runs by it; it knows nothing of what comes next."""
    return sum(bin(game.memory(EVENT_FLAGS + i)).count("1") for i in range(0x140))


def suggest(game) -> list[str]:
    """The skill steps that do the story's next step, offered first with [ai] guidance = "steps"
    (only when free to walk: text, a battle or a question has its own short list)."""
    if in_battle(game) or text_up(game) or scene(game) or game.memory(OPTIONS) != FAST:
        return []
    return story.next_step(game)[1]


def options(game) -> list[str]:
    """The steps that make sense now, so a small model picks from a short list. One step is taken
    without asking it (the engine's AUTO): text, a scene, a trainer battle, a menu to close."""
    if in_battle(game):
        return ["fight"] if in_battle(game) == 2 else ["fight", "run_away"]
    if text_up(game) or scene(game):
        rows = tiles(game)
        if question(rows):
            return ["answer yes", "answer no"]
        if cursor(rows) is not None and "▼" not in screen_text(game):
            return ["b"]  # a menu nobody needs (the start menu, a shop): close it
        return ["advance_text"]
    if game.memory(OPTIONS) != FAST:
        return ["fast_options"]
    found, here = [], game.memory(MAP)
    try:
        found += [f"travel_to {map_name(to)}" for _, to, _ in world.ways_out(game) if to != here]
    except Exception:  # no cartridge data: walking still works
        pass
    found += [f"talk_to {name}" for name in places(game)]
    team = party(game)
    if team:  # healing a healthy team does nothing: not offered then (the 2b healed 130 times in a row)
        worn = any(m.hp < m.max_hp or m.status for m in team) or any(pp < 5 for _, pp in team[0].moves)
        found += (["heal"] if worn else []) + (["train"] if world.wild_cells(game) else [])
    found += [f"walk {d}" for d in DIRECTIONS] + [f"walk {d} all the way" for d in DIRECTIONS]
    found += [f"travel_to {name}" for name in LANDMARKS if map_number(name) != here]  # with no suggestions
    return list(dict.fromkeys(found))


def state(game) -> str:
    """What the planner reads about the game each turn, all from its memory."""
    x, y = position(game)
    here = game.memory(MAP)
    told = [f"In {map_name(here)} at x {x}, y {y} (x grows to the right, y downward), facing {facing(game)}."]
    kind = in_battle(game)
    if kind:
        ours, theirs = fighter(game, BATTLE_MON), fighter(game, ENEMY_MON)
        told.append(f"In a {'wild' if kind == 1 else 'trainer'} battle: your {ours.told(with_moves=True)} against "
                    f"{theirs.name} level {theirs.level} ({', '.join(theirs.types)}), HP "
                    f"{100 * theirs.hp // max(theirs.max_hp, 1)}%.")
    elif text_up(game):
        told.append(f"{'A yes/no question' if question(tiles(game)) else 'Text'} on screen: {screen_text(game)}")
    elif scene(game):
        told.append("A scene is playing.")
    else:
        try:
            ways = [(f"{SIDES[hop[1]]} to " if hop[0] == "edge" else "") + map_name(to)
                    for hop, to, _ in world.ways_out(game)]
            told.append(f"Ways out you can walk to: {', '.join(dict.fromkeys(ways)) or 'none'}.")
        except Exception:
            pass
        near = sorted(places(game).items(), key=lambda kv: abs(kv[1][0] - x) + abs(kv[1][1] - y))[:8]
        if near:
            told.append("Here: " + "; ".join(f"{name} ({world_relative(px - x, py - y)})" for name, (px, py) in near) + ".")
    team = party(game)
    told.append("Team: " + ("; ".join(m.told(with_moves=i == 0) for i, m in enumerate(team)) if team else "no Pokémon yet") + ".")
    items = bag(game)
    if items:
        told.append("Bag: " + ", ".join(f"{name} x{n}" for name, n in items) + ".")
    told.append(f"Money: ¥{money(game)}. Badges: {badges(game)}.")
    return " ".join(told)


def world_relative(dx: int, dy: int) -> str:
    ways = []
    if dx:
        ways.append(f"{abs(dx)} {'right' if dx > 0 else 'left'}")
    if dy:
        ways.append(f"{abs(dy)} {'down' if dy > 0 else 'up'}")
    return " and ".join(ways) or "where you stand"


def look(game) -> str:
    """The streamer's !look: the walls around the player, and the screen's text."""
    return world.look(game) + f"\nScreen text: {screen_text(game) or '(none)'}"


assert all(name in MAPS for name in HEALERS)
