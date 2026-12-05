"""A tiny Kanto for tests: a cartridge laid out where Pokémon Red keeps things (map headers and
their banks, the tileset table, block layouts, the walkable tile list, move data), and memory that
moves the player the way the game does: a tap toward another way only turns, walls and people
block, edges cross into the next map, warps lead where their header says, and an indoor doormat
needs a push toward the map's edge. Map layouts are made up; addresses and formats are the game's.

Maps (blocks of 2x2 steps): Pallet Town (the cartridge check needs it 10x9 with Route 1 north),
Route 1 cut in two by a wall whose halves meet only through a gate building (like Route 2 and
Viridian Forest), Viridian City, Red's House 1F, Oak's Lab and the gate."""

from __future__ import annotations

from twitchplayeragent.backends import LogBackend

FLOOR, WALL, GRASS = 0x01, 0x02, 0x52
WALKABLE_LIST, LAYOUTS = 0x2000, 0x5000  # bank 0; bank 1
BLOCK = {".": 0, "#": 1, ",": 2}
OUTSIDE = 0xFF

MAPS = {  # number: (tileset, rows of blocks, edges, warps [(x, y, map, arrival warp)], people [(picture, x, y)])
    0: (0, ["####..####", "#........#", "#........#", "#........#", "#........#", "#........#",
            "#........#", "#........#", "##########"],
        {"up": 12}, [(5, 5, 37, 0), (13, 11, 40, 1)], [(0x0D, 2, 14)]),
    12: (0, ["####..####", "#........#", "#........#", "#........#", "##########", "#........#",
             "#,,,.....#", "#........#", "####..####"],
         {"up": 1, "down": 0}, [(4, 10, 47, 0), (4, 7, 47, 1)], []),
    1: (0, ["##########", "#........#", "#........#", "#........#", "#........#", "#........#",
            "#........#", "#........#", "####..####"], {"down": 12}, [], []),
    37: (1, ["####", "#..#", "#..#", "#..#"], {}, [(2, 7, OUTSIDE, 0), (3, 7, OUTSIDE, 0)], [(0x33, 4, 3)]),
    40: (1, ["######", "#....#", "#....#", "#....#", "#....#", "#....#"], {},
         [(4, 11, OUTSIDE, 1), (5, 11, OUTSIDE, 1)], [(0x03, 5, 2), (0x3D, 6, 3), (0x3D, 7, 3), (0x3D, 8, 3)]),
    47: (1, ["###", "#.#", "###"], {}, [(2, 3, OUTSIDE, 0), (3, 2, OUTSIDE, 1)], []),
}
TEXT_TILE = 0xC3A0 + 20 * 14 + 1  # a letter in a text box
STEPS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
FACE_CODE = {"down": 0, "up": 4, "left": 8, "right": 12}


