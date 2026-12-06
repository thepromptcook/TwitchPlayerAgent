# Pokémon Red in AI mode (`games/pokemon_red/`)

## How a turn works
- **The model picks, the code plays.** Every skill plays what comes up on the way: `play_through`
  reads text, waits out scenes and plays battles (`battle.play`: run from a wild one when the lead
  is weak, else fight) until you can walk, or a yes/no question or a menu needs a choice.
  `keep_going` reruns a walk after each interruption and ends it at a question or menu, a weak
  lead, a blackout (the map changes during a battle), or text that stops you twice at the same
  spot (Oak won't let you leave his lab without a Pokémon).
- Skills: `travel_to <place>`, `talk_to <someone>` (walks next to them, faces them, presses A,
  plays what follows: a gym leader's battle), `answer yes|no`, `heal` (nearest Pokémon Center's
  nurse, or Mom in Red's House 1F), `train` (tall grass, or anywhere in a cave, until a level or
  weak), `walk <way> [all the way]`, `fight`, `run_away`, `advance_text`, `fast_options`.
- No `!goal`: the goal is `objective(game)` = `story.next_step(game)`, worked out from the save
  each turn: event flags (`D747`, pret/pokered `constants/event_constants.asm`), the team, the map
  and the bag. It names one step, and `suggest` the skill steps that do it (offered first with
  `[ai] guidance = "steps"`); `milestone` is the coarse goal for "goals" ("Beat Brock, the gym
  leader of Pewter City."). The model can't answer `done` for either. A `!goal` overrides them and
  can be finished with `done`.
- `options(game)` is the only list the model may pick from. One option is taken by the engine
  without a model call (`AUTO:`): text or a scene → `advance_text`; a trainer battle → `fight`; a
  menu → `b` (close it); the game's options not fast yet → `fast_options` (pokes `wOptions` `D355`
  = `$C1`: fast text, no battle animations, battle style set). A wild battle offers `fight` and
  `run_away`, a question `answer yes`/`answer no`. Free to walk: the story's steps (with guidance
  "steps"), `travel_to` each way out, `talk_to` everyone and every sign here, `heal` (only when
  someone is hurt or has a status, or a lead's move is under 5 PP: healing a healthy team does
  nothing, and the trained 2B looped on it), `train`
  (where wild Pokémon are in reach), `walk`, then `travel_to` every `LANDMARKS` place (towns,
  routes, gyms, Pokémon Centers, marts, Oak's Lab, Viridian Forest, Mt. Moon), so with guidance
  "goals" the model can head anywhere itself. `suggested` is recorded at every guidance: the label
  a model learns from even when it isn't shown (DAgger: the model plays, the teacher labels).
- `state(game)`: place and position, the battle or the screen's text, the ways out, the nearest
  people and signs with plain directions, team, bag, money, badges. No screenshots.

## The story to Misty (`story.py`)
Followed Oak (`$00`) → starter (`$22`): Bulbasaur, the ball at x 8, y 3 (text 4 on the cartridge;
x 7 is Squirtle, x 6 Charmander); grass beats Brock and Misty → rival in the lab (`$23`) → heal
when the lead is under half HP or out of PP for hitting moves → Oak's Parcel at Viridian Mart
(`$39`) → Pokédex from Oak at x 5, y 2 (`$25`) → each leader in `GYMS` (Brock `$77`, Misty `$BF`):
- target level = one under their ace's (Onix 14, Starmie 21) with a move that's super effective
  on it, five over without one (recomputed each turn: Bulbasaur learns Vine Whip at 13);
- far behind (more than 5 short) before setting out: train `on_the_way` (Route 2, Route 3); short
  once in the town: train `near` it (Route 2, Route 4's east part). Picked by the cartridge's wild
  data (`WildDataPointers` `$CEEB`: a rate byte, then 10 level/species pairs): Routes 1, 2, 22, 24
  rate 25 (a battle every ~10 steps), Routes 3 and 4 rate 20, Mt. Moon 10, Viridian Forest 8;
- in the town: heal to full HP, and PP when the super effective moves have under 5, then the gym,
  then `talk_to` the leader;
- `progress(game)`: the event flags set in `wEventFlags` (`D747`, `$140` bytes: story beats, trainers
  beaten, badges). Self-play ranks runs by it; it says nothing of what to do next.
- A walk people block says who: `walk_to` → "no way there from here: a fossil at x 13, y 6 in the
  way", the people on the path that crosses the fewest of them (`Grid.path(costly=crowd)`; naming
  everyone on the way the walls allow listed the nerd and three Rockets too, and the 2B healed); `travel` then tries another exit, and back on that map ends with "stopped in Mt.
  Moon B2F: a fossil at x 13, y 6 … in the only way on (talk to them, or do what they're waiting
  for)". The blocked exits (`world.CLOSED`) last one `travel_to` or `heal`, across the restarts
  after each battle (they were lost at every battle, and the trained 2B's trip timed out in B2F
  without ever being told the fossils were the problem). A trip cut short says how far it got
  ("took too long: got as far as Mt. Moon B2F at x …"), so progress through a cave isn't read as
  being stuck 3 times over.
- Mt. Moon B2F: the two fossils stand in the only way through (checked on the cartridge); taking
  one (`talk_to a fossil`, `answer yes`) makes the nerd take the other and opens it. The nerd
  battles you at x 13, y 8 first.
After Misty: guidance only (`LATER`), no Cut or Surf skills yet.

## Modules
- `ram.py` (wram.asm): map `D35E`, y/x `D361`/`D362`, last map `D365`, tileset `D367`, size in
  blocks `D368`/`D369`, connections `D370` (maps at `D371`/`D37C`/`D387`/`D392`), warps
  `D3AE`/`D3AF`, signs `D4B0`/`D4B1`, sprites: count `D4E1`, picture `C100`+16n, y/x `C204`/`C205`
  +16n minus 4, hidden ones via `D5CE`/`D5A6`; screen `C3A0` (20x18), map blocks `C6E8` (3-block
  border); tileset `D52B`/`D52C`/`D530`/`D532`/`D535`; scenes `CD6B` (JoyIgnore) or `D730` bits
  0/5/7; battle `D057` (1 wild, 2 trainer, `$FF` lost), `D014`/`CFE5` battle structs; party
  `D163`/`D16B` (44 bytes), names `D2B5`; facing `C109`; bag `D31D`; money `D347`; badges `D356`;
  options `D355`; wild Pokémon here `D887` (wGrassRate). Text is up when the screen holds tiles
  `$79`+; map tiles are `$00`-`$5F`.
- `world.py`: map headers (`$01AE`, banks `$C23D`; self-check: Pallet Town 10x9 with Route 1
  north), tileset headers `$C7BE` (self-check: grass `$52`). A step is open when the bottom-left
  tile of its 2x2 is walkable; ledges are one way. `Grid` reads the current map from memory,
  `MapWalls` any map from the cartridge. `route` goes over (map, arrival) nodes, taking only exits
  reachable from the arrival; an edge lands where `CheckMapConnections` puts you (`arrive`).
  Walking re-plans around people after each straight stretch, which `run` walks holding the
  direction (PyBoy `hold`, applied between frames) and lets go a tile short, since the step under
  way finishes by itself (one more tap if the game moved the player at the start of a step);
  ledges and turns are tapped. `wild_cells` is the grass (or cave floor) in reach.
- `menus.py`: options found by their words on screen, the cursor `▶` moved next to them;
  `advance_text` presses A through text and waits out scenes, answers nickname questions no.
- `battle.py`: the move list is recognized by `TYPE/`; strongest move = power × type chart × same
  type bonus from the move table `$38000` (self-check: POUND). Runs from a wild battle when weak.

## Checking it
- On the owner's cartridge (a script over the ROM in the device VM, no emulator): self-checks
  pass; routes Oak's Lab → Viridian Mart → Pewter Gym → Cerulean Gym exist; with every person
  standing where the cartridge puts them, only Mt. Moon B2F is blocked (the fossils); Brock and
  Misty can be walked up to; Viridian Forest, Route 2, Route 3, Route 4's east part and Route 24
  have reachable grass, Route 4's west part has none.
- On a real game's memory without an emulator: a PyBoy save state holds the 8 KB of WRAM
  (`C000`-`DFFF`) as one block (offset `0x1EDC2` in the owner's: find it by the map number at
  `D35E` and the map's size at `D368`/`D369`). A backend that reads it (and the ROM below `$8000`)
  runs `state`, `objective`, `options` and `look` on the save: in the owner's Oak's Lab save the
  position, people, walls, the text on screen, flags, options and money all came out right.
- `tests/pokemon_world.py` is a tiny Kanto (memory that moves the player like the game, wild
  battles and Oak calling you back on chosen steps); `tests/test_pokemon.py` checks routes,
  talking, playing through, the story's steps and the engine on it. Logic, not addresses.
- On the owner's PC: `logs/last-run.log` (every decision's input and answer), `!look` (status,
  options, a map of the walls around the player), `!save name` (`saves/name.state`).

## The owner's runs with qwen3.5:9b
Before this design it misread the screen, lost count, picked from too many options and repeated
failing steps. On the real game so far: Oak's Pallet Town scene, `go_to` to a Poké Ball, a yes/no
question and step-counted walking worked; an answer computed for the story landed after a new
`!goal` (now dropped); it stopped answering while text was up (now AUTO). A decision takes ~3.5 s.
