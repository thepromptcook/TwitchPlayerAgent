"""Pokémon Red for AI mode: skills that walk, talk and fight from what the game's memory and
cartridge say, and what the planner reads each turn. A small local model only picks the next step
from a short list that fits the moment (a battle, a question, free to walk); the skills do the rest.

- ram.py: memory addresses and readers (position, people, the screen's text, team, battle, bag)
- world.py: walls from memory and cartridge, paths, routes across maps, walking
- menus.py, battle.py: text boxes and menus by their words; the strongest move
- story.py: what to do next, by the game's own event flags
- data.py: names (maps, moves, species, items, sprites), the type chart, the font
"""

from __future__ import annotations

from twitchplayeragent.agent import skill

from . import battle, story, world
from .menus import advance_text as read_text
from .menus import choose, question
from .ram import (MAP, DIRECTIONS, ENEMY_MON, BATTLE_MON, bag, badges, facing, fighter, in_battle, money, party,
                  position, scene, screen_text, text_up, tiles)
from .world import map_name, map_number, places

SIDES = {"up": "north", "down": "south", "left": "west", "right": "east"}


@skill("walk to another place (a town, route, building or floor) along the ways the maps connect: it goes "
       "around walls, through doors and across edges by itself, and stops when a battle or text comes up",
       seconds=240)
def travel_to(game, place):
    number = map_number(place)
    if number is None:
        return f"there's no place called {place}"
    return world.travel(game, number)


@skill("walk next to someone or something on this map and face them, around walls and people; then talk",
       seconds=90)
def go_to(game, target):
    spots = places(game)
    if target not in spots:  # "a girl at x 1, y 9" walked on: the nearest one of that name
        x, y = position(game)
        same = [t for t in spots if t.split(" at x ")[0] == target.split(" at x ")[0]]
        if not same:
            return f"{target} isn't here"
        target = min(same, key=lambda t: abs(spots[t][0] - x) + abs(spots[t][1] - y))
    why = world.go_next_to(game, spots[target])
    return why or f"next to {target} and facing them: talk to speak with them"


@skill("talk to (or check) whoever or whatever you face, and read all of it; stops at a yes/no question")
def talk(game):
    game.press("a")
    game.wait(0.5)
    return read_text(game)


@skill("press A through the text on screen until it's gone; stops at a yes/no question or a menu")
def advance_text(game):
    return read_text(game)


@skill("answer the yes/no question on screen (answer yes, answer no), then read what follows")
def answer(game, choice):
    if not question(tiles(game)):
        return "no question on screen"
    choose(game, choice.strip().upper())
    return read_text(game)


@skill("fight this battle to its end, with the strongest move each turn", seconds=300)
def fight(game):
    return battle.fight(game)


@skill("run from a wild battle (not from a trainer's)")
def run_away(game):
    return battle.run_away(game)


@skill("walk to the nearest Pokémon Center and heal your team there", seconds=300)
def heal(game):
    here = game.memory(MAP)
    center = here if "Pokémon Center" in map_name(here) else world.nearest(game, lambda name: "Pokémon Center" in name)
    if center is None:
        return "no Pokémon Center I can get to"
    if game.memory(MAP) != center:
        went = world.travel(game, center)
        if game.memory(MAP) != center:
            return went
    nurse = places(game).get("the nurse")
    if nurse is None:
        return "no nurse here"
    why = world.go_next_to(game, nurse)
    if why:
        return why
    game.press("a")
    game.wait(0.5)
    read_text(game, answer="yes")
    lead = party(game)[0] if party(game) else None
    return "healed" + (f": {lead.told()}" if lead else "")


@skill("walk back and forth in the tall grass on this map, fighting wild Pokémon, until your first "
       "Pokémon grows a level or gets low on HP", seconds=300)
def train(game):
    team = party(game)
    if not team:
        return "no Pokémon to train"
    start = team[0].level
    grid = world.Grid(game)
    grass = {cell for cell, tile in grid.tiles.items() if tile == grid.grass and grid.inside(cell) and grid.open(cell)}
    if not grass:
        return "no tall grass on this map: travel_to a route with grass"
    why = world.walk_to(game, grass)
    for _ in range(120):
        if in_battle(game):
            ended = battle.fight(game)
            lead = party(game)[0]
            if lead.level > start:
                return f"{lead.name} grew to level {lead.level} ({ended})"
            if lead.hp * 3 < lead.max_hp:
                return f"{lead.name} is low on HP ({lead.hp}/{lead.max_hp}): heal"
            continue
        if text_up(game):
            read_text(game)
            continue
        here = position(game)
        nearby = [d for d, (dx, dy) in DIRECTIONS.items() if (here[0] + dx, here[1] + dy) in grass]
        if not nearby:
            why = world.walk_to(game, grass)
            if why:
                return f"couldn't get into the grass: {why}"
            continue
        world.step(game, nearby[_ % len(nearby)])  # back and forth
    return f"no wild Pokémon came out{': ' + why if why else ''}"


@skill("walk one step a way (walk up), or all the way until something blocks it (walk left all the way)")
def walk(game, how):
    direction, _, far = how.partition(" ")
    if direction not in DIRECTIONS:
        return f"which way is {direction}?"
    moved, here = 0, game.memory(MAP)
    while moved < (40 if far else 1):
        why = world.interrupted(game)
        if why or not world.step(game, direction):
            break
        moved += 1
        if game.memory(MAP) != here:
            return f"walked {moved}, into {map_name(game.memory(MAP))}"
    x, y = position(game)
    return f"walked {moved} {'step' if moved == 1 else 'steps'} {direction}, now at x {x}, y {y}" + (
        "" if far or moved else ": something is in the way")


@skill("wait while a scene plays (someone walks you somewhere)")
def wait(game):
    for _ in range(20):
        game.wait(0.5)
        if not scene(game):
            break
    return "the scene is over" if not scene(game) else "still playing"


def objective(game) -> str:
    """What the story says to do next (the AI's goal when the streamer set no !goal)."""
    return story.step(game)[0]


def options(game) -> list[str]:
    """The steps that make sense right now, so a small model picks from a short list."""
    if in_battle(game):
        return ["fight", "run_away", "advance_text", "a", "b"]
    if text_up(game):
        if question(tiles(game)):
            return ["answer yes", "answer no", "a", "b"]
        return ["advance_text", "a", "b", "up", "down"]
    if scene(game):
        return ["wait", "advance_text"]
    here = game.memory(MAP)
    targets = list(story.step(game)[1])
    try:
        targets += [map_name(to) for _, to, _ in world.ways_out(game)]
    except Exception:  # no cartridge data: walking still works
        pass
    found = [f"travel_to {t}" for t in dict.fromkeys(targets) if map_number(t) not in (None, here)]
    found += [f"go_to {name}" for name in places(game)] + ["talk"]
    team = party(game)
    if any(m.hp < m.max_hp for m in team):
        found.append("heal")
    if team:
        found.append("train")
    found += [f"walk {d}" for d in DIRECTIONS] + [f"walk {d} all the way" for d in DIRECTIONS]
    return found + ["a", "b", "start"]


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
        told.append("A scene is playing: wait.")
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
