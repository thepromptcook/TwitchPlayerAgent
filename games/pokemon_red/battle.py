"""Battles: pick the strongest move for this opponent (type chart, the cartridge's move data) and
drive the battle menus by their text, until the battle ends."""

from __future__ import annotations

import functools

from .data import CHART, MOVES, TYPES
from .menus import advance_text, choose, question
from .ram import BATTLE_MON, ENEMY_MON, fighter, find, in_battle, party, screen_text, tiles

MOVE_DATA = 0x38000  # pret/pokered "Moves": 6 bytes a move (animation, effect, power, type, accuracy, PP)


@functools.lru_cache(maxsize=2)
def move_data(rom: bytes) -> dict[int, tuple[int, str]]:
    """move ID -> (power, type); {} if the table isn't where Pokémon Red keeps it (POUND: power 40,
    normal, 35 PP)."""
    if rom[MOVE_DATA:MOVE_DATA + 6] != bytes([1, 0, 40, 0, 255, 35]):
        return {}
    return {i: (rom[MOVE_DATA + 6 * (i - 1) + 2], TYPES.get(rom[MOVE_DATA + 6 * (i - 1) + 3], "?"))
            for i in range(1, len(MOVES))}


def effectiveness(move_type: str, defender: list[str]) -> float:
    total = 1.0
    for t in defender:
        total *= CHART.get(move_type, {}).get(t, 1)
    return total


def best_move(game) -> int | None:
    """Which of our moves (0-3) hits hardest now: power x type effectiveness x same-type bonus,
    only moves with PP left; the first such move when the table can't be read."""
    ours, theirs, data = fighter(game, BATTLE_MON), fighter(game, ENEMY_MON), move_data(game.rom)
    usable = [(i, move) for i, (move, pp) in enumerate(ours.moves) if pp > 0]
    if not usable:
        return None

    def strength(item) -> float:
        power, kind = data.get(item[1], (0, "?"))
        return power * effectiveness(kind, theirs.types) * (1.5 if kind in ours.types else 1)

    best = max(usable, key=strength) if data else usable[0]
    return best[0]


def outcome(game) -> str:
    team = party(game)
    if team and all(m.hp == 0 for m in team):
        return "lost the battle: everyone fainted (you wake up at the last Pokémon Center)"
    lead = next((m for m in team if m.hp > 0), None)
    return "the battle is over" + (f": {lead.told()}" if lead else "")


def fight(game) -> str:
    """Fights until the battle ends: FIGHT, then the strongest move, every turn; answers the
    battle's questions (send out the next Pokémon: yes; switch when the trainer sends another: no;
    forget a move to learn a new one: no)."""
    if not in_battle(game):
        return "not in a battle"
    turns = 0
    for _ in range(600):
        if not in_battle(game):
            advance_text(game)  # what the trainer says after
            return outcome(game) + f" after {turns} turns"
        rows, text = tiles(game), screen_text(game)
        if find(rows, "FIGHT") and find(rows, "RUN"):
            choose(game, "FIGHT") or game.press("a")
            turns += 1
        elif find(rows, "TYPE/"):  # the move list
            i = best_move(game)
            moves = fighter(game, BATTLE_MON).moves
            if i is None or not choose(game, MOVES[moves[i][0]]):
                game.press("a")  # the move under the cursor
        elif question(rows):
            lower = text.lower()
            choose(game, "NO" if "older move" in lower or "change" in lower or "nickname" in lower else "YES")
        elif "bring out which" in text.lower() or "choose a" in text.lower():  # our Pokémon fainted
            ready = [m.name for m in party(game) if m.hp > 0]
            if not ready or not choose(game, ready[0]):
                game.press("a")
        else:
            game.press("a")
            game.wait(0.3)
    return "time up in the battle"


def run_away(game) -> str:
    """RUN from a wild battle (a trainer's can't be run from)."""
    for _ in range(60):
        if not in_battle(game):
            return "got away"
        rows, text = tiles(game), screen_text(game).lower()
        if "no running" in text:
            advance_text(game)
            return "can't run from a trainer: fight"
        if find(rows, "FIGHT") and find(rows, "RUN"):
            choose(game, "RUN") or game.press("a")
        else:
            game.press("a")
            game.wait(0.3)
    return "couldn't get away"
