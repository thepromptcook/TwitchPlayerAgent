"""Pokémon Red's memory read into plain facts. Addresses are pret/pokered's wram.asm (checked
against an address-commented copy); structs are its battle_struct and party_struct."""

from __future__ import annotations

from dataclasses import dataclass, field

from .data import CHARS, MAPS, MOVES, PEOPLE, SPECIES, TYPES, item_name

MAP, Y, X, LAST_MAP = 0xD35E, 0xD361, 0xD362, 0xD365
TILESET, MAP_HEIGHT, MAP_WIDTH = 0xD367, 0xD368, 0xD369  # height and width in blocks of 2x2 steps
CONNECTIONS = 0xD370  # which edges lead on: bit 3 north, 2 south, 1 west, 0 east
CONNECTED_MAP = {"up": (0xD371, 8), "down": (0xD37C, 4), "left": (0xD387, 2), "right": (0xD392, 1)}
WARP_COUNT, WARPS = 0xD3AE, 0xD3AF  # 4 bytes each: y, x, warp, map ($FF = back outside)
SIGN_COUNT, SIGNS = 0xD4B0, 0xD4B1  # y, x pairs
SPRITE_COUNT, SPRITES, SPRITE_DATA = 0xD4E1, 0xC100, 0xC200  # 16 bytes a sprite; sprite 0 is the player
MISSABLE_LIST, MISSABLE_FLAGS = 0xD5CE, 0xD5A6  # (sprite, flag) pairs to $FF; a set flag hides it
SCREEN, OVERWORLD_MAP = 0xC3A0, 0xC6E8  # the screen's 20x18 tiles; the map's blocks with a 3-block border
TILESET_BANK, TILESET_BLOCKS, TILESET_WALKABLE = 0xD52B, 0xD52C, 0xD530
TALK_OVER, GRASS_TILE = 0xD532, 0xD535  # tiles you talk across (counters), the grass tile
FONT_LOADED, JOY_IGNORE = 0xCFC4, 0xCD6B  # bit 0: a text box or menu is up; buttons a scene ignores
SCRIPTED = 0xD730  # wd730 bits 0, 5, 7: a script moves someone, ignores the buttons, presses them for you
IN_BATTLE = 0xD057  # 0 none, 1 wild, 2 trainer
OPTIONS, FAST = 0xD355, 0xC1  # wOptions: bit 7 no battle animations, bit 6 battle style "set", 1 = fast text
GRASS_RATE = 0xD887  # wGrassRate: 0 where no wild Pokémon live
FACING = 0xC109  # 0 down, 4 up, 8 left, $C right
PARTY_COUNT, PARTY, PARTY_NAMES = 0xD163, 0xD16B, 0xD2B5  # 44 bytes a Pokémon; names 11 bytes
BATTLE_MON, ENEMY_MON = 0xD014, 0xCFE5
BADGES, EVENT_FLAGS = 0xD356, 0xD747
BAG_COUNT, BAG, MONEY = 0xD31D, 0xD31E, 0xD347  # (item, count) pairs; money is 3 BCD bytes
OUTSIDE = 0xFF
DIRECTIONS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
FACINGS = {0: "down", 4: "up", 8: "left", 12: "right"}
LEADERS = {MAPS.index(gym): (picture, name) for gym, picture, name in [  # gym leaders' sprites, by gym
    ("Pewter Gym", 0x0C, "Brock"), ("Cerulean Gym", 0x1D, "Misty"), ("Vermilion Gym", 0x21, "Lt. Surge"),
    ("Celadon Gym", 0x1B, "Erika"), ("Fuchsia Gym", 0x30, "Koga"), ("Saffron Gym", 0x0D, "Sabrina"),
    ("Cinnabar Gym", 0x0A, "Blaine"), ("Viridian Gym", 0x17, "Giovanni")]}
STATUS = [(0x07, "asleep"), (0x08, "poisoned"), (0x10, "burned"), (0x20, "frozen"), (0x40, "paralyzed")]


def word(game, address: int) -> int:
    """Big-endian, like HP."""
    return game.memory(address) << 8 | game.memory(address + 1)


def pointer(game, address: int) -> int:
    """Little-endian, like the game's pointers."""
    return game.memory(address) | game.memory(address + 1) << 8


