"""Battles: pick the strongest move for this opponent (type chart, the cartridge's move data) and
drive the battle menus by their text, until the battle ends."""

from __future__ import annotations

import functools

from .data import CHART, MAPS, MOVES, TYPES
from .menus import advance_text, choose, question
from .ram import BATTLE_MON, ENEMY_MON, MAP, fighter, find, in_battle, party, screen_text, tiles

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
    for t in set(defender):  # Gen 1 counts a type once, even when both slots hold it
        total *= CHART.get(move_type, {}).get(t, 1)
    return total


def best_move(game, refused: set = frozenset()) -> int | None:
    """Which of our moves (0-3) hits hardest now: power x type effectiveness x same-type bonus,
    only moves with PP left that the game didn't refuse (Disable); the first such move when the
    table can't be read."""
    ours, theirs, data = fighter(game, BATTLE_MON), fighter(game, ENEMY_MON), move_data(game.rom)
    usable = [(i, move) for i, (move, pp) in enumerate(ours.moves) if pp > 0 and i not in refused]
    if not usable:
        return None

    def strength(item) -> float:
        power, kind = data.get(item[1], (0, "?"))
        return power * effectiveness(kind, theirs.types) * (1.5 if kind in ours.types else 1)

    best = max(usable, key=strength) if data else usable[0]
    return best[0]


def worth_learning(game, text: str) -> bool:
    """Learn a move that hits in place of one that doesn't (Growl), never the other way round: a
    "yes" by default once forgot Tackle for PoisonPowder, and Vine Whip's 10 PP ran out."""
    name = " ".join(text.split("room for")[-1].replace("/", " ").replace("?", " ").split())
    data, known = move_data(game.rom), party(game)[0].moves
    new = MOVES.index(name) if name in MOVES else 0
    return bool(data.get(new, (0,))[0]) and any(not data.get(move, (0,))[0] for move, _ in known)


def outcome(game, started_in: int) -> str:
    """How a battle ended. Losing sends you to the last Pokémon Center (or home), healed: the map
    changing is how to tell."""
    team = party(game)
    for _ in range(40):  # lost: wait while the game takes you there (the rival's first battle doesn't)
        if not team or any(m.hp for m in team) or game.memory(MAP) != started_in:
            break
        advance_text(game)
        game.wait(0.25)
        team = party(game)
    if game.memory(MAP) != started_in:
        return f"lost the battle: everyone fainted, and you woke up in {MAPS[game.memory(MAP)]}"
    lead = next((m for m in party(game) if m.hp > 0), None)
    return "the battle is over" + (f": {lead.told()}" if lead else ": everyone fainted")


def fight(game) -> str:
    """Fights until the battle ends: FIGHT, then the strongest move, every turn; answers the
    battle's questions (send out the next Pokémon: yes; switch when the trainer sends another: no;
    forget a move to learn a new one: no)."""
    if not in_battle(game):
        return "not in a battle"
    turns, started_in, picked, refused, away = 0, game.memory(MAP), None, set(), False
    for _ in range(600):
        if not in_battle(game):
            advance_text(game)  # what the trainer says after
            return outcome(game, started_in) + f" after {turns} turns"
        rows, text = tiles(game), screen_text(game)
        away = away or not find(rows, "TYPE/")
        if find(rows, "FIGHT") and find(rows, "RUN"):
            if in_battle(game) == 1 and weak(fighter(game, BATTLE_MON), game.rom) and turns:  # tried; save it
                if run_away(game) == "got away":
                    return f"ran away after {turns} turns: {fighter(game, BATTLE_MON).told()}"
            choose(game, "FIGHT") or game.press("a")
            turns += 1
        elif find(rows, "TYPE/"):  # the move list
            moves = fighter(game, BATTLE_MON).moves
            if picked and away and moves[picked[0]][1] == picked[1]:  # text, then back here, PP unspent:
                refused.add(picked[0])  # the game refused it ("TACKLE is disabled!")
            i = best_move(game, refused)
            picked, away = ((i, moves[i][1]) if i is not None else None), False
            if i is None or not choose(game, MOVES[moves[i][0]]):
                game.press("b" if i is None and refused else "a")  # nothing left: back, then RUN or struggle
            continue
        elif question(rows):
            lower = text.lower()
            if "make room" in lower or "older move" in lower:  # "Delete an older move to make room for X?"
                choose(game, "YES" if worth_learning(game, text) else "NO")
            else:  # next Pokémon: yes; switch, nickname: no; "Abandon learning X?": yes
                choose(game, "NO" if "change" in lower or "nickname" in lower else "YES")
        elif "forgotten" in text.lower():  # "Which move should be forgotten?": the weakest
            weakest = min(party(game)[0].moves, key=lambda m: move_data(game.rom).get(m[0], (0,))[0])
            if not choose(game, MOVES[weakest[0]]):
                game.press("b")
        elif "bring out which" in text.lower() or "choose a" in text.lower():  # our Pokémon fainted
            ready = [m.name for m in party(game) if m.hp > 0]
            if not ready or not choose(game, ready[0]):
                game.press("a")
        else:
            game.press("a")
            game.wait(0.3)
    return f"time up in the battle: {screen_text(game)[-120:]}"


def weak(mon, rom: bytes) -> bool:
    """Too hurt to keep fighting: under a third of its HP, or no PP left for a move that hits."""
    data = move_data(rom)
    return mon.hp * 3 < mon.max_hp or not any(pp and data.get(move, (1,))[0] for move, pp in mon.moves)


def play(game, wild: str = "run") -> str:
    """A battle that came up: a trainer's is fought; a wild one is run from on the way somewhere
    ("run": fighting every Zubat in Mt. Moon sent the owner's Ivysaur back to heal again and again)
    and fought when training ("fight") unless the lead is weak."""
    if in_battle(game) == 1:
        team = party(game)
        if wild == "run" or team and weak(team[0], game.rom):
            if run_away(game) == "got away":
                return "ran from a wild Pokémon"
    return fight(game)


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
