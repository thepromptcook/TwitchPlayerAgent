"""Where things are and how to get there. Every map's edges and warps come from the cartridge's map
headers (pret/pokered: MapHeaderPointers at $01AE, MapHeaderBanks at $C23D), so a route across maps
is planned before walking. The current map's walls come from memory: its blocks (wOverworldMap,
with the 3-block border where the next map's edge is loaded), the tileset's block layouts (in the
cartridge) and its list of walkable tiles, checked on the bottom-left tile of each 2x2 step as the
game does. Anything it still bumps into (a tile pair in a cave) is learned on the way."""

from __future__ import annotations

import functools
import heapq
import logging
from collections import deque
from dataclasses import dataclass

from .data import MAPS
from .ram import (DIRECTIONS, GRASS_RATE, GRASS_TILE, LAST_MAP, MAP, MAP_HEIGHT, MAP_WIDTH, OUTSIDE, OVERWORLD_MAP, TALK_OVER,
                  TILESET, TILESET_BANK, TILESET_BLOCKS, TILESET_WALKABLE, facing, in_battle, people, pointer,
                  position, scene, screen_text, signs, text_up, warps)

HEADER_POINTERS, HEADER_BANKS, TILESETS = 0x01AE, 0xC23D, 0xC7BE  # tileset headers: 12 bytes each
OUTDOORS = range(0x25)  # towns and routes
LEDGES = {  # data/tilesets/ledge_tiles.asm: (direction, tile stood on, ledge tile), overworld only, one way
    ("down", 0x2C, 0x37), ("down", 0x39, 0x36), ("down", 0x39, 0x37), ("left", 0x2C, 0x27), ("left", 0x39, 0x27),
    ("right", 0x2C, 0x0D), ("right", 0x2C, 0x1D), ("right", 0x39, 0x0D)}
OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}


log = logging.getLogger('twitchplayeragent.pokemon')


def rom_offset(bank: int, address: int) -> int:
    return address if address < 0x4000 else bank * 0x4000 + address - 0x4000


def map_name(number: int) -> str:
    return MAPS[number] if number < len(MAPS) and MAPS[number] else f"map {number}"


def map_number(name: str) -> int | None:
    wanted = " ".join(name.lower().replace("pokemon", "pokémon").split())
    return next((i for i, n in enumerate(MAPS) if n and n.lower() == wanted), None)


@dataclass
class Header:
    tileset: int
    width: int  # in steps
    height: int
    bank: int  # where its block layout is
    blocks: int
    edges: dict[str, tuple[int, int, int]]  # "up": (the map that edge leads to, y alignment, x alignment)
    warps: list[tuple[int, int, int, int]]  # x, y, map ($FF: back outside), arrival warp there


@functools.lru_cache(maxsize=2)
def headers(rom: bytes) -> dict[int, Header]:
    """Every map's header from the cartridge; {} when the cartridge doesn't look like Pokémon Red
    or Blue (Pallet Town must be 10x9 blocks with Route 1 to the north)."""
    found = {}
    for number, name in enumerate(MAPS):
        if not name:
            continue
        try:
            bank = rom[HEADER_BANKS + number]
            start = rom[HEADER_POINTERS + 2 * number] | rom[HEADER_POINTERS + 2 * number + 1] << 8

            def at(k: int) -> int:
                return rom[rom_offset(bank, start + k)]

            bits, k, edges = at(9), 10, {}
            for d, bit in (("up", 8), ("down", 4), ("left", 2), ("right", 1)):
                if bits & bit:  # the connection: map, strips, length, width, then the alignments
                    edges[d] = (at(k), at(k + 7), at(k + 8))
                    k += 11
            objects = at(k) | at(k + 1) << 8

            def ob(j: int) -> int:
                return rom[rom_offset(bank, objects + j)]

            found[number] = Header(at(0), 2 * at(2), 2 * at(1), bank, at(3) | at(4) << 8, edges,
                                   [(ob(3 + 4 * i), ob(2 + 4 * i), ob(5 + 4 * i), ob(4 + 4 * i)) for i in range(ob(1))])
        except IndexError:
            continue
    pallet = found.get(0)
    if pallet is None or (pallet.width, pallet.height) != (20, 18) or pallet.edges.get("up", (0,))[0] != 12:
        return {}
    return found


