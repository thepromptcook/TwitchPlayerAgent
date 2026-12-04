---
name: pokemon-red
description: Pokémon Red on TwitchPlayerAgent the way the 2014 Twitch Plays Pokémon ran it - the Season 1 rules and why, ROM and saves, input timing, AI-mode notes, streaming. Use with twitchplayeragent-core when tuning, streaming or debugging Pokémon Red, or as the template for another Game Boy game.
---

# Pokémon Red

Pokémon Red is the config defaults (`[game]`, `[backend.pyboy]`; see `config.example.toml`) plus
this file; the engine is in `twitchplayeragent-core`, the owner's steps in `README.md`.

## The original rules (Twitch Plays Pokémon, Season 1, Feb 2014)
| Original | Here |
|---|---|
| Whole chat message = one button, case-insensitive | `parse_command` |
| A, B, Up, Down, Left, Right, Start | `[game].buttons` default |
| Select removed after it was used to soft-reset | `select` left out of `buttons` |
| Anarchy: every input runs, in order | the queue, appended per message |
| Democracy (from Feb 18): votes tallied, most popular runs | `DemocracyTally`, one vote per user |
| Compound inputs `start9`, `upleft`; a `wait` command | dropped by the owner: one command per vote; `wait` kept |
| Chat votes `anarchy` / `democracy` like buttons | `parse_mode_vote` |
| 80 % to enter democracy, 50 % to leave | `to_democracy = 0.8`, `to_anarchy = 0.5` |

The sources don't say, so these are this project's choices (keep them configurable): 20 s rounds
(reports say 10–30 s), each user's latest vote, a 60 s vote lifetime, `min_votes = 5`.

## ROM and saves
- Never download or commit ROMs. The owner dumps their own cartridge (GB Operator, GBxCart RW) to
  `roms/pokemon_red.gb`; `roms/` is gitignored, so it's created after a clone.
- `saves/pokemon_red.state`: autosaved every 5 min and on exit, resumed on start; delete it to start
  over. PyBoy also keeps the cartridge save (`.ram`).

## Input timing
- One press is down `hold_frames` (2) then up `release_frames` (2) at 60 frames/s; Red reads the
  joypad every frame. Raise `hold_frames` to 4 if presses go missing; lower `release_frames` if
  walking feels slow.
- A direction tap turns the player if facing elsewhere, else moves one tile. Text boxes need A (or
  B) per page; cancelling an evolution needs repeated B.

## AI mode
- `[game].ai_notes` (the default in `config.py`) is the only game text in the prompt: tap
  semantics, what A, B and Start do, example requests. Keep it about inputs, not walkthroughs.
- `games/pokemon_red.py` (`[game].skills`, the default) reads the emulator's RAM (pret/pokered
  `wram.asm`: map `D35E`, y `D361`, x `D362`, last map `D365`, map height/width in blocks
  `D368`/`D369` (a block is 2x2 steps), warps `D3AE` + 4 bytes each from `D3AF` (y, x, warp,
  map; map `FF` = outside), battle `D057`, party `D163`, lead HP `D16C`, level `D18C`, max HP
  `D18D`, badges `D356`, sprites: count `D4E1`, picture ID at `C100` + 16n, y/x at `C204`/`C205`
  + 16n minus 4 (sprite 0 is the player; `C1x2` is $ff off screen, so it isn't used), the story's
  hidden ones in the missable list `D5CE` (sprite, flag pairs to $FF) and flags `D5A6` (bit set =
  hidden, LSB first); `PEOPLE` names the picture IDs $00-$48 in sprite_constants.asm order: $02
  Blue, $03 Oak, $33 Mom, $3D Poké Ball). `state`: the map's name (towns 0-10, routes 12-36,
  Pallet's buildings 37-40), position, every exit with plain directions ("4 left and 1 down") and
  where it leads, the ten nearest people and things with directions ("Professor Oak at x 5, y 2 (9
  up)"), inside a building "leave_building gets you outside from anywhere in here", battle, HP,
  badges. The owner's 9b stopped 5 tiles short of Oak: he was off the top of the screen (it shows
  4 steps above the player), so the picture alone can't say where people are.
- Skills read memory instead of the screen (closed loops): `walk_*` walk one tile (two taps at most:
  the first may only turn the player) and say where that left them; the owner's 9b wrote "walk up
  5" as walk_up five times, so one tile each is what small models expect;
  `walk_*_all_the_way` keep going until blocked, a map change or the way out ("go all the way
  left" took a ~4 s decision per tile);
  `leave_building` takes the nearest way outside (else the stairs), walks there with a
  breadth-first path that learns walls and people by bumping, then goes through (stairs on
  stepping in; a doormat at the map's edge needs a push toward the edge; an exit the player stands
  on needs stepping off and back on), floor by floor. `go_to <target>` (targets from `places`:
  people and things by name, with "at x, y" when there are several, and "the way to <map>" / "the
  way out to <town>", the nearest of each) walks to the side of the target nearest by path
  (`steps_away`, so not round the back of a table), avoiding people and other exits, and taps
  toward it to face it; an exit it walks onto and through; people who walk off are aimed at again
  (three tries); its description and `ai_notes` keep it for named targets (the 9b answered
  "go all the way left" with go_to a girl). `run_away` picks RUN until `D057` is 0. Oak in his lab is hidden until he walks
  you there (after you step toward Route 1's grass), so before that he isn't a target.
- `test_pokemon_leaves_the_house_from_anywhere_inside` simulates Red's house (2F and 1F, the
  real exits, made-up furniture) and leaves from every tile; `OaksLab` in `tests/test_agent.py`
  simulates the lab's people, things and a hidden Oak for `go_to`. Neither replaces a real run.
- The owner's first local tests (qwen3.5:9b, goal "walk out of the house"): single taps only
  turned the player, it misread the doormat as a top-left door and took the stairs up. Hence the
  walk skills, `leave_building`, the exits in `state`, and `ai_notes` naming them.
- With `[ai] screenshots` (on by default) the planner also gets the screen, scaled 4x. Blind, the
  owner's first test (qwen3.5:9b, goal "walk out of the house") walked right into a wall over and over.

## Streaming
- The owner's OBS steps are in the README (one Browser Source carries picture and sound; the PyBoy
  window can be minimized). Settings that fixed choppy video: OBS at 60 FPS, NVENC ~6000 Kbps,
  keyframe interval 2. Twitch Low latency mode keeps the delay at 2–4 s.
- Phone control: OBS Blade over Tailscale, and Claude on the PC through the Claude desktop app with
  the repo folder connected.
- mGBA (`type = "keyboard"`) works too but needs keyboard focus, Window Capture and Application Audio
  Capture; PyBoy is the convenient default.

## Checking on the owner's PC
1. `python -m twitchplayeragent -c config.toml --stdin`: type `start`, `a`; each shows `INPUT …`
   and the game reacts; `http://localhost:8080` shows the stream page.
2. Live: run without `--stdin` and type in `twitch.tv/popout/<channel>/chat` (works offline too).
3. A freeze: `saves/hang-report.txt` (empty = no freeze) shows where it stuck.
