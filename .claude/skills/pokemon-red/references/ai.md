# Pokémon Red in AI mode (`games/pokemon_red/`)

## How a turn works
- No `!goal`: the goal is `objective(game)`, the first step of `story.STORY` whose event flag
  isn't set (pret/pokered `constants/event_constants.asm`, flags at `D747`). The model can't
  answer `done` for it (not in its enum); the game says when a step is done. A `!goal` overrides
  it and can be finished with `done`.
- `options(game)` is the only list the model may pick from (the call's schema enum): in a battle
  `fight`, `run_away`, `advance_text`, `a`, `b`; at a question `answer yes/no`; in a menu `a`,
  `b`, `up`, `down`; other text or a scene only `advance_text`, which the engine runs without the
  model (it presses A through text and waits out scenes: `JoyIgnore` `CD6B`, or `wd730` `D730`
  bits 0/5/7, until you can walk); otherwise `travel_to` the step's places and the maps one can
  walk to, `go_to` people and signs here, `talk`, `heal`, `train`, `walk <way>`, `a`, `b`, `start`.
- `state(game)`: place and position, the battle (both sides, our moves and PP, their types and HP
  %) or the screen's text, the ways out one can walk to, the nearest people and signs with plain
  directions, team, bag, money, badges. `[ai] screenshots` is off by default: the status says it.

## Modules
- `ram.py` (wram.asm, checked against an address-commented copy): map `D35E`, y/x `D361`/`D362`,
  last map `D365`, tileset `D367`, height/width in blocks `D368`/`D369`, connections `D370` (bits
  N8 S4 W2 E1; each 11-byte header starts with its map at `D371`/`D37C`/`D387`/`D392`), warps
  `D3AE`/`D3AF` (y, x, warp, map; `FF` = back outside), signs `D4B0`/`D4B1`, sprites: count
  `D4E1`, picture `C100`+16n, y/x `C204`/`C205`+16n minus 4, hidden ones via missable list `D5CE`
  and flags `D5A6`; screen buffer `C3A0` (20x18 tiles), map blocks with a 3-block border `C6E8`
  (stride width+6); tileset bank/layouts/walkable list/talk-over/grass `D52B`/`D52C`/`D530`/
  `D532`/`D535`; buttons a scene ignores `CD6B`; battle `D057`, `wBattleMon` `D014` and
  `wEnemyMon` `CFE5` (battle_struct: HP +1, types +5/+6, moves +8, level +14, max HP +15, PP +25);
  party `D163`/`D16B` (44 bytes: moves +8, PP +29, level +33, max HP +34), names `D2B5`; facing
  `C109`; bag `D31D`/`D31E`; money `D347` (BCD); badges `D356`. Text is up when the screen holds
  tiles `$79`+ (box borders, letters); map tiles are `$00`-`$5F`. `wFontLoaded` isn't used: a
  stuck flag would freeze the AI in text mode.
- `world.py`: map headers from the cartridge (pointers `$01AE`, banks `$C23D`; checked: Pallet
  Town must be 10x9 blocks with Route 1 north), tileset headers `$C7BE` (12 bytes; checked: the
  overworld's grass tile is `$52`). Walls: a step is open when the bottom-left tile of its 2x2 is
  in the tileset's walkable list (as the game checks); ledges (`LEDGES`, overworld only) are one
  way down. `Grid` reads the current map from memory, border included (the next map's strip is
  there, so a path can cross an edge); `MapWalls` reads any map from the cartridge. Routes
  (`route`) go over (map, arrival) nodes and only take exits reachable from where you arrive:
  Route 2's halves meet only through Viridian Forest. An edge crossing lands where
  `CheckMapConnections` puts you (`arrive`: north/south y = the connection's y alignment, x += its x
  alignment; west/east the other way): taking the whole far edge skipped Mt. Moon via Route 4. Walking re-plans every step around people
  and learns a move that bumps (cave tile pairs aren't modelled). `through` handles doormats
  (push toward the edge) and arriving on a warp (step off and back on).
- `menus.py`: options are found by their words on screen and the cursor `▶` moved next to them;
  `advance_text` presses A until the text is gone, stopping at YES/NO (or answering it).
- `battle.py`: the move list is recognized by `TYPE/`; the strongest move is power x type chart
  (Gen 1, in `data.py`) x same-type bonus, from the cartridge's move table `$38000` (checked:
  POUND first). Questions: next Pokémon yes, switch no, forget a move no, nickname no.
- `story.py`: the steps with their flags (`got_starter` $22, `battled_rival_in_oaks_lab` $23,
  `got_oaks_parcel` $39, `got_pokedex` $25, `beat_brock` $77, `beat_misty` $BF, ...) and the
  places each offers. Detailed through Misty; later steps are guidance only (no Cut or Surf yet).
- `data.py`: map, move, species, item and sprite names; `LEADERS` in `ram.py` names gym leaders.

## Checking it
- Checked on the owner's real cartridge (no emulator; a script over the ROM bytes): the map
  headers, tileset table and move table self-checks pass; walls drawn for Pallet Town, Red's
  house and Oak's lab match the game; routes Viridian→Pewter go through Viridian Forest, Pewter→
  Cerulean through Mt. Moon, Cerulean→Vermilion through the Underground Path; every gym leader's
  sprite matches `LEADERS`. Memory addresses are from wram.asm, not yet seen on a running game.
- `tests/pokemon_world.py` is a tiny Kanto: a cartridge laid out where Red keeps things and
  memory that moves the player like the game. `tests/test_pokemon.py` walks Red's house to
  Viridian City through a gate, goes to Oak, fights with the best move, and runs the engine on
  the story. It checks the logic, not the addresses.
- On the owner's PC: `logs/last-run.log` has every decision's input and answer (DEBUG); `!look`
  logs the status, the options and a map of the walls around the player (`@` you, `P` people,
  `D` doors, `,` grass, `#` walls); `!save name` writes `saves/name.state` to test from again
  (`[backend.pyboy] state_file`). The first thing to check on a new build is a `!look` in a known
  spot against the screen.

## The owner's local tests (qwen3.5:9b, before this design)
Single taps only turned the player; it misread doors from the picture; it ignored skills listed
after commands; it lost count across decisions ("walk down 8" walked 9); a plan 3 s in replaced
the rest; it stopped 5 tiles short of Oak, who was off the top of the screen; it went to a girl
for "go all the way left"; it chose a Pokédex 9 times when Oak wasn't there yet (he's hidden
until he walks you to the lab). Thinking (`effort` medium) took ~50 s a decision: too slow.