class Walls:
    """A map's walls: a step is open when the bottom-left of its 2x2 tiles is in the tileset's list
    of walkable tiles, as the game itself checks."""

    tileset = 0
    width = height = 0
    grass = 0xFF
    open_tiles: set[int] = set()
    talk_over: set[int] = set()
    tiles: dict[tuple[int, int], int] = {}

    def lay(self, rom: bytes, bank: int, layouts: int, block_at, blocks_wide: int, blocks_high: int, border: int) -> None:
        """Fills `tiles` from the blocks (`block_at(bx, by)`) and the tileset's 4x4-tile layouts."""
        self.tiles = {}
        for by in range(-border, blocks_high + border):
            for bx in range(-border, blocks_wide + border):
                base = rom_offset(bank, layouts + 16 * block_at(bx, by))
                for sy in (0, 1):
                    for sx in (0, 1):
                        self.tiles[(2 * bx + sx, 2 * by + sy)] = rom[base + (2 * sy + 1) * 4 + 2 * sx]

    def inside(self, cell: tuple[int, int]) -> bool:
        return 0 <= cell[0] < self.width and 0 <= cell[1] < self.height

    def open(self, cell: tuple[int, int]) -> bool:
        return self.tiles.get(cell) in self.open_tiles

    def moves(self, cell: tuple[int, int]):
        """(direction, where it lands) for each way out of a step: one step, or down a ledge."""
        for d, (dx, dy) in DIRECTIONS.items():
            nxt = (cell[0] + dx, cell[1] + dy)
            if self.tileset == 0 and (d, self.tiles.get(cell), self.tiles.get(nxt)) in LEDGES:
                yield d, (nxt[0] + dx, nxt[1] + dy), True  # a jump down the ledge, one way
            else:
                yield d, nxt, False

    def reach(self, starts: set, avoid: set = frozenset()) -> set:
        """Every step that can be walked to from `starts` inside the map, not through `avoid`."""
        seen, todo = set(starts), deque(starts)
        while todo:
            cell = todo.popleft()
            for _, nxt, _ in self.moves(cell):
                if nxt not in seen and nxt not in avoid and self.inside(nxt) and self.open(nxt):
                    seen.add(nxt)
                    todo.append(nxt)
        return seen

    def beyond(self, direction: str) -> set[tuple[int, int]]:
        """The open steps just past an edge: walking onto one crosses into the next map."""
        w, h = self.width, self.height
        line = {"up": [(x, -1) for x in range(w)], "down": [(x, h) for x in range(w)],
                "left": [(-1, y) for y in range(h)], "right": [(w, y) for y in range(h)]}[direction]
        return {cell for cell in line if self.open(cell)}

    def edge(self, direction: str) -> set[tuple[int, int]]:
        """The open steps along an edge, inside the map."""
        w, h = self.width, self.height
        line = {"up": [(x, 0) for x in range(w)], "down": [(x, h - 1) for x in range(w)],
                "left": [(0, y) for y in range(h)], "right": [(w - 1, y) for y in range(h)]}[direction]
        return {cell for cell in line if self.open(cell)}

    def path(self, start, goals, avoid=frozenset(), blocked=frozenset(), costly=frozenset()) -> list[str] | None:
        """Directions to the cheapest goal: around walls, people and `avoid`, never along a move
        that bumped (`blocked`), down ledges (one way); tall grass costs more (wild battles), and a
        step in `costly` far more (through as few people as can be). A goal needn't look walkable (a
        door), and may be just past the map's edge."""
        best, came, todo = {start: 0}, {start: None}, [(0, start)]
        while todo:
            cost, cell = heapq.heappop(todo)
            if cell in goals:
                steps = []
                while came[cell] is not None:
                    cell, d = came[cell]
                    steps.append(d)
                return steps[::-1]
            if cost > best[cell]:
                continue
            for d, nxt, jump in self.moves(cell):
                if (cell, d) in blocked or (nxt in avoid and nxt not in goals):
                    continue
                if nxt not in goals and not (self.open(nxt) and self.inside(nxt)):
                    continue
                total = cost + 1 + (3 if self.tiles.get(nxt) == self.grass else 0) + (1000 if nxt in costly else 0)
                if total < best.get(nxt, 1 << 30):
                    best[nxt], came[nxt] = total, (cell, d)
                    heapq.heappush(todo, (total, nxt))
        return None


