"""Pokémon Red skills for AI mode ([game].skills): the game's state read from the emulator's
memory, and routines that play on their own. RAM addresses come from the pret/pokered
disassembly (wram.asm). How skills work: twitchplayeragent/agent.py."""

from collections import deque

from twitchplayeragent.agent import skill

MAP, Y, X, LAST_MAP, MAP_HEIGHT, MAP_WIDTH = 0xD35E, 0xD361, 0xD362, 0xD365, 0xD368, 0xD369
NUMBER_OF_WARPS, WARPS = 0xD3AE, 0xD3AF  # then 4 bytes a warp: y, x, destination warp, destination map
IN_BATTLE, PARTY_COUNT, BADGES = 0xD057, 0xD163, 0xD356
LEAD_HP, LEAD_LEVEL, LEAD_MAX_HP = 0xD16C, 0xD18C, 0xD18D  # the first Pokémon in the party
SPRITES, MORE_SPRITE_DATA, NUMBER_OF_SPRITES = 0xC100, 0xC200, 0xD4E1  # 16 bytes a sprite; 0 is the player
MISSABLE_LIST, MISSABLE_FLAGS = 0xD5CE, 0xD5A6  # (sprite, flag) pairs to $FF; a set flag hides that sprite
OUTSIDE = 0xFF  # a warp to "the last map": out of a building
LAST_OUTDOOR_MAP = 36  # towns are maps 0-10, routes 12-36; buildings and caves come after
BATTLE = {0: "not in a battle", 1: "in a wild battle", 2: "in a trainer battle"}
DIRECTIONS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
NAMES = ["Pallet Town", "Viridian City", "Pewter City", "Cerulean City", "Lavender Town", "Vermilion City",
         "Celadon City", "Fuchsia City", "Cinnabar Island", "Indigo Plateau", "Saffron City", "", *[
             f"Route {n}" for n in range(1, 26)], "Red's house 1F", "Red's house 2F", "Blue's house",
         "Professor Oak's lab"]
PEOPLE = [  # by sprite picture ID, pret/pokered constants/sprite_constants.asm order ($00-$48)
    "", "Red", "Blue (your rival)", "Professor Oak", "a youngster", "a Pokémon", "a trainer (woman)",
    "a trainer (man)", "a little girl", "a bird", "a middle-aged man", "a gambler", "a nerd", "a girl",
    "a hiker", "a beauty", "a gentleman", "Daisy", "a biker", "a sailor", "a cook", "the bike shop clerk",
    "Mr. Fuji", "Giovanni", "a Team Rocket member", "a channeler", "a waiter", "a Silph worker",
    "a middle-aged woman", "a girl", "Lance", "a scientist", "a scientist", "a rocker", "a swimmer",
    "a Safari Zone worker", "the gym guide", "an old man", "a clerk", "the fishing guru", "an old woman",
    "the nurse", "the link receptionist", "the Silph president", "a Silph worker", "the warden",
    "the captain", "a fisher", "Koga", "a guard", "a guard", "Mom", "a balding man", "a little boy",
    "a kid with a Game Boy", "a kid with a Game Boy", "a Clefairy", "Agatha", "Bruno", "Lorelei", "a Seel",
    "a Poké Ball", "a fossil", "a boulder", "a paper", "a Pokédex", "a clipboard", "a Snorlax",
    "an old amber", "an old amber", "a sleeping man", "a sleeping man", "a sleeping man"]


def map_name(map_id: int) -> str:
    return (NAMES[map_id] if map_id < len(NAMES) else "") or f"map {map_id}"


def position(game) -> tuple[int, int]:
    return game.memory(X), game.memory(Y)


def warps(game) -> list[tuple[int, int, int]]:
    """This map's exits: (x, y, destination map)."""
    return [(game.memory(WARPS + 4 * i + 1), game.memory(WARPS + 4 * i), game.memory(WARPS + 4 * i + 3))
            for i in range(min(game.memory(NUMBER_OF_WARPS), 32))]