def cartridge() -> bytes:
    rom = bytearray(0x100000)
    rom[WALKABLE_LIST:WALKABLE_LIST + 2] = bytes([FLOOR, 0xFF])
    for tileset, grass in ((0, GRASS), (1, 0xFF)):  # tileset table: bank, layouts, graphics, walkable, talk-over x3, grass
        rom[0xC7BE + 12 * tileset:0xC7BE + 12 * tileset + 12] = bytes([
            1, LAYOUTS & 0xFF, LAYOUTS >> 8, 0, 0, WALKABLE_LIST & 0xFF, WALKABLE_LIST >> 8, 0xFF, 0xFF, 0xFF, grass, 0])
    for block, tile in enumerate((FLOOR, WALL, GRASS)):
        rom[0x4000 + LAYOUTS - 0x4000 + 16 * block:0x4000 + LAYOUTS - 0x4000 + 16 * block + 16] = bytes([tile] * 16)
    free = 0x4000  # bank 1 from $4000: headers, objects and blocks
    for number, (tileset, rows, edges, warps, _) in MAPS.items():
        blocks = bytes(BLOCK[c] for row in rows for c in row)
        header = free
        objects = header + 12 + 11 * len(edges)
        blocks_at = objects + 2 + 4 * len(warps) + 2
        data = bytearray([tileset, len(rows), len(rows[0]), blocks_at & 0xFF, blocks_at >> 8, 0, 0, 0, 0,
                          sum(bit for d, bit in (("up", 8), ("down", 4), ("left", 2), ("right", 1)) if d in edges)])
        for d in ("up", "down", "left", "right"):  # map, strips (unused here), y and x alignment, window
            if d in edges:
                other = MAPS[edges[d]][1]
                y_align = {"up": 2 * len(other) - 1}.get(d, 0)
                x_align = {"left": 2 * len(other[0]) - 1}.get(d, 0)
                data += bytes([edges[d], 0, 0, 0, 0, 0, 0, y_align, x_align, 0, 0])
        data += bytes([objects & 0xFF, objects >> 8])
        data += bytes([1, len(warps)]) + b"".join(bytes([y, x, arrival, to]) for x, y, to, arrival in warps) + bytes([0, 0])
        data += blocks
        rom[0x4000 + header - 0x4000:0x4000 + header - 0x4000 + len(data)] = data
        rom[0x01AE + 2 * number:0x01AE + 2 * number + 2] = bytes([header & 0xFF, header >> 8])
        rom[0xC23D + number] = 1
        free += len(data) + 16
    for move in range(1, 166):  # Pound first (the game's own check), every other move 40 power normal
        rom[0x38000 + 6 * (move - 1):0x38000 + 6 * move] = bytes([move, 0, 40, 0, 255, 35])
    for move, power, kind in ((33, 35, 0), (39, 0, 0), (145, 20, 21), (22, 35, 22)):  # TACKLE, TAIL WHIP, BUBBLE, VINE WHIP
        rom[0x38000 + 6 * (move - 1) + 2:0x38000 + 6 * (move - 1) + 4] = bytes([power, kind])
    return bytes(rom)


ROM = cartridge()