class Grid(Walls):
    """The current map's walls from memory: its blocks in wOverworldMap, with the 3-block border
    where the next map's edge is loaded (so paths can cross into it), and its tileset's lists."""

    def __init__(self, game) -> None:
        m, rom = game.memory, game.rom
        self.map, self.tileset = m(MAP), m(TILESET)
        blocks_wide, blocks_high = m(MAP_WIDTH), m(MAP_HEIGHT)
        self.width, self.height = 2 * blocks_wide, 2 * blocks_high
        walkable = pointer(game, TILESET_WALKABLE)
        self.open_tiles = set()
        for i in range(0x180):  # PyBoy's own Pokémon helper reads this list the same way
            tile = rom[walkable + i] if walkable + i < 0x4000 else m(walkable + i)
            if tile == 0xFF:
                break
            self.open_tiles.add(tile)
        self.grass = m(GRASS_TILE)
        if self.grass != 0xFF:
            self.open_tiles.add(self.grass)
        self.talk_over = {m(TALK_OVER + i) for i in range(3)} - {0xFF}
        stride = blocks_wide + 6
        self.lay(rom, m(TILESET_BANK), pointer(game, TILESET_BLOCKS),
                 lambda bx, by: m(OVERWORLD_MAP + (by + 3) * stride + bx + 3), blocks_wide, blocks_high, 3)