def people(game) -> list[tuple[str, int, int]]:
    """Who and what stands on this map, on screen or not: (name, x, y). The story's hidden ones
    (Oak before he walks in, a Poké Ball already taken) are left out."""
    m, hidden = game.memory, set()
    for i in range(16):
        sprite, flag = m(MISSABLE_LIST + 2 * i), m(MISSABLE_LIST + 2 * i + 1)
        if sprite == 0xFF:
            break
        if m(MISSABLE_FLAGS + flag // 8) >> (flag % 8) & 1:
            hidden.add(sprite)
    found = []
    for n in range(1, min(m(NUMBER_OF_SPRITES), 15) + 1):
        picture = m(SPRITES + 16 * n)
        if picture and n not in hidden:
            name = PEOPLE[picture] if picture < len(PEOPLE) else "someone"
            found.append((name, m(MORE_SPRITE_DATA + 16 * n + 5) - 4, m(MORE_SPRITE_DATA + 16 * n + 4) - 4))
    return found


def places(game) -> dict[str, tuple[str, int, int]]:
    """What go_to can aim at: people and things by name (with where, when there are several of
    them), and the ways to other maps, the nearest of each: name -> (kind, x, y)."""
    found, spots = people(game), {}
    names = [name for name, _, _ in found]
    for name, x, y in found:
        spots[name if names.count(name) == 1 else f"{name} at x {x}, y {y}"] = ("person", x, y)
    (px, py), last = position(game), game.memory(LAST_MAP)
    for x, y, to in sorted(warps(game), key=lambda w: abs(w[0] - px) + abs(w[1] - py)):
        spots.setdefault(f"the way out to {map_name(last)}" if to == OUTSIDE else f"the way to {map_name(to)}",
                         ("exit", x, y))
    return spots


def relative(dx: int, dy: int) -> str:
    """ "4 left and 1 down": directions a small model doesn't have to work out from coordinates."""
    ways = []
    if dx:
        ways.append(f"{abs(dx)} {'right' if dx > 0 else 'left'}")
    if dy:
        ways.append(f"{abs(dy)} {'down' if dy > 0 else 'up'}")
    return " and ".join(ways) or "where you stand"


def state(game) -> str:
    """Where the player is, the ways out of this map, who and what is here, and how the team is
    doing, for the planner. The 9b couldn't tell where Oak was from the picture (he was off the
    top of the screen) and stopped short: positions from memory, with plain directions."""
    m, (x, y), here = game.memory, position(game), game.memory(MAP)
    exits = "; ".join(f"x {wx}, y {wy} ({relative(wx - x, wy - y)}) to "
                      f"{'outside, ' + map_name(m(LAST_MAP)) if to == OUTSIDE else map_name(to)}"
                      for wx, wy, to in warps(game))
    near = sorted(people(game), key=lambda p: abs(p[1] - x) + abs(p[2] - y))[:10]
    here_too = "; ".join(f"{name} at x {px}, y {py} ({relative(px - x, py - y)})" for name, px, py in near)
    inside = " You're inside: leave_building gets you outside from anywhere in here." if here > LAST_OUTDOOR_MAP and exits else ""
    hp, max_hp = m(LEAD_HP) << 8 | m(LEAD_HP + 1), m(LEAD_MAX_HP) << 8 | m(LEAD_MAX_HP + 1)
    team = f"{m(PARTY_COUNT)} Pokémon, the first level {m(LEAD_LEVEL)} with {hp}/{max_hp} HP" if m(PARTY_COUNT) else "No Pokémon yet"
    return (f"In {map_name(here)} at x {x}, y {y} (x grows to the right, y downward). Exits: {exits or 'none'}."
            f" People and things here: {here_too or 'none'}."
            f"{inside} {BATTLE.get(m(IN_BATTLE), 'in a battle').capitalize()}. {team}. "
            f"Badges: {bin(m(BADGES)).count('1')}.")


def step(game, direction: str) -> bool:
    """One tile that way; False if something's in the way. The first tap may only turn the player."""
    before = position(game)
    for _ in range(2):
        game.press(direction)
        game.wait(0.3)  # one step takes about 16 frames
        if position(game) != before:
            return True
    return False


def first_move(start, target, width, height, walls, avoid) -> str | None:
    """The first direction of the shortest way from start to target (breadth-first), going around
    known walls and other exits; None if there's no way."""
    came_from = {start: None}
    queue = deque([start])
    while queue and target not in came_from:
        cell = queue.popleft()
        for direction, (dx, dy) in DIRECTIONS.items():
            nxt = (cell[0] + dx, cell[1] + dy)
            if (0 <= nxt[0] < width and 0 <= nxt[1] < height and nxt not in came_from
                    and (cell, direction) not in walls and (nxt == target or nxt not in avoid)):
                came_from[nxt] = (cell, direction)
                queue.append(nxt)
    if target not in came_from:
        return None
    cell = target
    while came_from[cell][0] != start:
        cell = came_from[cell][0]
    return came_from[cell][1]


def steps_away(game, start: tuple[int, int], blocked: set) -> dict[tuple[int, int], int]:
    """How many steps every tile is from start, going around blocked ones (walls aren't known yet)."""
    width, height = 2 * game.memory(MAP_WIDTH), 2 * game.memory(MAP_HEIGHT)
    away, queue = {start: 0}, deque([start])
    while queue:
        cell = queue.popleft()
        for dx, dy in DIRECTIONS.values():
            nxt = (cell[0] + dx, cell[1] + dy)
            if 0 <= nxt[0] < width and 0 <= nxt[1] < height and nxt not in away and nxt not in blocked:
                away[nxt] = away[cell] + 1
                queue.append(nxt)
    return away


def walk_to(game, target: tuple[int, int], avoid: set) -> bool:
    """Walks to target on this map, learning walls, furniture and people by bumping into them (the
    room's layout isn't read). True when there, or when a step took the player to another map."""
    start_map, walls = game.memory(MAP), set()
    width, height = 2 * game.memory(MAP_WIDTH), 2 * game.memory(MAP_HEIGHT)  # blocks are 2x2 steps
    for _ in range(100):
        here = position(game)
        if here == target or game.memory(MAP) != start_map:
            return True
        direction = first_move(here, target, width, height, walls, avoid)
        if direction is None:
            return False
        if not step(game, direction):
            walls.add((here, direction))
    return False


def through(game, exit_xy: tuple[int, int], here: int) -> None:
    """Through the exit the player stands on: stairs work on stepping in, a doormat at the map's
    edge needs a push toward the edge, and an exit the player was already standing on (arrived
    there) needs stepping off and back on. Waits out the fade to the next map."""
    width, height = 2 * game.memory(MAP_WIDTH), 2 * game.memory(MAP_HEIGHT)
    x, y = exit_xy
    edge = "down" if y == height - 1 else "up" if y == 0 else "left" if x == 0 else "right" if x == width - 1 else None
    for _ in range(3):
        game.wait(0.8)
        if game.memory(MAP) != here:
            return
        if edge:
            game.press(edge)
    for off, back in (("down", "up"), ("left", "right"), ("up", "down"), ("right", "left")):
        if game.memory(MAP) != here:
            return
        if step(game, off):
            step(game, back)
            game.wait(0.8)


@skill("leave the building you're in: walks to the way out (taking the stairs down first if needed) and steps outside", seconds=90)
def leave_building(game):
    game.press("b", "b")  # close a text box or the menu first
    for _ in range(5):  # floor by floor
        here = game.memory(MAP)
        if here <= LAST_OUTDOOR_MAP:
            return f"outside, in {map_name(here)}"
        exits = warps(game)
        if not exits:
            return f"found no exits in {map_name(here)}"
        x, y = position(game)
        out = [w for w in exits if w[2] == OUTSIDE] or exits  # no door out on this floor: the stairs
        target = min(out, key=lambda w: abs(w[0] - x) + abs(w[1] - y))[:2]
        if not walk_to(game, target, {w[:2] for w in exits}):
            return f"couldn't find a way to the exit at x {target[0]}, y {target[1]} in {map_name(here)}"
        if game.memory(MAP) == here:
            through(game, target, here)
        if game.memory(MAP) == here:
            return f"reached the exit at x {target[0]}, y {target[1]}, but it didn't lead anywhere"
    here = game.memory(MAP)
    return f"outside, in {map_name(here)}" if here <= LAST_OUTDOOR_MAP else f"still inside, in {map_name(here)}"


@skill("walk next to someone or something and face them (then A talks to them or picks it up), or "
       "walk through a door, stairs or exit; it finds the way around walls and people by itself. Only "
       "for someone or something the goal or chat names: a direction (\"go left\") is the walk skills",
       seconds=60, targets=lambda game: list(places(game)))
def go_to(game, target):
    """The owner's 9b stopped 5 tiles short of Oak: it couldn't see him, nor count tiles to him."""
    game.press("b", "b")  # close a text box or the menu first
    for _ in range(3):  # people walk around: aim again if they moved away
        spots = places(game)
        if target not in spots:  # "a girl at x 1, y 9" walked on: the nearest one of that name
            same = [t for t in spots if t.split(" at x ")[0] == target.split(" at x ")[0]]
            if not same:
                return f"{target} isn't here"
            x, y = position(game)
            target = min(same, key=lambda t: abs(spots[t][1] - x) + abs(spots[t][2] - y))
        kind, tx, ty = spots[target]
        here, exits = game.memory(MAP), {w[:2] for w in warps(game)}
        if kind == "exit":
            if not walk_to(game, (tx, ty), exits - {(tx, ty)}):
                return f"couldn't find a way to {target}"
            if game.memory(MAP) == here:
                through(game, (tx, ty), here)
            return (f"went through to {map_name(game.memory(MAP))}" if game.memory(MAP) != here
                    else f"reached {target}, but it didn't lead anywhere")
        taken = exits | {(px, py) for _, px, py in people(game)}
        away = steps_away(game, position(game), taken)  # the near side, not round the back of a table
        sides = sorted((s for s in ((tx + dx, ty + dy) for dx, dy in DIRECTIONS.values()) if s in away), key=away.get)
        if not any(walk_to(game, side, taken) for side in sides):
            return f"couldn't find a way next to {target}"
        if game.memory(MAP) != here:
            return f"went through to {map_name(game.memory(MAP))} on the way"
        (x, y), (tx, ty) = position(game), places(game).get(target, (kind, tx, ty))[1:]
        if abs(tx - x) + abs(ty - y) == 1:
            game.press(next(d for d, (dx, dy) in DIRECTIONS.items() if (x + dx, y + dy) == (tx, ty)))
            game.wait(0.3)
            return f"next to {target} and facing them: A talks to them or picks it up"
    return f"couldn't stay next to {target}: they keep walking away"


@skill("run from a wild battle: picks RUN and presses A through the text until the battle is over", seconds=15)
def run_away(game):
    if game.memory(IN_BATTLE) != 1:
        return "not in a wild battle"
    while game.memory(IN_BATTLE):
        game.press("down", "right", "a")  # RUN is the bottom right of FIGHT / PKMN / ITEM / RUN
        game.wait(1.5)
        game.press("a")  # "Got away safely!" or "Can't escape!"
        game.wait(0.5)
    return "got away"


def _walk(game, direction: str) -> str:
    """One tile, turning first if needed: the owner's 9b wrote "walk up 5" as walk_up five times."""
    here = game.memory(MAP)
    if not step(game, direction):
        x, y = position(game)
        return f"blocked: something is in the way {direction} of x {x}, y {y}"
    game.wait(0.1)
    if game.memory(MAP) != here:
        game.wait(0.8)  # a door or the stairs fading to the next map
        return f"went through to {map_name(game.memory(MAP))}"
    x, y = position(game)
    doors = {w[:2] for w in warps(game) if w[2] == OUTSIDE}
    return f"now at x {x}, y {y}" + (" (on the way out: leave_building goes through it)" if (x, y) in doors else "")


@skill("one tile up (y gets smaller), turning first if needed; repeat it to walk further", seconds=3)
def walk_up(game):
    return _walk(game, "up")


@skill("one tile down (y gets bigger), turning first if needed; repeat it to walk further", seconds=3)
def walk_down(game):
    return _walk(game, "down")


@skill("one tile left (x gets smaller), turning first if needed; repeat it to walk further", seconds=3)
def walk_left(game):
    return _walk(game, "left")


@skill("one tile right (x gets bigger), turning first if needed; repeat it to walk further", seconds=3)
def walk_right(game):
    return _walk(game, "right")


def _walk_far(game, direction: str) -> str:
    """One way until something stops the player: "go all the way left" took the 9b a decision per
    tile, about 4 s each."""
    for moved in range(30):
        ended = _walk(game, direction)
        if not ended.startswith("now at") or "on the way out" in ended:
            return f"walked {moved} tiles, then {ended}" if moved else ended
    return f"walked 30 tiles, {ended}"


@skill("walk up until something blocks the way (a wall, a person, the map's end), a door or the way out", seconds=30)
def walk_up_all_the_way(game):
    return _walk_far(game, "up")


@skill("walk down until something blocks the way (a wall, a person, the map's end), a door or the way out", seconds=30)
def walk_down_all_the_way(game):
    return _walk_far(game, "down")


@skill("walk left until something blocks the way (a wall, a person, the map's end), a door or the way out", seconds=30)
def walk_left_all_the_way(game):
    return _walk_far(game, "left")


@skill("walk right until something blocks the way (a wall, a person, the map's end), a door or the way out", seconds=30)
def walk_right_all_the_way(game):
    return _walk_far(game, "right")
