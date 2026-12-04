# Rules: chat grammar, modes, engine

## Grammar (`commands.py`)
- A message counts only if the **whole message**, trimmed and lowercased, is a command.
- The vocabulary is `Config.allowed_commands` (parser and AI schema alike): `[game].buttons` from
  `ALL_BUTTONS` (a b up down left right start select; `DEFAULT_BUTTONS` leaves out select), or a
  controller game's `[game.commands]` names (lowercase letters, never `wait`/`anarchy`/`democracy`).
- `parse_command`: one command per message in both modes (democracy also takes `wait`); no repeat
  counts or combined inputs, the owner's simplification (the 2014 stream took `start9`, `upleft`).
  `parse_mode_vote`: `anarchy` / `democracy`, in any mode.
- Amounts (`AMOUNT`), for `[game.commands]` entries with `analog = true`: a trigger takes how far,
  `rt30%` (0–100, the `%` required); a stick needs a direction in degrees clockwise from up, `ls45`
  (0–360), and may add how far, `ls45at30%`. A number without `%` is always an angle. The canonical
  text (`ls045at030%` → `ls45at30%`) is the vote key and what the backend gets; `command_spec`
  (`config.py`) turns it into the entry with `value` or `x`/`y` applied. Analog sticks aren't in
  `allowed_commands`, so the AI can't use angles.

## Modes (`modes.py`)
- `ModeMeter`: each user's latest vote lives `vote_lifetime` (60 s). Anarchy → democracy at a
  democracy share ≥ `to_democracy` (0.80), back at an anarchy share ≥ `to_anarchy` (0.50), never on
  fewer than `min_votes` (5). An idle bar reads 0 % democracy. `threshold_for_switch()` places the
  bar's marker; `force(mode)` (for `!mode`) switches and forgets the votes.
- `DemocracyTally`: one command per user per round (a later message replaces it), ties to the
  command voted first, `close()` returns the winner and resets.

## Engine (`engine.py`)
One `deque` of presses, `maxlen = [anarchy].max_queue` (oldest dropped):
- anarchy appends every valid command;
- democracy: the first vote opens a `window_seconds` round; `tick` closes it and appends the
  winner (`wait` adds nothing);
- AI (`ai_on`, shown as `Mode.AI`, never set by the meter): every message goes to the `Planner`;
  each decision's steps (commands or skills) **replace** the queue (`apply_ai`, see
  [ai](ai.md)); mode votes are ordinary chat;
- a mode switch clears the queue, tally and round, and stops a running skill.

Streamer commands (first word, any case) are never game input and need `ChatMessage.mod` (the
`mod` tag or a `broadcaster/` badge; terminal chat counts):
- `!mode anarchy|democracy|ai` (`force_mode`): `ai` first checks `unavailable(cfg,
  check_server=False)`, so chat never waits on the network, and stays put with a logged reason;
  any switch clears the AI's unread chat.
- `!goal <text>` (`set_goal`): what AI mode works toward, ≤ 300 characters; `!goal` alone clears, and so does the AI's step `done` when the queue reaches it. Without one, the AI works on the game's own objective (Pokémon: the story). `!look` logs what the AI sees; `!save <name>` keeps a save state.
- `!ticker <text>` (`set_ticker`): spaces normalized, ≤ 500 characters, saved to `ticker_file`,
  which beats `[overlay].ticker` at the next start even when empty; `!ticker` alone clears.

`recent` holds the overlay's lines (`user  input`, `>> winner`, `*** MODE ***`) and
`overlay_state(now)` is the page's JSON. `run(chat, backend)` runs the chat reader, a 0.25 s clock
(tick + overlay state), the press worker (`asyncio.to_thread(backend.press)`, woken by an Event)
and the AI loop (fixed cadence; calls only while `ai_on` and chat arrived). When chat ends (a
replayed file) it waits while `busy` (presses queued or running, an open round, an AI call or
unread chat), then returns. It logs `user: command`, votes with live counts, `Democracy chose X`
and `INPUT a`, or for `[game.commands]` `INPUT jump: A for 0.1s` (`describe_command`):
the owner relies on these to see input working, and doesn't want commands called buttons.
