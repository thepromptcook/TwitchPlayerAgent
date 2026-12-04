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
- `games/pokemon_red.py` (`[game].skills`, the default): `state` reads the emulator's RAM (pret/
  pokered addresses: map `D35E`, x `D362`, y `D361`, battle `D057`, party `D163`, lead HP `D16C`,
  level `D18C`, max HP `D18D`, badges `D356`), so the planner knows the map, position, battle and
  HP. `walk_*` tap a direction until the position stops changing (two still taps: the first may
  only turn the player) or the map changes, up to 12 tiles. `run_away` picks RUN and presses A
  until `D057` is 0. Both read memory instead of the screen: the pattern for closed-loop skills.
- Single taps were the owner's first problem: the 9b planned "up left", which only turned the
  player, and repeated it every 10 s. Hence the walk skills, `ai_notes` explaining taps, and
  deciding again right after the steps when there's a goal.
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
