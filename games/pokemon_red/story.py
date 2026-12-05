"""What to do next, worked out from the save every turn: the game's own event flags (pret/pokered
constants/event_constants.asm) say which part of the story you're in, and the team, the map and the
bag say which step of it comes next. `next_step` gives that step in words and the skill steps that
do it; the first one is offered first, so a small model mostly confirms it."""

from __future__ import annotations

from .battle import effectiveness, move_data
from .ram import MAP, bag, flag, party, position
from .world import map_name, places, wild_cells

FOLLOWED_OAK, GOT_STARTER, BATTLED_RIVAL, GOT_POKEDEX, GOT_PARCEL = 0x000, 0x022, 0x023, 0x025, 0x039
BULBASAUR = (8, 3)  # its Poké Ball on Oak's table: grass beats the first two gyms (Squirtle is at x 7)
OAK = (5, 2)  # at his desk (another Oak object stands in for him while he walks you in)

GYMS = [  # the next leaders: their ace (types, level), where to train on the way and near their town
    # (wild Pokémon come out every ~10 steps on Route 2 and 4, every ~32 in Viridian Forest: its rate is 8)
    dict(beaten=0x077, leader="Brock", gym="Pewter Gym", town="Pewter City", ace=(["rock", "ground"], 14),
         on_the_way="Route 2", near="Route 2", way="north through Viridian Forest"),
    dict(beaten=0x0BF, leader="Misty", gym="Cerulean Gym", town="Cerulean City", ace=(["water", "psychic"], 21),
         on_the_way="Route 3", near="Route 4",
         way="east along Route 3 and through Mt. Moon, where you take one of the two fossils to get past"),
]
LATER = [  # past Misty: written down, not worked out step by step yet (they need HM moves)
    (0x55C, "Get the S.S. Ticket from Bill: travel_to Bill's House (north of Cerulean over Nugget Bridge, "
            "east along Route 25), talk_to Bill, use his machine, then talk_to him again."),
    (0x5E0, "Get HM01 (Cut) on the S.S. Anne: travel_to Vermilion City, then the dock, and talk_to the "
            "captain in his room."),
    (0x167, "Beat Lt. Surge at Vermilion Gym: teach Cut, cut the tree by the gym, find the two switches in "
            "the trash cans, then talk_to Lt. Surge."),
]


def strong_moves(game, ace_types: list[str]) -> list[tuple[int, int]]:
    """The lead's moves that hit the leader's ace super effectively: (move, PP left)."""
    team, data = party(game), move_data(game.rom)
    return [(move, pp) for move, pp in (team[0].moves if team else [])
            if data.get(move, (0, "?"))[0] and effectiveness(data[move][1], ace_types) > 1]


def target_level(game, ace_types: list[str], ace_level: int) -> int:
    """The level to beat a leader: one under their ace's with a move that hits it super
    effectively (Vine Whip at 13 beats Brock's Onix), five over without one."""
    return ace_level - 1 if strong_moves(game, ace_types) else ace_level + 5


def hurt(game) -> str:
    """Why the team should heal first ("" when it's fine)."""
    team = party(game)
    if not team:
        return ""
    lead, data = team[0], move_data(game.rom)
    if lead.hp * 2 < lead.max_hp:
        return f"{lead.name} has {lead.hp}/{lead.max_hp} HP"
    if not any(pp and data.get(move, (1,))[0] for move, pp in lead.moves):
        return f"{lead.name} has no PP left for a move that hits"
    return ""


def spot(game, where: tuple[int, int], fallback: str) -> str:
    """The name talk_to knows someone by at a spot (two Poké Balls: "a Poké Ball at x 8, y 3")."""
    return next((name for name, at in places(game).items() if at == where), fallback)


