"""Pokémon Red skills for AI mode ([game].skills): the game's state read from the emulator's
memory, and routines that play on their own. RAM addresses come from the pret/pokered
disassembly (wram.asm). How skills work: twitchplayeragent/agent.py."""

from collections import deque

from twitchplayeragent.agent import skill

MAP, Y, X, LAST_MAP, MAP_HEIGHT, MAP_WIDTH = 0xD35E, 0xD361, 0xD362, 0xD365, 0xD368, 0xD369
NUMBER_OF_WARPS, WARPS = 0xD3AE, 0xD3AF  # then 4 bytes a warp: y, x, destination warp, destination map
IN_BATTLE, PARTY_COUNT, BADGES = 0xD057, 0xD163, 0xD356
LEAD_HP, LEAD_LEVEL, LEAD_MAX_HP = 0xD16C, 0xD18C, 0xD18D  # the first Pokémon in the party
OUTSIDE = 0xFF  # a warp to "the last map": out of a building
LAST_OUTDOOR_MAP = 36  # towns are maps 0-10, routes 12-36; buildings and caves come after
BATTLE = {0: "not in a battle", 1: "in a wild battle", 2: "in a trainer battle"}
DIRECTIONS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
NAMES = ["Pallet Town", "Viridian City", "Pewter City", "Cerulean City", "Lavender Town", "Vermilion City",
         "Celadon City", "Fuchsia City", "Cinnabar Island", "Indigo Plateau", "Saffron City", "", *[
             f"Route {n}" for n in range(1, 26)], "Red's house 1F", "Red's house 2F", "Blue's house",
         "Professor Oak's lab"]


def map_name(map_id: int) -> str:
    return (NAMES[map_id] if map_id < len(NAMES) else "") or f"map {map_id}"


def position(game) -> tuple[int, int]:
    return game.memory(X), game.memory(Y)


def warps(game) -> list[tuple[int, int, int]]:
    """This map's exits: (x, y, destination map)."""
    return [(game.memory(WARPS + 4 * i + 1), game.memory(WARPS + 4 * i), game.memory(WARPS + 4 * i + 3))
            for i in range(min(game.memory(NUMBER_OF_WARPS), 32))]


def relative(dx: int, dy: int) -> str:
    """ "4 left and 1 down": directions a small model doesn't have to work out from coordinates."""
    ways = []
    if dx:
        ways.append(f"{abs(dx)} {'right' if dx > 0 else 'left'}")
    if dy:
        ways.append(f"{abs(dy)} {'down' if dy > 0 else 'up'}")
    return " and ".join(ways) or "where you stand"


def state(game) -> str:
    """Where the player is, the ways out of this map, and how the team is doing, for the planner."""
    m, (x, y), here = game.memory, position(game), game.memory(MAP)
    exits = "; ".join(f"x {wx}, y {wy} ({relative(wx - x, wy - y)}) to "
                      f"{'outside, ' + map_name(m(LAST_MAP)) if to == OUTSIDE else map_name(to)}"
                      for wx, wy, to in warps(game))
    inside = " You're inside: leave_building gets you outside from anywhere in here." if here > LAST_OUTDOOR_MAP and exits else ""
    hp, max_hp = m(LEAD_HP) << 8 | m(LEAD_HP + 1), m(LEAD_MAX_HP) << 8 | m(LEAD_MAX_HP + 1)
    team = f"{m(PARTY_COUNT)} Pokémon, the first level {m(LEAD_LEVEL)} with {hp}/{max_hp} HP" if m(PARTY_COUNT) else "No Pokémon yet"
    return (f"In {map_name(here)} at x {x}, y {y} (x grows to the right, y downward). Exits: {exits or 'none'}."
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


def go_to(game, target: tuple[int, int], avoid: set) -> bool:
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
        if not go_to(game, target, {w[:2] for w in exits}):
            return f"couldn't find a way to the exit at x {target[0]}, y {target[1]} in {map_name(here)}"
        if game.memory(MAP) == here:
            through(game, target, here)
        if game.memory(MAP) == here:
            return f"reached the exit at x {target[0]}, y {target[1]}, but it didn't lead anywhere"
    here = game.memory(MAP)
    return f"outside, in {map_name(here)}" if here <= LAST_OUTDOOR_MAP else f"still inside, in {map_name(here)}"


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
    """Taps a direction until the player stops moving (a wall, a person), goes to another map, or
    stands on a way outside (a doormat only works with a push toward the map's edge)."""
    start_map, moved = game.memory(MAP), 0
    doors = {w[:2] for w in warps(game) if w[2] == OUTSIDE}
    while moved < 12 and step(game, direction):
        moved += 1
        if game.memory(MAP) != start_map:
            break
        if position(game) in doors:
            x, y = position(game)
            return f"walked {moved} tiles and stopped on the way out at x {x}, y {y}: leave_building goes through it"
    game.wait(0.8)  # a door or the stairs may still be fading to the next map
    if game.memory(MAP) != start_map:
        return f"went through to {map_name(game.memory(MAP))} after {moved} tiles"
    return f"walked {moved} tiles" + ("" if moved == 12 else ", then something blocked the way")


@skill("walk up (y gets smaller) until something blocks the way, up to 12 tiles", seconds=10)
def walk_up(game):
    return _walk(game, "up")


@skill("walk down (y gets bigger) until something blocks the way, up to 12 tiles", seconds=10)
def walk_down(game):
    return _walk(game, "down")


@skill("walk left (x gets smaller) until something blocks the way, up to 12 tiles", seconds=10)
def walk_left(game):
    return _walk(game, "left")


@skill("walk right (x gets bigger) until something blocks the way, up to 12 tiles", seconds=10)
def walk_right(game):
    return _walk(game, "right")