def flag(game, number: int) -> bool:
    """A story event flag (constants/event_constants.asm)."""
    return bool(game.memory(EVENT_FLAGS + number // 8) >> (number % 8) & 1)


def position(game) -> tuple[int, int]:
    return game.memory(X), game.memory(Y)


def facing(game) -> str:
    return FACINGS.get(game.memory(FACING) & 0x0C, "down")


def warps(game) -> list[tuple[int, int, int]]:
    """This map's warps: (x, y, map)."""
    return [(game.memory(WARPS + 4 * i + 1), game.memory(WARPS + 4 * i), game.memory(WARPS + 4 * i + 3))
            for i in range(min(game.memory(WARP_COUNT), 32))]


def signs(game) -> list[tuple[int, int]]:
    return [(game.memory(SIGNS + 2 * i + 1), game.memory(SIGNS + 2 * i)) for i in range(min(game.memory(SIGN_COUNT), 16))]


def connections(game) -> dict[str, int]:
    """Which edges lead to which map: {"up": map, ...}."""
    bits = game.memory(CONNECTIONS)
    return {d: game.memory(at) for d, (at, bit) in CONNECTED_MAP.items() if bits & bit}


def people(game) -> list[tuple[str, int, int]]:
    """Who and what stands on this map, on screen or not: (name, x, y). The story's hidden ones
    (Oak before he walks you to his lab, a Poké Ball already taken) are left out."""
    m, hidden = game.memory, set()
    for i in range(16):
        sprite, number = m(MISSABLE_LIST + 2 * i), m(MISSABLE_LIST + 2 * i + 1)
        if sprite == 0xFF:
            break
        if m(MISSABLE_FLAGS + number // 8) >> (number % 8) & 1:
            hidden.add(sprite)
    found, leader = [], LEADERS.get(m(MAP), (None, ""))
    for n in range(1, min(m(SPRITE_COUNT), 15) + 1):
        picture = m(SPRITES + 16 * n)
        if picture and n not in hidden:
            name = leader[1] if picture == leader[0] else PEOPLE[picture] if picture < len(PEOPLE) else "someone"
            found.append((name, m(SPRITE_DATA + 16 * n + 5) - 4, m(SPRITE_DATA + 16 * n + 4) - 4))
    return found


def tiles(game) -> list[list[int]]:
    """The screen's 18 rows of 20 tile numbers."""
    return [[game.memory(SCREEN + 20 * r + c) for c in range(20)] for r in range(18)]


def row_text(row: list[int]) -> tuple[str, list[int]]:
    """A row as text, and for each character the column it's in (some tiles are two letters, "'s")."""
    text, cols = "", []
    for c, tile in enumerate(row):
        glyph = CHARS.get(tile, " ")
        text += glyph
        cols += [c] * len(glyph)
    return text, cols


def screen(game) -> list[str]:
    """The screen as text rows: the font's letters, everything else (map tiles, box borders) as
    spaces. The cursor is ▶, "more text" is ▼."""
    return [row_text(row)[0] for row in tiles(game)]


def screen_text(game) -> str:
    """What's written on screen, row by row ("" when nothing is)."""
    return " / ".join(" ".join(row.split()) for row in screen(game) if row.strip())


def find(rows: list[list[int]], label: str) -> tuple[int, int] | None:
    """Where a word is on screen (row, column), e.g. a menu option."""
    for r, row in enumerate(rows):
        text, cols = row_text(row)
        i = text.find(label)
        if i >= 0:
            return r, cols[i]
    return None


def cursor(rows: list[list[int]]) -> tuple[int, int] | None:
    """Where the menu cursor ▶ is (row, column)."""
    return next(((r, c) for r, row in enumerate(rows) for c, tile in enumerate(row) if tile == 0xED), None)


def text_up(game) -> bool:
    """A text box or a menu is open in the overworld (walking does nothing until it closes): the
    screen holds a box's border or letters (tiles $79 and up), which map tiles ($00-$5F) never are.
    (wFontLoaded bit 0 says so too, but a flag left set would freeze the AI in text mode.)"""
    return any(t >= 0x79 for row in tiles(game) for t in row)


def scene(game) -> bool:
    """A scripted scene is moving the player or someone else (Oak walking up to you in Pallet Town,
    then leading you to his lab): the buttons are ignored or pressed by the game."""
    return (game.memory(JOY_IGNORE) != 0 or game.memory(SCRIPTED) & 0xA1 != 0) and not text_up(game)


def in_battle(game) -> int:
    value = game.memory(IN_BATTLE)
    return 0 if value > 2 else value  # $FF: a lost battle is ending


def name_at(game, address: int, length: int = 11) -> str:
    text = []
    for i in range(length):
        byte = game.memory(address + i)
        if byte == 0x50:  # the end of a name
            break
        text.append(CHARS.get(byte, ""))
    return "".join(text)


def status_of(byte: int) -> str:
    return next((name for mask, name in STATUS if byte & mask), "")


@dataclass
class Mon:
    name: str
    level: int
    hp: int
    max_hp: int
    status: str = ""
    types: list[str] = field(default_factory=list)
    moves: list[tuple[int, int]] = field(default_factory=list)  # (move ID, PP left)

    def told(self, with_moves: bool = False) -> str:
        moves = ", ".join(f"{MOVES[m] if m < len(MOVES) else m} {pp} PP" for m, pp in self.moves)
        return (f"{self.name} level {self.level}, HP {self.hp}/{self.max_hp}" + (f", {self.status}" if self.status else "")
                + (f" (moves: {moves})" if with_moves and moves else ""))


def party(game) -> list[Mon]:
    team = []
    for i in range(min(game.memory(PARTY_COUNT), 6)):
        at, m = PARTY + 44 * i, game.memory
        team.append(Mon(name_at(game, PARTY_NAMES + 11 * i) or SPECIES[m(at)], m(at + 33), word(game, at + 1),
                        word(game, at + 34), status_of(m(at + 4)), [TYPES.get(m(at + 5), "?"), TYPES.get(m(at + 6), "?")],
                        [(m(at + 8 + j), m(at + 29 + j) & 0x3F) for j in range(4) if m(at + 8 + j)]))
    return team


def fighter(game, at: int, name: str = "") -> Mon:
    """Who's battling now: battle_struct at wBattleMon (ours) or wEnemyMon."""
    m = game.memory
    species = m(at)
    return Mon(name or (SPECIES[species] if species < len(SPECIES) else "?"), m(at + 14), word(game, at + 1),
               word(game, at + 15), status_of(m(at + 4)), sorted({TYPES.get(m(at + 5), "?"), TYPES.get(m(at + 6), "?")}),
               [(m(at + 8 + j), m(at + 25 + j) & 0x3F) for j in range(4) if m(at + 8 + j)])


def bag(game) -> list[tuple[str, int]]:
    return [(item_name(game.memory(BAG + 2 * i)), game.memory(BAG + 2 * i + 1))
            for i in range(min(game.memory(BAG_COUNT), 20))]


def money(game) -> int:
    digits = "".join(f"{game.memory(MONEY + i):02x}" for i in range(3))
    return int(digits) if digits.isdigit() else 0


def badges(game) -> int:
    return bin(game.memory(BADGES)).count("1")
