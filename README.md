# TwitchPlayerAgent

Lets Twitch chat play games with the rules of the original 2014 *Twitch Plays Pokémon*:
**Pokémon Red** in a built-in emulator, or **GTA 6** on an Xbox through Remote Play. An optional
AI mode lets Claude or a local model read chat and play.

## How chat plays

A message counts only when the **whole message** is a command. Case and surrounding spaces don't
matter, and everything else is ordinary chat.

| Command | What it does |
|---|---|
| `a` `b` `up` `down` `left` `right` `start` | Press that button |
| `anarchy` / `democracy` | Vote on the input mode (works in either mode) |

`select` is off because the original run disabled it after people used it to soft-reset; turn it
back on in `[game].buttons`.

- **Anarchy** (default): every valid input is pressed, in the order it arrived. The queue is capped
  (`[anarchy].max_queue`) and drops the oldest when full, so the game doesn't fall minutes behind.
- **Democracy**: the most popular command wins each round, which opens on its first vote and
  lasts `[democracy].window_seconds` (20 s). A vote is one command, the same words as anarchy, or
  `wait` (nothing this round). Each viewer gets one vote per round (a newer message replaces it),
  and a tie goes to the command voted for first.
- **The meter**: each viewer's latest `anarchy`/`democracy` counts for 60 seconds. As on the
  original stream, **80 %** of live votes switch to democracy and **50 %** switch back, never on
  fewer than `min_votes` (5). Switching clears queued inputs; with no votes the meter drifts back to
  anarchy.

### Streamer commands
Type these in your own Twitch chat (you and your moderators only; viewers are ignored):

