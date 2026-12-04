"""The story, step by step. Each step is done when the game's own event flag (pret/pokered
constants/event_constants.asm) says so, so the AI's objective comes from the save, not from what
it remembers. Places are offered as travel_to options while the step is current."""

from __future__ import annotations

from .ram import flag

STORY = [  # (event flag that marks it done, what to do, places to travel to)
    (0x000, "Head north out of Pallet Town toward the tall grass of Route 1 (travel_to Route 1): Professor "
            "Oak stops you and walks you to his lab. Read his text with advance_text and wait while he walks.",
     ["Route 1"]),
    (0x022, "Choose your first Pokémon in Oak's lab: go_to a Poké Ball at x 7, y 3 (Squirtle, strong against "
            "the first gym), talk, answer yes, then answer no to giving it a nickname.", ["Oak's Lab"]),
    (0x023, "Your rival challenges you on your way out of the lab: travel_to Pallet Town and fight him.",
     ["Pallet Town"]),
    (0x039, "travel_to Viridian Mart (north through Route 1 into Viridian City): the clerk hands you Oak's "
            "Parcel as you walk in. Fight or run from wild Pokémon on the way; heal if your HP gets low.",
     ["Viridian Mart", "Viridian City"]),
    (0x025, "Bring Oak's Parcel to Professor Oak: travel_to Oak's Lab, go_to Professor Oak and talk. He "
            "gives you a Pokédex.", ["Oak's Lab"]),
    (0x077, "Beat Brock, Pewter City's gym leader: travel_to Viridian Forest, then travel_to Pewter City, heal, "
            "and train in tall grass until your first Pokémon is level 12 or more. Then travel_to Pewter Gym, "
            "go_to Brock and talk to battle him.",
     ["Viridian Forest", "Pewter City", "Pewter Pokémon Center", "Pewter Gym"]),
    (0x0BF, "Beat Misty, Cerulean City's gym leader: travel_to Mt. Moon 1F (east of Pewter on Route 3), go "
            "through Mt. Moon to Route 4 and travel_to Cerulean City. Heal, train to level 22 or more, then "
            "travel_to Cerulean Gym, go_to Misty and talk.",
     ["Route 3", "Mt. Moon 1F", "Route 4", "Cerulean City", "Cerulean Pokémon Center", "Cerulean Gym"]),
    (0x55C, "Get the S.S. Ticket from Bill: travel_to Bill's House (north of Cerulean over Nugget Bridge on "
            "Route 24, east along Route 25), talk to Bill, use his machine, then talk to him again.",
     ["Route 24", "Route 25", "Bill's House"]),
    (0x5E0, "Get HM01 (Cut) on the S.S. Anne: travel_to Vermilion City (south of Cerulean through Route 5, "
            "the Underground Path and Route 6), then the dock, and talk to the captain in his room.",
     ["Vermilion City", "Vermilion Dock", "S.S. Anne 1F", "S.S. Anne Captain's Room"]),
    (0x167, "Beat Lt. Surge at Vermilion Gym: teach Cut to a Pokémon, cut the small tree by the gym, find "
            "the switches in the trash cans to open the door, then go_to Lt. Surge and talk.",
     ["Vermilion Gym", "Vermilion Pokémon Center"]),
    (0x1A9, "Beat Erika at Celadon Gym: travel_to Celadon City through Rock Tunnel, Lavender Town and the "
            "Underground Path, then travel_to Celadon Gym.", ["Lavender Town", "Celadon City", "Celadon Gym"]),
]


def step(game) -> tuple[str, list[str]]:
    """What to do next and where, or ("", []) once every step is done."""
    for done, what, where in STORY:
        if not flag(game, done):
            return what, where
    return "", []
