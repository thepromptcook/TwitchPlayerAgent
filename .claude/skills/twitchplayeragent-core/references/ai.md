# AI mode: the planner (`llm.py`) and skills (`agent.py`)

A model picks what to do; skills (plain Python in the game's skills file or folder) play in
between. On with `[ai].enabled = true` at start or `!mode ai` mid-stream (`!mode anarchy|democracy`
back). The lesson of the owner's qwen3.5:9b tests: what a small model gets wrong is what it has to
see or count. Give it facts from the game, a short list of steps that fit the moment, and skills
that do the how; then it picks well. Pokémon's version: the pokemon-red skill's `references/ai.md`.

## A turn (`Engine._decide`, `Planner.decide(goal, frame, notes, progress, options, can_finish, idle)`)
- When: every `window_seconds` (10; GTA 3) if chat arrived. While there's something to work on
  (a `!goal`, or the skills' `objective` hook) it decides again as soon as its steps are done (0.1 s
  apart at least), and never while steps of its plan are still waiting unless chat spoke. A failed
  call is logged and the game left as it is.
- `Engine.view(backend)` reads the hooks into a `View`: `state`, `objective`, `milestone`,
  `options`, `suggest`, and with `[ai].screenshots` (off by default; GTA's file turns it on) a PNG
  of the screen (`Frame.png`).
- `[ai] guidance` sets how much the game's own planner helps without a `!goal`: "steps" (default)
  the goal is `objective` and `suggest`'s steps go first in the options; "goals" the goal is only
  `milestone`, no suggestions; "none" a fixed "play the game to its end" (`Engine._own_goal`). The
  way toward one model playing alone: record good "steps" runs, fine-tune, lower the guidance.
- `[ai] record` (default `logs/decisions.jsonl`): `Planner.record` writes the run's system prompt
  once, then each decision's input, options, the game's `suggested` steps and the answer as JSON
  lines, and the screen as a PNG in `frames/` beside it (native up to 640 px; the engine grabs the
  frame whenever recording, screenshots or not). `tools/dataset.py` turns that into chat examples
  (`logs/dataset.jsonl`, image paths, the suggestion as the answer: the planner is the teacher;
  decisions without a suggestion are left out, since the teacher's fallback "first option" is no
  label, and a run gives at most 3 examples of one step in one place, `where()` = the status up to
  " at ". The first round's data was 66% `heal` from old heal loops and the 2B learned to heal
  forever). Tests record nothing (an autouse fixture in conftest) unless the path
  is absolute.
- `tools/checkpoints.py saves/x.state ...`: replays `!save` checkpoints headless at
  `[backend.pyboy] speed` 4 from a copy, until `milestone` changes (`--milestones N` of them) or
  `--minutes` run out; one row each in `logs/checkpoints.csv`; `--save-milestones` keeps a
  checkpoint at each milestone reached (`Backend.save_state` into `logs/`). PyBoy only. `--teacher` sets
  `[ai] provider = "teacher"`: no model, `Planner.decide` answers the game's `suggested` steps (else
  the first option), recorded like any decision: checks the skills and story fast, and with
  `--speed 0` records runs to fine-tune on far faster than real time. `--explore 0.2` (`[ai]
  explore`, any provider) takes a random allowed step a fifth of the time ("(exploring: …)",
  recorded with `"explored": true`), so runs differ and record how to get back on track. Each
  replay ends with an `{"end": {...}}` line in `[ai] record` (`Planner.end_run`: checkpoint,
  milestones, `progress` made by the game's own `progress` hook, minutes); `--times N` replays each
  checkpoint N times.
- Self-play (the way past the teacher, and off it): `autopilot --self-play N` serves the trained
  model, plays the save and every milestone checkpoint (also past `LATER`) N times with
  `--explore 0.2`, then `dataset.py --own` learns its own answers from the runs that made the most
  progress a minute from each checkpoint (`best()`: the better half, progress > 0; its random
  detours and the worse runs left out), the teacher's labels elsewhere (`--no-teacher`: none).
  The judge is the game's record (Pokémon: event flags set), not story code, so it works where
  the teacher knows nothing. Expert iteration, the way the 2025 RL agents beat Pokémon Red with
  game-reward signals, but over skills, so far fewer runs.
- Training a local model on it (the way toward one model playing alone): teacher runs at
  `--guidance goals` record inputs as the model will see them with the teacher's step as the label;
  `tools/dataset.py` makes chat examples; `tools/finetune.py` (Unsloth, run on the owner's PC, not
  testable here) trains a 16-bit LoRA of Qwen3.5-2B (fits 8 GB; 4B needs ~10 GB; Unsloth advises
  against 4-bit for Qwen3.5) on the answers only, text only this round, and exports a q4_k_m GGUF.
  `tools/autopilot.py` runs a whole round unattended (`--runs` 4 teacher runs, all but the first
  with `--explore 0.2` → dataset → untrained score on
  Ollama, then unloads it → finetune/export in `--train-python` → llama-server on 8081 → trained
  score → the trained model alone from the save and every milestone checkpoint short of `LATER` →
  `logs/autopilot/report.md`, each step's output in `logs/autopilot/<step>.log`), by calling the
  other tools as subprocesses with config layers (`logs/autopilot/*.toml`).
  Against memorizing: `tools/dataset.py` shuffles the steps list in each example and keeps the
  latest 20% of decisions (later parts of the game) out, in `logs/dataset-test.jsonl`, or with
  `--hold-out REGEX` (autopilot passes it on) every decision whose input matches: `"Badges: [1-8]"`
  trains on the game up to Brock and tests on the Misty stretch, a part it never saw (round 2 had
  107 examples before Brock, 209 after);
  `tools/evaluate.py` scores a model on them (agreement with the teacher's step, time, the
  disagreements) in minutes without the game; finetune does one pass by default. `Planner.decide`
  logs "(the teacher would have chosen: ...)" whenever a model's first step isn't the teacher's.
  It runs in Ollama if `ollama create` takes it, else in llama.cpp's `llama-server` with
  `[ai] provider = "openai"` (`Planner._call_openai`: `/chat/completions` with a `json_schema`
  `response_format`; `[ai] openai_url`, default port 8081 since the overlay has 8080).
- `Game.wait` counts emulator frames when the backend has `frames` (PyBoy), capped at twice the
  clock time: skills wait in game time, so a faster `speed` makes them faster too.
- One option and no chat: the engine runs it without a model call (`AUTO:` in the log). Pokémon
  uses this for text and scenes, which the owner's 9b left on screen for minutes.
- Input: `<goal>` (the streamer's `!goal`, else the objective), `<done_so_far>` (`Engine.progress`
  via `_progress`: runs of the same step and the same kind of ending counted, "walk_down 8 times:
  now at x 17, y 10; then walk_left once: …", the last 12; reset when the goal changes, and so is
  `<previous_summary>`, which the 9b otherwise copied into the new goal),
  `<previous_summary>`, `<status>` (`state`, then "Running X." or "Last skill: X: how it ended."
  once, "Steps still waiting: …", a stuck note, and "Steps you can take now: a; b; …" from
  `options`), and `<chat>` (repeats collapsed to `37x up`, above 300 distinct lines an even sample).
- The answer: the strict tool `play` (Claude) or Ollama `format` with `{summary, steps}`; `steps`
  is an enum of `options` (else every command and skill) plus `done` only for a `!goal`: the game
  decides when its own objective is done. With nothing running or waiting (`idle`) the status
  ends "Nothing is running now: answer at least one step." (not schema `minItems`: Ollama answers
  400 to it). The summary comes first in the answer and is asked as
  "Done: … Still to do: …", so the model counts before it plans (Ollama doesn't show the model
  the schema's descriptions, so that's in the prompt). The code drops anything else, caps at
  `max_presses`, and cuts after `done`.
- System prompt (`build_system`): the skills first (small models favor what comes first; a
  skill written `run(game, target)` shows as `name <target>`), then commands, `ai_notes`, and the
  rules: trust the status, work on the goal (chat suggests), choose only from the listed steps,
  prefer one skill over single presses, the done_so_far and done rules, untrusted chat. The Ollama
  JSON example is neutral: one with `"up"` made the 9b answer with taps.
- `Engine.apply_ai`: steps replace the queue; a plan that starts with the skill already running
  keeps it running; otherwise a running skill is stopped. `done` is a queue step that clears the
  `!goal` when reached ("Goal reached, says the AI"); no steps with a `!goal` and nothing left
  counts as done. `Engine.give_up` drops a `!goal` ("Goal dropped", and the next turn reads
  'Gave up on "…": why. The game may need something else done first.') or, on the objective,
  tells the next turn to try something else ("Stuck: …") and takes that step off the options
  for the next 10 decisions (`Engine.banned`; all of them if nothing would be left): the trained
  2B read the note and healed 130 times anyway. It fires when a skill ends the same way
  3 times in a row, or the model makes the same first choice from the same `state` 3 times in its
  last 3 decisions (Oak called the player back after each `travel_to Pallet Town`, with text and
  AUTO steps in between, so the outcomes never lined up).
- Every turn's input and answer go to the log at DEBUG ("AI reads:", "AI answers:"), so
  `logs/last-run.log` shows exactly what the model saw (`__main__.setup_logging`: the terminal
  gets INFO, the file everything; the run before is kept as `previous-run.log`).
- Streamer tools: `!look` logs the view without asking the model (plus the `look` hook's extra:
  Pokémon draws the walls around the player); `!save <name>` has the backend keep the game in
  `saves/<name>.state` (PyBoy writes it between frames), to start from it with
  `[backend.pyboy] state_file`.
- `claude`: `AsyncAnthropic().beta.messages.create(model, max_tokens=4000, system, tools=[strict
  tool], tool_choice={"type": "auto"}, output_config={"effort"}, betas=["server-side-fallback-
  2026-07-01"], fallbacks="default")`, a picture as an image block first. Current models reject a
  forced tool_choice, so the prompt demands the tool. Default `claude-haiku-5-5`; needs
  `ANTHROPIC_API_KEY` (billed apart from claude.ai). The owner plays locally for now.
- `ollama`: stdlib POST `{ollama_url}/api/chat` in a daemon thread (`in_daemon_thread`: a
  `to_thread` worker is joined at exit, so Ctrl+C waited on the model), `think` unless effort is
  low (the 9b on the owner's 8 GB laptop 4070: ~50 s a decision, then a 60 s timeout: keep low),
  `stream: false`, `keep_alive: "30m"`, temperature 0.3. Default `qwen3.5:27b` (a 24 GB card);
  the owner runs `qwen3.5:9b` (6.6 GB); `qwen3.5:4b` (3.3 GB) if that's slow.
- `unavailable(cfg)` returns a one-line fix (package, key, Ollama down, model not pulled, a model
  that can't read images when screenshots are on): the CLI exits with it at start; `!mode ai`
  uses `check_server=False` so chat never waits on the network.

## Skills (`agent.py`, `games/`)
- `[game].skills` is a file or a folder with `__init__.py` (`load_skills` loads it by path,
  registering a folder as a package so its modules import each other) holding functions marked
  `@skill("what it does, for the planner", seconds=20)`. A skill written `run(game, target)`
  (`Skill.takes_target`) is a step like "talk_to Professor Oak": the press worker splits at the
  first space. Optional hooks: `state(game)`, `options(game)` (the steps that make sense now),
  `objective(game)` (the goal without a `!goal`), `milestone(game)`, `suggest(game)` (see
  guidance), `look(game)` (extra for `!look`), `progress(game)` (a number that grows as the game
  goes on, by its own record: what self-play ranks runs by). Skill names
  must not clash with commands. GTA: minimap route reading + `drive_route`, `run_route`,
  `shoot_nearest`, `pick_lock`.
- `Game`, what a skill gets: `frame()` (a `Frame`: `rgb(x, y)`), `press(*commands)` in chat words,
  `hold(buttons={"RT": 0.8}, sticks={"left": (x, y)})` (gamepad and log), `memory(address)`,
  `poke(address, value)` and `rom` (PyBoy: the cartridge's bytes), `wait(s)`, `tick()` (15 fps). Every wait raises `Stop`
  when the planner moves on, the mode changes, the bot quits or `seconds` run out. `run_skill`
  turns the end into the outcome text and always lets go of the controller.
- The press worker runs a skill in a daemon thread (`SKILL x`, then `SKILL x: how it ended`); the
  overlay's summary shows the running skill in brackets.
- The picture: `Screen` gets frames pushed by the backend (PyBoy) or pulls one from a window
  (`[game].capture`, `WindowCapture`: Windows, mss, client area, DPI-aware). Stdlib only in the
  core; a skills file may use more.
- Tests: a fake Claude client (`conftest.FakeClient`), a fake Ollama `http.server`
  (`tests/test_llm.py`), fake frames and backends (`tests/test_agent.py`), a simulated Kanto
  (`tests/pokemon_world.py`, `tests/test_pokemon.py`).
