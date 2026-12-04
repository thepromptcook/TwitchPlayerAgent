"""Pokémon Red skills for AI mode ([game].skills): the game's state read from the emulator's
memory, and routines that play on their own. RAM addresses come from the pret/pokered
disassembly. How skills work: twitchplayeragent/agent.py."""

from twitchplayeragent.agent import skill

MAP, Y, X, IN_BATTLE, PARTY_COUNT, BADGES = 0xD35E, 0xD361, 0xD362, 0xD057, 0xD163, 0xD356
LEAD_HP, LEAD_LEVEL, LEAD_MAX_HP = 0xD16C, 0xD18C, 0xD18D  # the first Pokémon in the party
BATTLE = {0: "not in a battle", 1: "in a wild battle", 2: "in a trainer battle"}


def state(game) -> str:
    """Where the player is and how the team is doing, for the planner."""
    m = game.memory
    hp, max_hp = m(LEAD_HP) << 8 | m(LEAD_HP + 1), m(LEAD_MAX_HP) << 8 | m(LEAD_MAX_HP + 1)
    return (f"Map {m(MAP)}, x {m(X)}, y {m(Y)}, {BATTLE.get(m(IN_BATTLE), 'in a battle')}. "
            f"{m(PARTY_COUNT)} Pokémon, the first level {m(LEAD_LEVEL)} with {hp}/{max_hp} HP. "
            f"Badges: {bin(m(BADGES)).count('1')}.")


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
    """Taps a direction until the player stops moving: a wall, a person, a text box, or a door
    to another map. The first tap may only turn the player, so it takes two still taps to stop."""
    start_map, moved, still = game.memory(MAP), 0, 0
    while moved < 12 and still < 2:
        before = (game.memory(X), game.memory(Y))
        game.press(direction)
        game.wait(0.3)  # one step takes about 16 frames
        if game.memory(MAP) != start_map:
            return f"went through to map {game.memory(MAP)} after {moved} tiles"
        if (game.memory(X), game.memory(Y)) == before:
            still += 1
        else:
            moved, still = moved + 1, 0
    return f"walked {moved} tiles" + (", then something blocked the way" if still >= 2 else "")


@skill("walk up until something blocks the way (up to 12 tiles)", seconds=10)
def walk_up(game):
    return _walk(game, "up")


@skill("walk down until something blocks the way (up to 12 tiles)", seconds=10)
def walk_down(game):
    return _walk(game, "down")


@skill("walk left until something blocks the way (up to 12 tiles)", seconds=10)
def walk_left(game):
    return _walk(game, "left")


@skill("walk right until something blocks the way (up to 12 tiles)", seconds=10)
def walk_right(game):
    return _walk(game, "right")