class MapWalls(Walls):
    """Any map's walls from the cartridge alone (its header's blocks, its tileset's lists), to plan
    routes through maps before getting there."""

    def __init__(self, rom: bytes, h: Header) -> None:
        t = TILESETS + 12 * h.tileset
        self.tileset, self.width, self.height = h.tileset, h.width, h.height
        walkable, self.grass = rom[t + 5] | rom[t + 6] << 8, rom[t + 10]
        self.open_tiles = set()
        for i in range(0x180):
            if rom[walkable + i] == 0xFF:
                break
            self.open_tiles.add(rom[walkable + i])
        if self.grass != 0xFF:
            self.open_tiles.add(self.grass)
        wide = h.width // 2
        self.lay(rom, rom[t], rom[t + 1] | rom[t + 2] << 8,
                 lambda bx, by: rom[rom_offset(h.bank, h.blocks + by * wide + bx)], wide, h.height // 2, 0)


@functools.lru_cache(maxsize=512)
def map_walls(rom: bytes, number: int) -> MapWalls | None:
    """None when the tileset table or its walkable list isn't where Pokémon Red keeps them
    (the overworld's grass tile is $52), and then routes assume every exit can be reached."""
    h = headers(rom).get(number)
    t = TILESETS + 12 * (h.tileset if h else 0)
    if h is None or rom[TILESETS + 10] != 0x52 or (rom[t + 5] | rom[t + 6] << 8) >= 0x4000:
        return None
    return MapWalls(rom, h)


def resolve(rom: bytes, number: int, to: int) -> int | None:
    """Where a warp leads: $FF (back outside) means the outdoor map with a warp into this one."""
    if to != OUTSIDE:
        return to
    sources = [n for n, h in headers(rom).items() if any(w[2] == number for w in h.warps)]
    return next((s for s in sources if s in OUTDOORS), sources[0] if sources else None)


def arrive(d: str, cell: tuple[int, int], y_align: int, x_align: int) -> tuple[int, int]:
    """Where crossing an edge from `cell` lands in the next map (home/overworld.asm, CheckMapConnections):
    north/south, y becomes the alignment and x moves by the other; west/east the other way round."""
    x, y = cell
    signed = lambda v: v - 256 if v > 127 else v
    if d in ("up", "down"):
        return signed((x + x_align) & 0xFF), y_align
    return x_align, signed((y + y_align) & 0xFF)


def exits_from(rom: bytes, number: int, walls: Walls, starts: set, last_map: int | None = None):
    """The ways out of a map that can be walked to from `starts`: [(hop, next map, arrival)], hop
    ("edge", direction) or ("warp", x, y); arrival says where in the next map one comes in: a
    warp there, or the steps an edge crossing lands on (Route 4's halves are apart: Mt. Moon)."""
    h = headers(rom)[number]
    doors = {(x, y) for x, y, _, _ in h.warps}
    reached = walls.reach(starts, doors - starts) if walls else None
    found = []
    for d, (to, y_align, x_align) in h.edges.items():
        if reached is None:
            found.append((("edge", d), to, ("edge", OPPOSITE[d])))
            continue
        there = map_walls(rom, to)
        lands = frozenset(arrive(d, cell, y_align, x_align) for cell in walls.edge(d) & reached)
        lands = frozenset(c for c in lands if there is None or there.open(c))
        if lands:
            found.append((("edge", d), to, ("cells", lands)))
    for x, y, to, arrival in h.warps:
        near = {(x + dx, y + dy) for dx, dy in DIRECTIONS.values()} | {(x, y)}
        lead = last_map if to == OUTSIDE and last_map is not None else resolve(rom, number, to)
        if lead is not None and (reached is None or near & reached):
            found.append((("warp", x, y), lead, ("warp", arrival)))
    return found


@functools.lru_cache(maxsize=4096)
def _exits_after(rom: bytes, number: int, arrival: tuple):
    walls, h = map_walls(rom, number), headers(rom).get(number)
    if h is None:
        return []
    if arrival[0] == "warp":
        starts = {h.warps[arrival[1]][:2]} if arrival[1] < len(h.warps) else set()
    elif arrival[0] == "cells":
        starts = set(arrival[1])
    else:  # an edge, where the walls couldn't be read: anywhere along it
        starts = walls.edge(arrival[1]) if walls else set()
    if walls is not None and not starts:
        return []
    return exits_from(rom, number, walls, starts)


def route(rom: bytes, here: int, starts_here: list, goal: int) -> list[tuple[tuple, int]] | None:
    """The hops from here to the goal map, fewest maps first: [(hop, map it leads to)]. Only ways
    that can be walked: Route 2's north half and south half meet only through Viridian Forest."""
    todo = deque()
    came: dict = {}
    for hop, to, arrival in starts_here:
        node = (to, arrival)
        if node not in came:
            came[node] = (None, hop, to)
            todo.append(node)
    while todo:
        node = todo.popleft()
        if node[0] == goal:
            hops = []
            while node is not None:
                before, hop, to = came[node]
                hops.append((hop, to))
                node = before
            return hops[::-1]
        for hop, to, arrival in _exits_after(rom, *node):
            nxt = (to, arrival)
            if nxt not in came:
                came[nxt] = (node, hop, to)
                todo.append(nxt)
    return None


def ways_out(game) -> list:
    """This map's exits the player can walk to now: [(hop, next map, arrival)]."""
    grid = Grid(game)
    return exits_from(game.rom, grid.map, grid, {position(game)}, game.memory(LAST_MAP))


def nearest(game, wanted) -> list[int]:
    """The maps whose name `wanted(name)` accepts, e.g. Pokémon Centers, closest (fewest hops) first."""
    here, starts = game.memory(MAP), ways_out(game)
    return [n for _, n in sorted((len(r), n) for n, name in enumerate(MAPS) if name and wanted(name) and n != here
                                 for r in [route(game.rom, here, starts, n)] if r is not None)]


def wild_cells(game) -> set[tuple[int, int]]:
    """Where wild Pokémon come out that you can walk to from here: tall grass, or anywhere in a
    cave (a map with wild Pokémon and no grass); none where none live (wGrassRate 0)."""
    if not game.memory(GRASS_RATE):
        return set()
    grid, doors = Grid(game), {(x, y) for x, y, _ in warps(game)}
    reach = grid.reach({position(game)}, doors)
    grass = {c for c in reach if grid.tiles.get(c) == grid.grass}
    return (grass or reach) - doors


def interrupted(game) -> str:
    """Why walking can't go on right now ("" when it can)."""
    if in_battle(game):
        return "a battle started"
    if text_up(game):
        return f"text on screen: {screen_text(game)[:200]}"
    if scene(game):
        return "a scene is playing"
    return ""


def step(game, direction: str) -> bool:
    """One step. A tap toward another way only turns the player, so turn first. True when the
    player moved (or went to another map)."""
    before = (game.memory(MAP), position(game))
    if facing(game) != direction:
        game.press(direction)
        game.wait(0.15)
        if (game.memory(MAP), position(game)) != before:
            game.wait(0.25)
            return True
    game.press(direction)
    for _ in range(20):  # a step takes ~0.27 s; a jump down a ledge longer
        game.wait(0.05)
        if (game.memory(MAP), position(game)) != before:
            game.wait(0.25)  # let the step finish: a press in the middle of one is lost
            return True
    return False


def run(game, direction: str, tiles: int) -> int:
    """Walks a straight stretch holding the direction, as a player does (tapping stops on every
    tile): released once the player is a tile short, since a step under way finishes by itself.
    Ends early at a battle, text or a bump. How many tiles it moved."""
    speed = getattr(game.backend, "speed", 1)
    if tiles < 2 or not 1 <= speed <= 4:  # far above real time, letting go a tile early comes too late
        return int(step(game, direction))
    if facing(game) != direction:  # a tap first only turns
        game.press(direction)
        game.wait(0.1)
    here, start = game.memory(MAP), position(game)
    moved = lambda: abs(position(game)[0] - start[0]) + abs(position(game)[1] - start[1])
    try:
        game.hold({direction: 1})
    except NotImplementedError:
        return int(step(game, direction))
    still, last = 0, start
    try:
        while moved() < tiles - 1 and game.memory(MAP) == here and still < 15 and not interrupted(game):
            game.wait(0.02)
            still = 0 if position(game) != last else still + 1
            last = position(game)
    finally:
        game.hold({})
    game.wait(0.2)  # the step under way ends
    if moved() < tiles and game.memory(MAP) == here and not interrupted(game) and moved() == tiles - 1:
        step(game, direction)  # the game moved the player at the start of a step: one more tap
    return moved()


def walk_to(game, goals: set, avoid: set = frozenset(), tries: int = 300) -> str:
    """Walks until on one of the goals or in another map: "" then, else why it stopped."""
    goals = set(goals)
    if not goals:
        return "nowhere to go"
    start_map, blocked, grid = game.memory(MAP), set(), Grid(game)
    for _ in range(tries):
        if game.memory(MAP) != start_map or position(game) in goals:
            return ""
        why = interrupted(game)
        if why:
            return why
        here = position(game)
        crowd = {(x, y) for _, x, y in people(game)} - goals
        directions = grid.path(here, goals, set(avoid) | crowd, blocked)
        if not directions:
            return "no way there from here" + in_the_way(game, grid, here,
                                                          grid.path(here, goals, set(avoid), blocked, crowd))
        straight, cell = 0, here  # the same way, no ledge to jump, then hold it down
        for d in directions:
            nxt, jump = next((n, j) for way, n, j in grid.moves(cell) if way == d)
            if d != directions[0] or jump:
                break
            straight, cell = straight + 1, nxt
        if not run(game, directions[0], max(straight, 1)):
            blocked.add((here, directions[0]))
    return "took too long"


def in_the_way(game, grid, start: tuple[int, int], directions) -> str:
    """Who stands on the way the walls would allow, through as few people as can be (": a fossil at
    x 13, y 6 in the way", not every trainer in the cave), so the AI reads what to deal with
    instead of a bare "no way"."""
    cells, cell = set(), start
    for d in directions or []:
        cell = next(n for way, n, _ in grid.moves(cell) if way == d)
        cells.add(cell)
    names = [f"{name} at x {x}, y {y}" for name, x, y in people(game) if (x, y) in cells]
    return f": {' and '.join(names)} in the way" if names else ""


def through(game, cell: tuple[int, int]) -> bool:
    """On a warp: stairs and doors take you on when stepped on; a doormat at the map's edge needs a
    push toward that edge; a warp you arrived on needs stepping off and back on."""
    here, (x, y) = game.memory(MAP), cell
    w, h = 2 * game.memory(MAP_WIDTH), 2 * game.memory(MAP_HEIGHT)
    edge = "down" if y == h - 1 else "up" if y == 0 else "left" if x == 0 else "right" if x == w - 1 else None
    for _ in range(3):
        game.wait(0.6)
        if game.memory(MAP) != here:
            return True
        if edge:
            game.press(edge)
    grid = Grid(game)
    others = {(wx, wy) for wx, wy, _ in warps(game)}
    for d, (dx, dy) in DIRECTIONS.items():
        off = (x + dx, y + dy)
        if grid.inside(off) and grid.open(off) and off not in others and step(game, d):
            step(game, OPPOSITE[d])
            game.wait(0.8)
            break
    return game.memory(MAP) != here


CLOSED: dict = {}  # (map, exit) -> who stands in the way (Mt. Moon's fossils), for one travel_to: its
# walk restarts after each battle on the way, and must remember


def travel(game, goal: int) -> str:
    """Walks map by map to another map, along ways the cartridge's maps say can be walked."""
    if not headers(game.rom):
        return "can't read the maps from this cartridge"
    said, said_before = None, None
    for _ in range(40):
        here = game.memory(MAP)
        if here != goal and here != said:
            log.info("  on the way to %s: in %s", map_name(goal), map_name(here))  # a long walk isn't silent
            said = here
        if here == goal:
            return f"arrived in {map_name(goal)} at x {position(game)[0]}, y {position(game)[1]}"
        who = [why for (m, _), why in CLOSED.items() if m == here]
        if here != said_before and who:  # back where people blocked the way: the detour leads nowhere
            return f"stopped in {map_name(here)}: {who[0] or 'people'} in the only way on (talk to them, or " \
                   "do what they're waiting for)"
        said_before = here
        hops = route(game.rom, here, [w for w in ways_out(game) if (here, w[0]) not in CLOSED], goal)
        if not hops:
            return f"no way from here in {map_name(here)} to {map_name(goal)} that I know of"
        hop, to = hops[0]
        if hop[0] == "edge":
            why = walk_to(game, Grid(game).beyond(hop[1]))
        else:  # a door: or its twin beside it, when only the twin can be walked onto (a gate's top exit)
            here_warps, grid = warps(game), Grid(game)
            leads = next((m for x, y, m in here_warps if (x, y) == hop[1:]), None)
            doors = {(x, y) for x, y, m in here_warps if m == leads and abs(x - hop[1]) + abs(y - hop[2]) <= 1}
            doors = {d for d in doors if grid.open(d)} or {hop[1:]}
            why = walk_to(game, doors, {(x, y) for x, y, _ in here_warps} - doors)
            if not why and game.memory(MAP) == here:
                through(game, position(game))
        if why.startswith("no way there from here") and game.memory(MAP) == here and (here, hop) not in CLOSED:
            CLOSED[(here, hop)] = why.removeprefix("no way there from here: ").removeprefix(
                "no way there from here").removesuffix(" in the way")  # the walls allow it, people don't: next best way
            continue
        if why:
            return f"stopped in {map_name(game.memory(MAP))} on the way to {map_name(goal)}: {why}"
        if game.memory(MAP) == here:
            return f"couldn't get from {map_name(here)} to {map_name(to)}"
        game.wait(0.6)  # the next map fades in
    return "took too long"


def places(game) -> dict[str, tuple[int, int]]:
    """Who and what talk_to can aim at: people and things by name (with where, when there are several),
    and signs."""
    found, spots = people(game), {}
    names = [name for name, _, _ in found]
    for name, x, y in found:
        spots[name if names.count(name) == 1 else f"{name} at x {x}, y {y}"] = (x, y)
    for x, y in signs(game):
        spots[f"the sign at x {x}, y {y}"] = (x, y)
    return spots


def go_next_to(game, target: tuple[int, int]) -> str:
    """Walks next to someone or something and faces it: beside it, or across a counter (a nurse, a
    clerk). "" when there."""
    grid = Grid(game)
    tx, ty = target
    stands = {}
    for d, (dx, dy) in DIRECTIONS.items():
        stands[(tx - dx, ty - dy)] = d  # stand there, face d
        if grid.tiles.get((tx - dx, ty - dy)) in grid.talk_over:
            stands[(tx - 2 * dx, ty - 2 * dy)] = d
    stands = {cell: d for cell, d in stands.items() if grid.inside(cell) and grid.open(cell)}
    others = {(x, y) for x, y, _ in warps(game)} - set(stands)
    why = walk_to(game, set(stands), others)
    if why:
        return why
    d = stands.get(position(game))
    if d is None:
        return "ended up somewhere else"
    if facing(game) != d:
        game.press(d)
        game.wait(0.2)
    return ""


def look(game) -> str:
    """A map of the walls around the player, for the streamer's !look: @ you, P people, S signs,
    D doors and stairs, , grass, . open, # wall."""
    grid, (px, py) = Grid(game), position(game)
    who = {(x, y) for _, x, y in people(game)}
    doors = {(x, y) for x, y, _ in warps(game)}
    marks = {(x, y): "S" for x, y in signs(game)}
    rows = []
    for y in range(py - 6, py + 7):
        row = ""
        for x in range(px - 10, px + 11):
            cell = (x, y)
            row += ("@" if cell == (px, py) else "P" if cell in who else marks.get(cell) or ("D" if cell in doors else
                    "," if grid.tiles.get(cell) == grid.grass and grid.open(cell) else "." if grid.open(cell) else "#"))
        rows.append(row)
    return f"{map_name(grid.map)} {grid.width}x{grid.height}, you at x {px}, y {py}:\n" + "\n".join(rows)
