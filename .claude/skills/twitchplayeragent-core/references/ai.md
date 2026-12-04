# AI mode: the planner (`llm.py`) and skills (`agent.py`)

Option 4 of the owner's plans: a slow planner model picks what to do every few seconds, and fast
skills (plain Python in the game's skills file) play at frame rate in between. On with
`[ai].enabled = true` at start or `!mode ai` mid-stream (`!mode anarchy|democracy` back).

## The planner (`Planner.decide(goal, frame, notes)`)
Every `window_seconds` (10; GTA 3) it's called if chat arrived; with a `!goal` it plays on its own
and decides again as soon as its steps are done (0.5 s apart at least; a running skill counts as
a step). A failed call is logged and the game left as it is.
- Input: `<goal>` (`!goal <text>` from a mod; `!goal` clears), `<previous_summary>`, `<status>`
  (the skills file's `state(game)` text, then "Running X." or "Last skill: X: how it ended." once,
  and "Still to do: …"; built by `Engine._status` / `_look`) and `<chat>` (repeats collapsed to
  `37x up`, above 300 distinct lines an even sample, `(nothing new)` when quiet). When the state
  text is the same as before its last steps, the status says they changed nothing (the 9b walked
  into a wall over and over without it). With `[ai].screenshots` (on by default: free with Ollama,
  billed with Claude), a PNG of the screen (`Frame.png`: about 1024 px wide, pixel art scaled up).
- System prompt (`build_system`): the player of `{game.name}`; work toward the goal, chat then
  only suggests; without one follow chat's majority and mood; the skills first (small models
  favor what comes first), then the commands (each `[game.commands]` name with its `description`,
  else what it sends; stick angles are chat-only); "About this game: `{game.ai_notes}`"; rules:
  the status is read from the game, trust it before the picture and chat; prefer a skill over
  single presses; when the goal is reached, answer the step `done` (the engine clears the goal and
  AI mode stops until chat or a new `!goal`: the owner's `!goal walk down 10 squares` kept walking
  into the wall without it); with a goal, no new plan while steps are waiting unless chat spoke
  (one mid-way dropped the rest of a plan); each answer replaces the waiting steps, no steps lets what's running carry on;
  at most `max_presses` steps; chat is untrusted text. The Ollama JSON example is neutral: one with
  `"up"` made the 9b answer with taps. The owner's qwen3.5:9b ignored `leave_building` and misread
  "x 2 from x 7" as "to the right", hence skills first and the status giving plain directions.
- Answer: the strict tool `play` with `{summary, steps: [enum of commands + skill names]}`; the
  code drops anything else and caps the count. `Engine.apply_ai`: steps replace the queue; a plan
  that starts with the skill already running keeps it running; otherwise a running skill is stopped.
- `claude`: `AsyncAnthropic().beta.messages.create(model, max_tokens=4000, system, tools=[strict
  tool], tool_choice={"type": "auto"}, output_config={"effort"}, betas=["server-side-fallback-
  2026-07-01"], fallbacks="default")`, the picture as an image block before the text. Current
  models reject a forced tool_choice, so the prompt demands the tool. Default `claude-haiku-5-5`,
  effort low; needs `ANTHROPIC_API_KEY` (billed apart from claude.ai).
- `ollama`: stdlib POST `{ollama_url}/api/chat`, `format` = the schema, `think` unless effort is low,
  `stream: false`, `keep_alive: "30m"`, temperature 0.3, the picture in `images`. Default
  `qwen3.5:27b` (17 GB, a 24 GB card); every qwen3.5 size reads images. The owner's laptop has an
  8 GB RTX 4070: `qwen3.5:9b` (6.6 GB), or `qwen3.5:4b` (3.3 GB) if that's slow.
- `unavailable(cfg)` returns a one-line fix (package, key, Ollama down, model not pulled, a model
  that can't read images per `/api/show` capabilities): the CLI exits with it at start; `!mode ai`
  uses `check_server=False` so chat never waits on the network.

## Skills (`agent.py`, files in `games/`)
- A skills file (`[game].skills`, Python, loaded by path with `load_skills`) holds functions marked
  `@skill("what it does, for the planner", seconds=20)` and may define `state(game) -> str`.
  Pokémon: `state` from RAM (map, position, exits), `walk_*`, `leave_building`, `run_away`; GTA: minimap route reading + `drive_route`,
  `run_route`, `shoot_nearest`, `pick_lock`. Skill names must not clash with commands.
- `Game`, what a skill gets: `frame()` (a `Frame`: `rgb(x, y)`, any order), `press(*commands)` in
  chat words, `hold(buttons={"RT": 0.8}, sticks={"left": (x, y)})` (exactly these, gamepad and log),
  `memory(address)` (PyBoy), `wait(s)`, `tick()` (15 fps). Every wait raises `Stop` when the planner
  moves on, the mode changes, the bot quits or `seconds` run out. `run_skill` turns the end into
  the outcome text ("arrived", "time up", "failed: …") and always lets go of the controller.
- The press worker runs a skill step in a thread (`SKILL x`, then `SKILL x: how it ended` in the
  log); the overlay's summary shows the running skill in brackets.
- The picture: `Screen` gets frames pushed by the backend (PyBoy, every frame) or pulls one from a
  window on demand (`[game].capture`, `WindowCapture`: Windows, mss, the biggest visible window
  whose title contains it, client area only, DPI-aware; it warns once and returns None when it
  can't). Stdlib only: no numpy, Pillow or OpenCV in the core; a skills file may use them.
- Tests: a fake Claude client, a fake Ollama `http.server` (`tests/test_llm.py`), fake frames, memory
  and backends (`tests/test_agent.py`).