| Command | Does |
|---|---|
| `!mode anarchy` / `!mode democracy` | switch now, ignoring the meter (viewers can still vote it back) |
| `!mode ai` | hand control to the AI (once it's set up, see below) |
| `!ticker Your message` / `!ticker` | set / clear the scrolling message; it's kept when the bot restarts |

## Setup

Requires Python 3.11+. You supply your own ROM; ROMs, saves and `config.toml` are git-ignored.

```bash
pip install -e ".[pyboy]"            # built-in Game Boy emulator
cp config.example.toml config.toml   # set [twitch].channel; every setting is explained in it
mkdir roms && cp /path/to/your/pokemon_red.gb roms/pokemon_red.gb
python -m twitchplayeragent -c config.toml
```

Chat is read anonymously (no login; the bot never posts). The game autosaves every 5 minutes and
on exit and resumes from that save; close its window or press Ctrl+C to quit. To try it without
Twitch, run `python -m twitchplayeragent --stdin --dry-run` and type `up`, `ash: a` or `democracy`.

Instead of PyBoy, `[backend].type = "keyboard"` sends keys to an external emulator such as mGBA,
like the 2014 stream (`pip install -e ".[keyboard]"`, keep the emulator focused and match
`[backend.keyboard.keys]` to its bindings), and `"log"` only logs presses (what `--dry-run` uses).

## Streaming with OBS
While the bot runs, **http://localhost:8080** is the whole stream layout: the game, with a thin bar
below showing the mode, the meter, the votes and countdown (or the AI's summary) and the latest
inputs. `http://localhost:8080/?layout=sidebar` gives the original stream's input list on the right.

1. In OBS, add **Sources → + → Browser**: URL `http://localhost:8080`, width **1920**, height
   **1080**, remove the default custom CSS, and tick **Control audio via OBS**.
2. That's the whole scene, sound included. The picture comes straight from the emulator, so you can
   minimize the game window, and the window itself is muted so Desktop Audio doesn't record it
   twice. To hear the game yourself, set the source's **Audio Monitoring** to *Monitor and Output*.
3. For a smooth stream, set OBS to 60 FPS. Twitch's **Low latency** mode keeps the delay at 2–4 s.

`[overlay].ticker` sets a message that scrolls along the bottom (`!ticker` changes it live).
Opening the page in a normal browser needs one click to start the sound. With the `keyboard`
backend the game area stays transparent, so put a Window Capture of your emulator underneath. If
port 8080 is taken, set `[overlay].port`.

## AI mode (optional)
`!mode ai` (or `[ai].enabled = true` to start in it) hands control to an AI. Each turn it reads the
game's state and chat, commands like `up` or plain English like "go heal at the Pokémon Center",
and picks the next steps: commands, or the game's **skills**, routines that play on their own like
walking to a town or fighting a battle. The overlay shows what it's doing.

In Pokémon it plays the story by itself, up to Misty so far: it reads the game's memory and
cartridge (where it is, the walls, who's around, the text on screen, the battle, the story's
progress), works out the next step (pick Bulbasaur, heal, train to the level the next gym needs,
take a fossil in Mt. Moon...), and its skills walk, talk and fight, playing every battle and text
on the way. Text, cutscenes and trainer battles never wait for the model. It switches the game's
own options to fast text and no battle animations. Give it something else with
`!goal beat the first gym` (you and your mods; `!goal` alone goes back to the story).

- **`"ollama"`** (free, on your own GPU): install [Ollama](https://ollama.com), then
  `ollama pull qwen3.5:9b` and set `provider = "ollama"`, `model = "qwen3.5:9b"` (an 8 GB card
  such as a laptop RTX 4070; `qwen3.5:27b` on a 24 GB card). Keep `effort = "low"`: thinking takes
  about a minute a decision on a laptop.
- **`"claude"`**: `pip install -e ".[claude]"` and set `ANTHROPIC_API_KEY`; billed separately from
  a claude.ai subscription.

Toward one AI playing it alone: every decision is recorded in `logs/decisions.jsonl`, with the
screen at that moment in `logs/frames/`, and `python tools/dataset.py` turns them into a
fine-tuning set (`logs/dataset.jsonl`) for a local vision model; and `[ai] guidance` sets how much the game's own planner helps:
`"steps"` (the next step, offered first), `"goals"` (only the next milestone, like "beat Brock"),
`"none"`. To compare models or settings without watching, keep checkpoints with `!save brock` and
replay them headless and 4x faster: `python tools/checkpoints.py saves/brock.state --minutes 20`
(results in `logs/checkpoints.csv`). To record runs to learn from without waiting on a model, let
the game's own planner play as fast as the emulator goes: `python tools/checkpoints.py
saves/pokemon_red.state --teacher --speed 0 --milestones 9 --minutes 120`. Skills wait in game
time, so `[backend.pyboy] speed = 2` (or more) speeds up a normal run too.

All of it in one command, left to run for a few hours: `python tools/autopilot.py` records teacher
runs (four by default; all but the first take a random detour a fifth of the time, so the model
also learns how to get back on track), builds the dataset, scores the untrained model, trains, serves the result with llama-server,
scores it, lets it play alone from every milestone checkpoint, and writes `logs/autopilot/report.md`
(every step's output beside it). Close Ollama's chats and your own llama-server first. To check
it learns rather than memorizes, `python tools/autopilot.py --skip-record --hold-out "Badges: [1-8]"`
trains only on the game up to Brock and tests it on the Misty stretch, which it never saw. And to
learn without the teacher (also past the part of the story it knows), `python tools/autopilot.py
--self-play 3`: the trained model plays every checkpoint 3 times with some random detours, the
game's own record of progress picks its best runs, and it trains on its own choices in those. The steps,
one by one (on the PC with the GPU; Unsloth in its own Python environment, see `tools/finetune.py`):
1. Record runs: `python tools/checkpoints.py saves/pokemon_red.state --teacher --guidance goals
   --save-milestones --speed 0 --milestones 9 --minutes 120` (the game's planner plays; every
   decision is saved with what it chose, and a checkpoint at each milestone).
2. `python tools/dataset.py` (the latest 20% of decisions are kept out, to test on; the steps list
   is shuffled in each example so position can't be memorized), then `python tools/finetune.py`
   (Qwen3.5-2B by default: it fits 8 GB; one pass, to learn rather than memorize).
3. Run it with llama.cpp's server (Unsloth installed it):
   `& $HOME\.unsloth\llama.cpp\build\bin\Release\llama-server.exe -m models\pokemon_gguf\Qwen3.5-2B.Q4_K_M.gguf --jinja --port 8081`,
   and `[ai] provider = "openai"`.
4. Score it in minutes, no game: `python tools/evaluate.py` (how often it picks the teacher's step
   on the kept-out decisions, and where it doesn't); run it on the untrained model too. During any
   run, a decision the teacher would have made differently is logged right after it
   (`(the teacher would have chosen: ...)`).
5. Score it from the checkpoints: `python tools/checkpoints.py logs/<checkpoint>.state --guidance goals`
   (`logs/checkpoints.csv`), against the untrained model.

When it does something odd: type `!look` in the terminal to log exactly what it sees (Pokémon
draws a map of the walls around the player), and send `logs/last-run.log`: it has every decision,
what the AI read and what it answered. `!save name` keeps the game as it is in
`saves/name.state`, to test from the same spot again (set `[backend.pyboy] state_file` to it).

Skills are Python in `games/` (`games/pokemon_red/`, `games/gta6.py`).

## GTA 6 on Xbox
GTA 6 is console-only, so the bot becomes a virtual Xbox controller and **Xbox Remote Play** in the
Xbox app on your PC forwards it to the console like a controller plugged into the PC.

1. On the Xbox: **Settings → Devices & connections → Remote features → Enable remote features**.
2. On the PC: `pip install -e ".[gamepad]"`, accepting the ViGEmBus driver installer it runs
   (it also installs mss, so AI mode can see the Xbox app's window).
3. **Start the bot first**, with the game file layered on your config (it keeps your channel and
   overlay): `python -m twitchplayeragent -c config.toml -c games/gta6.toml`
4. **Then start the Xbox app.** It only looks for controllers when it starts, so if it was already
   open, quit it completely (tray icon → Exit, or end "Xbox" in Task Manager) and reopen it.
5. Connect to your Xbox with Remote Play and start GTA 6 in story mode with the **Default** control
   scheme. Keep the Remote Play window in front while streaming.
6. In OBS, put a Window Capture of the Xbox app (or an HDMI capture card) under the Browser Source;
   the area above the overlay's bar is transparent.

Every input on the controller has a command named after itself (any case): `a` `b` `x` `y` `lb` `rb`
`lt` `rt` `lsclick` `rsclick` `menu` `view`, the D-pad `up` `down` `left` `right`, and stick
pushes `lsup` `lsdown` `lsleft` `lsright` (move) and `rsup` `rsdown` `rsleft` `rsright` (camera).
Put `hold` in front of any of them (`holdlt`, `holda`, `holdlsup`…) to keep it held until it's typed
again or `stop`; holds combine, e.g. `holdlt` then `holdrt` for a quick-time event.
Partial and angled inputs: `rt30%` presses RT 30 % of the way (the `%` is required), and `ls45`
pushes the left stick toward 45° (0 = up, 90 = right, 180 = down, 270 = left), `ls45at30%` only 30 %
of the way. Holds take them too: `holdrt30%`, `holdrs90`, `holdls45at30%`.
Shortcuts by what they do: `jump` `crouch` `melee` `enter` `cover` `holster` `shoot` `handbrake`
`lookleft`/`lookright`/`lookup`/`lookdown`/`lookback`, and `goforward`, `sprint`, `drive`, `reverse` and
`aim`, which stay on until `stop`. Every command and its timing is in `games/gta6.toml`.

## Development
```bash
pip install -e ".[dev]"
pytest                          # ~2 s: every module, both games replayed offline, docs in sync
pytest -m browser               # the overlay in Chrome: 60 fps, sound, no JS errors (needs Playwright)
python tools/overlay_check.py   # the same, plus screenshots in overlay-shots/
```

The design notes and module map are Claude skills in `.claude/skills/`: `twitchplayeragent-core`
(the engine), `pokemon-red` and `gta6-xbox` (the games).