class Kanto(LogBackend):
    def __init__(self, at: int = 37, x: int = 4, y: int = 5, last: int = 0) -> None:
        super().__init__()
        self.map, self.x, self.y, self.last, self.facing = at, x, y, last, "down"
        self.ram: dict[int, int] = {0xD355: 0xC1}  # extra memory a test sets (party, flags, text); fast options
        self.stops: dict[tuple[int, int, int], str] = {}  # (map, x, y): "wild" battle or "oak" calling you back
        self.back: tuple[int, int] | None = None  # where Oak's text puts you when it closes

    def poke(self, address: int, value: int) -> None:
        self.ram[address] = value

    def rom(self) -> bytes:
        return ROM

    # what the game keeps in memory, worked out from where the player is
    def block(self, number: int, bx: int, by: int) -> int:
        _, rows, edges, _, _ = MAPS[number]
        w, h = len(rows[0]), len(rows)
        if 0 <= bx < w and 0 <= by < h:
            return BLOCK[rows[by][bx]]
        side = "up" if by < 0 else "down" if by >= h else "left" if bx < 0 else "right"
        if side in edges:  # the next map's edge, loaded into the border
            _, other, _, _, _ = MAPS[edges[side]]
            ow, oh = len(other[0]), len(other)
            ox, oy = bx, by
            if side == "up":
                oy = oh + by
            elif side == "down":
                oy = by - h
            elif side == "left":
                ox = ow + bx
            else:
                ox = bx - w
            if 0 <= ox < ow and 0 <= oy < oh:
                return BLOCK[other[oy][ox]]
        return BLOCK["#"]

    def tile(self, number: int, x: int, y: int) -> int:
        return (FLOOR, WALL, GRASS)[self.block(number, x // 2, y // 2)]

    def memory(self, address: int) -> int:
        if address == 0xD35E and getattr(self, "holding", None):
            self.walk(self.holding)
        tileset, rows, edges, warps, people = MAPS[self.map]
        w, h = len(rows[0]), len(rows)
        fixed = {0xD35E: self.map, 0xD362: self.x, 0xD361: self.y, 0xD365: self.last, 0xD367: tileset,
                 0xD368: h, 0xD369: w, 0xD3AE: len(warps), 0xD4E1: len(people), 0xD4B0: 0, 0xD5CE: 0xFF,
                 0xD52B: 1, 0xD52C: LAYOUTS & 0xFF, 0xD52D: LAYOUTS >> 8, 0xD530: WALKABLE_LIST & 0xFF,
                 0xD531: WALKABLE_LIST >> 8, 0xD532: 0xFF, 0xD533: 0xFF, 0xD534: 0xFF,
                 0xD535: GRASS if tileset == 0 else 0xFF, 0xC109: FACE_CODE[self.facing],
                 0xD370: sum(bit for d, bit in (("up", 8), ("down", 4), ("left", 2), ("right", 1)) if d in edges),
                 0xD371: edges.get("up", 0), 0xD37C: edges.get("down", 0), 0xD387: edges.get("left", 0),
                 0xD392: edges.get("right", 0), 0xD887: 25 if any("," in row for row in rows) else 0}
        if address in self.ram:
            return self.ram[address]
        if address in fixed:
            return fixed[address]
        if address < 0x8000:
            return ROM[address]
        if 0xD3AF <= address < 0xD3AF + 4 * len(warps):
            n, field = divmod(address - 0xD3AF, 4)
            x, y, to, arrival = warps[n]
            return (y, x, arrival, to)[field]
        if 0xC100 <= address < 0xC100 + 16 * 16 and (address - 0xC100) % 16 == 0:
            n = (address - 0xC100) // 16
            return people[n - 1][0] if 1 <= n <= len(people) else 0
        if 0xC200 <= address < 0xC200 + 16 * 16 and (address - 0xC200) % 16 in (4, 5):
            n, field = divmod(address - 0xC200, 16)
            return (people[n - 1][2] if field == 4 else people[n - 1][1]) + 4 if 1 <= n <= len(people) else 0
        if 0xC6E8 <= address < 0xC6E8 + (w + 6) * (h + 6):
            by, bx = divmod(address - 0xC6E8, w + 6)
            return self.block(self.map, bx - 3, by - 3)
        return 0

    # how the game moves the player
    def press(self, command: str) -> None:
        super().press(command)
        if command == "a" and self.ram.get(TEXT_TILE):  # a text box closes; Oak walks you back
            self.ram[TEXT_TILE] = 0
            if self.back:
                (self.x, self.y), self.back = self.back, None
            return
        if command in STEPS:
            self.walk(command)

    def hold(self, buttons, sticks) -> None:
        """A held direction walks a tile each time the game's map is read (the skills' polling)."""
        super().hold(buttons, sticks)
        self.holding = next((b for b, amount in buttons.items() if amount), None)

    def walk(self, command: str) -> None:
        if self.ram.get(0xD057) or self.ram.get(TEXT_TILE):
            return
        before = (self.map, self.x, self.y)
        self.move(command)
        stop = self.stops.get((self.map, self.x, self.y)) if (self.map, self.x, self.y) != before else None
        if stop == "wild":
            self.ram[0xD057] = 1
        elif stop == "oak":
            self.ram[TEXT_TILE], self.back = 0x80, (self.x, self.y - 1)

    def move(self, command: str) -> None:
        if command != self.facing:  # a tap toward another way only turns
            self.facing = command
            return
        _, rows, edges, warps, people = MAPS[self.map]
        w, h = 2 * len(rows[0]), 2 * len(rows)
        dx, dy = STEPS[command]
        x, y = self.x + dx, self.y + dy
        here = next((wp for wp in warps if wp[:2] == (self.x, self.y)), None)
        if here and not (0 <= x < w and 0 <= y < h) and MAPS[self.map][0] == 1:
            self.warp(here)  # pushing off an indoor doormat
            return
        if not (0 <= x < w and 0 <= y < h):
            if command in edges:  # across the edge into the next map
                to = edges[command]
                _, other, _, _, _ = MAPS[to]
                ow, oh = 2 * len(other[0]), 2 * len(other)
                self.map, self.x, self.y = to, {"left": ow - 1, "right": 0}.get(command, x), {"up": oh - 1, "down": 0}.get(command, y)
            return
        door = next((wp for wp in warps if wp[:2] == (x, y)), None)
        if door is None and (self.tile(self.map, x, y) == WALL or any((px, py) == (x, y) for _, px, py in people)):
            return  # bump
        self.x, self.y = x, y
        indoor_mat = door and MAPS[self.map][0] == 1 and y == h - 1
        if door and not indoor_mat:
            self.warp(door)

    def warp(self, door) -> None:
        _, _, to, arrival = door
        came_from = self.map
        to = self.last if to == OUTSIDE else to
        self.map, self.last = to, came_from
        self.x, self.y = MAPS[to][3][arrival][:2]
