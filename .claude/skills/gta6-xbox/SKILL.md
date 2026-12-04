---
name: gta6-xbox
description: GTA VI on an Xbox Series X|S through Xbox Remote Play and a virtual Xbox controller (games/gta6.toml) - how the bridge works, why the commands are mapped as they are, tuning, and what's unverified. Use with twitchplayeragent-core when setting up, tuning or debugging GTA VI, or adding another controller game.
---

# GTA VI on Xbox (`games/gta6.toml`)

GTA VI is console-only (PS5, Xbox Series X|S; PC later). The bot is a virtual Xbox 360 controller
(`GamepadBackend`: vgamepad + ViGEmBus) and Xbox Remote Play in the Xbox app forwards it to the
console. All of the game is `games/gta6.toml`, layered on the owner's config; the owner's steps
are in the README ("GTA 6 on Xbox").

## Must-knows
- **The Xbox app only looks for controllers when it starts.** Start the bot, then fully quit
  (tray icon or Task Manager) and reopen the Xbox app; closing the Remote Play window isn't
  enough. The pad worked in `joy.cpl` but Remote Play ignored it until then (verified on the
  owner's PC); `GamepadBackend.start` logs the reminder.
- **Default** control scheme: Classic moves run to A and jump to X. **Story mode only**: GTA Online
  has anti-cheat and other players.
- Keep the Remote Play window in front (it likely reads controllers only while focused); a PC left
  alone and managed from a phone suits this.
- OBS: a Window Capture of the Xbox app (or a capture card) under the Browser Source, whose game
  area is transparent with no emulator; Application Audio Capture of the Xbox app for sound;
  Twitch content classification for a mature game.

## How the commands are mapped
- The controller layer comes from the core (`controller_inputs()`, see `twitchplayeragent-core`):
  every input by its own name, `rt30%` amounts, `ls45at30%` angles and `hold` versions. GTA only
  tunes `lsup`/`lsdown` to 1 s steps (other left-stick pushes 0.6 s, the right stick 0.3 s) and adds
  shortcuts. The terminal logs what each sends: `INPUT ls45at30%: left stick 45° 30% for 0.6s`.
- Shortcuts that stay on until repeated or `stop` (a `release` command): `goforward`/`gobackward`/`goleftward`/
  `gorightward` (a new direction on the same stick replaces the old), `sprint` (stick up + LS: GTA VI
  runs on a left-stick click), `drive` (RT), `reverse` (LT), `aim` (LT; it locks on). Momentary
  commands act on top, so `lsleft` steers while `drive` holds RT. `aim` and `reverse` both toggle
  LT: typing one while the other is on turns LT off.
- Tap shortcuts: `jump` A, `crouch` B, `melee` X, `enter` Y, `cover` RB, `holster` LB, `shoot` RT,
  `start` Menu, `handbrake` A for 0.6 s. `lookleft`/`lookright`/`lookup`/`lookdown`/`lookback` push
  the right stick partway, tuned for turning; to turn further, raise their `seconds` or `x`.
- Left out: the Xbox button (it would give chat the console's guide: settings, store, sign-out) and
  pressing two inputs in the same instant (holding them works). Since the owner's rule, chat can pause (`menu`) and
  open the map (`view`); the AI notes tell the AI to avoid both unless chat clearly asks.
- `[anarchy].max_queue = 10` (commands last up to a second, so the backlog stays short) and 5 s
  democracy rounds (Pokémon's 20 s is too slow for driving).
- AI mode: the prompt lists every command (its `description`, or what it sends), and `ai_notes`
  says what each input does in GTA. It can't see the screen, so explicit commands work best.

## AI mode (option 4: the planner and skills)
- `games/gta6.toml` turns it on: `skills = "games/gta6.py"`, `capture = "Xbox"` (the planner and
  skills see the Xbox app's window), `[ai] window_seconds = 3` and `screenshots = true` (off by default: Pokémon reads its memory).
- `games/gta6.py`: `route_angle(frame)` finds the GPS line near the player on the minimap (pixels
  close to `ROUTE_COLORS` inside `MINIMAP`, every third pixel, a ring around the arrow) and returns
  its direction, 0 = the camera's way. `drive_route` steers toward it with RT eased in turns,
  `run_route` pushes the stick that way with LS held, both until no route for 2 s or 20 s pass.
  `shoot_nearest` holds LT (the game locks on) and fires 5 shots. `pick_lock` sweeps the right
  stick around in 10° steps. `state` tells the planner which way the route goes.
- The capture grabs screen pixels: the Xbox app's window must be visible, not minimized or covered
  (it already has to be in front for the controller). If it can't, the log says why once.
- Unverified until the owner sends screenshots: `MINIMAP` and `ROUTE_COLORS` are guesses from
  earlier GTA games, and the lock minigame's screen. Tune them in `games/gta6.py`; the planner's
  state line ("No GPS route…") and `INPUT`/`SKILL` log lines show whether they work.
- Each decision sends a screenshot (about 700 image tokens with Claude) every 3 s while AI mode
  is on and there's chat or a goal; raise `window_seconds` to spend less.

## Gameplay the owner described
- Locked car: `y`, `y` again to slim jim it, then a lock minigame: hold the right stick at the angle
  shown, `holdrs<degrees>`. A new `holdrs…` replaces the old angle, so chat can sweep (`holdrs90`,
  `holdrs100`…) without letting go; `stop` or the same command again releases it.

## Unverified (only checkable on the owner's PC)
- The button map comes from published Default-scheme guides; handbrake on A and running on an LS
  click are the least certain. The camera turn sizes likely need tuning to GTA's sensitivity.
- Remote Play adds roughly 50–100 ms on top of Twitch's delay.
- ViGEmBus is retired upstream (no updates) but still installs and works; a Windows update could
  break it.