def milestone(game) -> str:
    """The part of the story you're in, without saying how to do it."""
    if not flag(game, FOLLOWED_OAK):
        return "Meet Professor Oak: he stops you on your way out of Pallet Town."
    if not flag(game, GOT_STARTER):
        return "Choose your first Pokémon in Professor Oak's lab."
    if not flag(game, BATTLED_RIVAL):
        return "Battle your rival in Professor Oak's lab."
    if not flag(game, GOT_POKEDEX):
        return "Fetch Oak's Parcel from the Poké Mart in Viridian City and bring it to Professor Oak."
    for g in GYMS:
        if not flag(game, g["beaten"]):
            return f"Beat {g['leader']}, the gym leader of {g['town']}."
    return next((what for done, what in LATER if not flag(game, done)), "")


def next_step(game) -> tuple[str, list[str]]:
    """(what to do next, the steps that do it), or ("", []) past the end of the written story."""
    here = map_name(game.memory(MAP))
    if not flag(game, FOLLOWED_OAK):
        return ("Walk north out of Pallet Town toward Route 1: Professor Oak stops you and takes you to his "
                "lab.", ["travel_to Route 1"])
    if not flag(game, GOT_STARTER):
        if here != "Oak's Lab":
            return "Go back to Professor Oak's lab to choose your first Pokémon.", ["travel_to Oak's Lab"]
        ball = spot(game, BULBASAUR, "a Poké Ball")
        return ("Choose your first Pokémon: Bulbasaur, in the Poké Ball at x 8, y 3 (grass beats the first two "
                "gyms). Talk to it and answer yes.", [f"talk_to {ball}", "answer yes"])
    if not flag(game, BATTLED_RIVAL):
        return "Leave the lab: your rival challenges you on the way out.", ["travel_to Pallet Town"]
    why = hurt(game)
    if why:
        return f"Heal your team first: {why}.", ["heal"]
    if not flag(game, GOT_PARCEL):
        return ("Go to the Poké Mart in Viridian City, north along Route 1: the clerk gives you Oak's Parcel.",
                ["travel_to Viridian Mart"])
    if not flag(game, GOT_POKEDEX):
        if here != "Oak's Lab":
            return "Take Oak's Parcel back to Professor Oak in Pallet Town.", ["travel_to Oak's Lab"]
        return "Give Professor Oak his parcel: talk to him. He gives you a Pokédex.", [
            f"talk_to {spot(game, OAK, 'Professor Oak')}"]
    for g in GYMS:
        if flag(game, g["beaten"]):
            continue
        leader, lead = g["leader"], party(game)[0]
        if leader == "Misty" and here == "Mt. Moon B2F" and not any("FOSSIL" in item for item, _ in bag(game)):
            fossils = {name: at for name, at in places(game).items() if name.startswith("a fossil")}
            if fossils:
                x, y = position(game)
                near = min(fossils, key=lambda name: abs(fossils[name][0] - x) + abs(fossils[name][1] - y))
                return ("The two fossils block the way on through Mt. Moon: take one. Talk to it and answer yes "
                        "(the nerd by them battles you first).", [f"talk_to {near}", "answer yes"])
        need = target_level(game, *g["ace"])
        in_town = here.split()[0] == g["town"].split()[0]  # the town, its gym, its Pokémon Center
        far_behind = lead.level < need - 5  # train before setting out: there's little else on the way
        training = here in (g["near"], g["on_the_way"]) and wild_cells(game)
        if lead.level < need and (in_town or far_behind or training):
            why = f"Train before {leader}: your {lead.name} is level {lead.level} and needs {need}."
            if training:
                return why, ["train"]
            go = g["near"] if in_town else g["on_the_way"]
            return f"{why} Go to {go} to train.", [f"travel_to {go}", "train"]
        strong = strong_moves(game, g["ace"][0])
        if in_town and here != g["gym"] and (lead.hp < lead.max_hp or strong and sum(pp for _, pp in strong) < 5):
            return f"Heal before battling {leader}: full HP and PP.", ["heal"]
        if here != g["gym"]:
            return f"Go to {g['gym']} in {g['town']} ({g['way']}) to battle {leader}.", [f"travel_to {g['gym']}"]
        return f"Battle {leader}: talk to them (their gym's trainers may battle you on the way).", [
            f"talk_to {leader}"]
    for done, what in LATER:
        if not flag(game, done):
            return what, []
    return "", []
