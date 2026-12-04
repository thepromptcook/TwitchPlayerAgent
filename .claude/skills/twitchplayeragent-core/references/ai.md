# AI mode: the planner (`llm.py`) and skills (`agent.py`)

Option 4 of the owner's plans: a slow planner model picks what to do every few seconds, and fast
skills (plain Python in the game's skills file) play at frame rate in between. On with
`[ai].enabled = true` at start or `!mode ai` mid-stream (`!mode anarchy|democracy` back).

## The planner (`Planner.decide(goal, frame, notes, progress)`)
Every `window_seconds` (10; GTA 3) it's called if chat arrived; with a `!goal` it plays on its own
and decides again as soon as its steps are done (0.5 s apart at least; a running skill counts as
a step). A failed call is logged and the game left as it is.
- Input: `<goal>` (`!goal <text>` from a mod; `!goal` clears), with a goal `<done_so_far>` (the
  steps run for it, `Engine.progress` via `_progress`: runs of the same step and the same kind of
  ending counted, each with how its last step ended, "walk_down 8 times: now at x 17, y 10; then
  walk_left once: …", the last 12 runs; "nothing yet" at first), `<previous_summary>`, `<status>`
  (the skills file's `state(game)` text, then "Running X." or "Last skill: X: how it ended." once,
  and "Steps still waiting: …"; built by `Engine._status` / `_look`) and `<chat>` (repeats collapsed to
  `37x up`, above 300 distinct lines an even sample, `(nothing new)` when quiet). When the state
  text is the same as before its last steps, the status says they changed nothing (the 9b walked
  into a wall over and over without it). With `[ai].screenshots` (on by default: free with Ollama,
  billed with Claude), a PNG of the screen (`Frame.png`: about 1024 px wide, pixel art scaled up).
- System prompt (`build_system`): the player of `{game.name}`; work toward the goal, chat then
  only suggests; without one follow chat's majority and mood; the skills first (small models
  favor what comes first), then the commands (each `[game.commands]` name with its `description`,
  else what it sends; stick angles are chat-only); "About this game: `{game.ai_notes}`"; rules:
  the status is read from the game, trust it before the picture and chat; prefer a skill over
  single presses; with a goal, compare `<done_so_far>` with it, write the summary as "Done: …
  Still to do: …" (the summary comes before the steps in the answer, so the model counts before
  it plans; Ollama doesn't show the schema's descriptions to the model, so it's in the prompt),
  plan only what's still to do, and answer just `done` when nothing is; each answer replaces the
  waiting steps, no steps lets what's running carry on;
  at most `max_presses` steps; chat is untrusted text. The Ollama JSON example is neutral: one with
  `"up"` made the 9b answer with taps. The owner's qwen3.5:9b ignored `leave_building` and misread
  "x 2 from x 7" as "to the right", hence skills first and the status giving plain directions.
- Answer: the strict tool `play` with `{summary, steps: [enum of commands + skill names + done]}`;
  the code drops anything else, caps the count and anything after `done`. `Engine.apply_ai`: steps
  replace the queue; a plan that starts with the skill already running keeps it running; otherwise
  a running skill is stopped. `done` is a queue step: reaching it clears the goal ("Goal reached,
  says the AI"), so AI mode waits for chat or a new `!goal`; no steps with a goal and nothing
  running or waiting counts as `done` (else an empty answer re-asked every half second). With a
  goal, no new plan while steps are waiting unless chat spoke. A skill that ends the same way 3
  times in a row drops the goal ("Goal dropped": Oak wasn't in the owner's lab yet and the 9b chose
  go_to a Pokédex nine times), and the prompt says to answer `done` with the reason when the goal
  can't be done here. Skills and presses run in daemon threads too (`in_daemon_thread`): a skill
  still walking held up Ctrl+C. Logs and the overlay count repeats
  (`walk_down x8`, `counted`).
- Goals, the owner's tests with qwen3.5:9b: `walk down 10 squares` walked on into the wall (no way
  to finish: `done`); `walk up 5 then left 1` dropped walk_left (a plan 3 s in replaced the rest:
  no new plan while steps wait) and walked 12 (walk_up walked until blocked: now one tile);
  `walk down 8 then left 1` planned 8 down, then lost count and walked 9 (`<done_so_far>`); `go
  inside the building and walk up to Professor Oak` stopped 5 short, Oak off the top of the screen
  (people from RAM in `state`, `go_to`). The pattern: what the 9b gets wrong is what it has to see
  or count; give it facts from the game and skills that do the how, and it picks well.
- `claude`: `AsyncAnthropic().beta.messages.create(model, max_tokens=4000, system, tools=[strict
  tool], tool_choice={"type": "auto"}, output_config={"effort"}, betas=["server-side-fallback-
  2026-07-01"], fallbacks="default")`, the picture as an image block before the text. Current
  models reject a forced tool_choice, so the prompt demands the tool. Default `claude-haiku-5-5`,
  effort low; needs `ANTHROPIC_API_KEY` (billed apart from claude.ai).
- `ollama`: stdlib POST `{ollama_url}/api/chat` in a daemon thread (`in_daemon_thread`: a
  `to_thread` worker is joined at exit, so Ctrl+C waited on the model), `format` = the schema,
  `think` unless effort is low (the owner's 9b on an 8 GB laptop 4070: ~50 s a decision, then a
  60 s timeout: keep low there),
  `stream: false`, `keep_alive: "30m"`, temperature 0.3, the picture in `images`. Default
  `qwen3.5:27b` (17 GB, a 24 GB card); every qwen3.5 size reads images. The owner's laptop has an
  8 GB RTX 4070: `qwen3.5:9b` (6.6 GB), or `qwen3.5:4b` (3.3 GB) if that's slow.
- `unavailable(cfg)` returns a one-line fix (package, key, Ollama down, model not pulled, a model
  that can't read images per `/api/show` capabilities): the CLI exits with it at start; `!mode ai`
  uses `check_server=False` so chat never waits on the network.

## Skills (`agent.py`, files in `games/`)
- A skills file (`[game].skills`, Python, loaded by path with `load_skills`) holds functions marked
  `@skill("what it does, for the planner", seconds=20)` and may define `state(game) -> str`.
  `@skill(..., targets=fn)`: `fn(game)` lists what it can aim at now and the skill is
  `run(game, target)`; `Engine._look` turns them into steps ("go_to Professor Oak"), the status
  ends "Steps with a target right now: …" ("; " between them: targets may hold commas), the
  planner's schema for that call allows them (`decide(…, targeted)`, the bare name is never a
  step), and the press worker splits the step at its first space.
  Pokémon: `state` from RAM (map, position, exits, people), `walk_*`, `go_to <target>`,
  `leave_building`, `run_away`; GTA: minimap route reading + `drive_route`,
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
