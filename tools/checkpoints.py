"""Replay checkpoints with the AI and see how far it gets, without watching the stream.

    !save brock                                      # during a run: keeps saves/brock.state
    python tools/checkpoints.py saves/brock.state saves/mtmoon.state --minutes 20
    python tools/checkpoints.py saves/pokemon_red.state --teacher --speed 0 --milestones 9 --minutes 120

Each checkpoint runs without a window (--show opens it) at 4x speed from a copy (the checkpoint is never overwritten), with
your config.toml and the AI on, until the game's milestone changes (it got there; --milestones N:
after N of them) or the time is up; --save-milestones keeps a checkpoint at each one reached,
a test set to measure a model on from every part of the story. --teacher plays the game's own suggested steps with no model
(provider "teacher"): it shows whether the skills and the story get there, and at --speed 0 (as
fast as the emulator goes) it records a run to learn from far faster than real time. One line per run goes to logs/checkpoints.csv: when, checkpoint, model, guidance, the milestone
it started on, the one it ended on, whether it got past, minutes. Its decisions go to [ai].record
like any run's, followed by the run's result (progress made: the game's own `progress` hook, event
flags set for Pokémon); --times N plays each checkpoint N times and --explore makes a share of the
decisions random, which is how self-play gets varied runs to learn from (tools/autopilot.py
--self-play). logs/last-run.log is the last checkpoint's log. Pokémon only: a console game
can't be put back to a saved moment.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import shutil
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from twitchplayeragent.__main__ import setup_logging  # noqa: E402
from twitchplayeragent.agent import Game  # noqa: E402
from twitchplayeragent.backends import make_backend  # noqa: E402
from twitchplayeragent.config import load_config  # noqa: E402
from twitchplayeragent.engine import Engine  # noqa: E402
from twitchplayeragent.llm import model_name, unavailable  # noqa: E402

RESULTS = Path("logs/checkpoints.csv")


def replay(configs: list[str], checkpoint: Path, minutes: float, speed: int, milestones: int = 1,
           teacher: bool = False, show: bool = False, save_milestones: bool = False,
           guidance: str = "", explore: float = 0.0) -> tuple[str, str, float, int]:
    """(milestone at the start, milestone at the end, minutes taken, progress made) for one
    checkpoint. The result goes to [ai].record after the run's decisions."""
    cfg = load_config(configs)
    cfg.ai.enabled, cfg.overlay.enabled = True, False
    cfg.ai.explore = explore
    if teacher:
        cfg.ai.provider = "teacher"
    cfg.ai.guidance = guidance or cfg.ai.guidance
    p = cfg.backend.pyboy
    p.window, p.speed, p.state_file = ("SDL2" if show else "null"), speed, "logs/checkpoint-run.state"
    Path(p.state_file).parent.mkdir(exist_ok=True)
    shutil.copy(checkpoint, p.state_file)  # autosave and quitting write to the copy
    backend, engine, stop = make_backend(cfg), Engine(cfg), threading.Event()
    backend.on_frame = engine.screen.set  # the screens recorded with each decision
    where = engine.hook("milestone") or engine.hook("objective")
    progress = engine.hook("progress") or (lambda game: 0)
    seen = {"start": "", "end": "", "first": None, "last": 0}

    async def nobody_chats():
        while not stop.is_set():
            await asyncio.sleep(0.5)
        return
        yield

    def play() -> None:
        try:
            asyncio.run(engine.run(nobody_chats(), backend))
        finally:
            stop.set()

    def watch() -> None:  # the milestone, every 2 s: a new one means it got there
        game, deadline = Game(backend, engine.screen, threading.Event(), seconds=1e9), time.monotonic() + 60 * minutes
        passed = lost = 0
        while not stop.is_set() and time.monotonic() < deadline:
            try:
                now, seen["last"] = where(game), progress(game)
                seen["first"] = seen["last"] if seen["first"] is None else seen["first"]
            except NotImplementedError:  # the emulator isn't up yet
                now = ""
            if now and now != seen["end"]:
                passed += bool(seen["end"])
                seen["start"], seen["end"] = seen["start"] or now, now
                if passed and save_milestones:  # a test set for later: one checkpoint per milestone reached
                    backend.save_state(f"{checkpoint.stem}-m{passed}-" + "-".join(now.lower().split()[:4]))
            if passed >= milestones:
                break
            try:  # the teacher past the story it can work out: free to walk, nothing suggested
                lost = lost + 1 if teacher and len(engine.hook("options")(game)) > 4 and not engine.hook("suggest")(game) else 0
            except Exception:
                lost = 0
            if lost >= 3:
                seen["end"] += " (the end of the story the teacher knows)"
                break
            time.sleep(2)
        stop.set()

    began = time.monotonic()
    backend.start()
    threading.Thread(target=play, daemon=True).start()
    threading.Thread(target=watch, daemon=True).start()
    backend.run_main_loop(stop)
    backend.stop()
    took, made = (time.monotonic() - began) / 60, seen["last"] - (seen["first"] or 0)
    engine.planner.end_run({"checkpoint": checkpoint.name, "started on": seen["start"], "ended on": seen["end"],
                            "got past": bool(seen["start"] and seen["end"] != seen["start"]),
                            "progress": made, "minutes": round(took, 2), "explore": explore})
    return seen["start"], seen["end"], took, made


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("checkpoints", nargs="+", type=Path, help="saves/<name>.state files from !save")
    p.add_argument("-c", "--config", action="append", help="default: config.toml")
    p.add_argument("--minutes", type=float, default=20, help="time limit for each checkpoint")
    p.add_argument("--speed", type=int, default=4, help="emulation speed (0: as fast as it goes)")
    p.add_argument("--milestones", type=int, default=1, help="stop after passing this many milestones")
    p.add_argument("--teacher", action="store_true", help="no model: play the game's own suggested steps")
    p.add_argument("--show", action="store_true", help="open the game window (slower at --speed 0)")
    p.add_argument("--guidance", choices=["steps", "goals", "none"],
                   help="what the model reads (default: your config); with --teacher, what gets recorded")
    p.add_argument("--explore", type=float, default=0.0,
                   help="share of decisions that take a random step (varied runs to learn from: --teacher, self-play)")
    p.add_argument("--times", type=int, default=1, help="play each checkpoint this many times (self-play)")
    p.add_argument("--save-milestones", action="store_true",
                   help="keep a checkpoint each time a milestone is reached (logs/<checkpoint>-m<n>-....state)")
    args = p.parse_args()
    configs = args.config or (["config.toml"] if Path("config.toml").is_file() else [])
    cfg = load_config(configs)
    if args.teacher:
        cfg.ai.provider = "teacher"
    cfg.ai.guidance = args.guidance or cfg.ai.guidance
    problem = unavailable(cfg)
    if problem:
        raise SystemExit(f"The AI can't run: {problem}")
    new, listener = not RESULTS.is_file(), setup_logging(False)
    for checkpoint in [c for c in args.checkpoints for _ in range(args.times)]:
        start, end, took, made = replay(configs, checkpoint, args.minutes, args.speed, args.milestones, args.teacher,
                                        args.show, args.save_milestones, args.guidance or "", args.explore)
        got_past = bool(start and end and end != start)
        print(f"{checkpoint.name}: {'got past' if got_past else 'stuck on'} \"{start}\" in {took:.1f} min"
              + (f" (now: {end})" if got_past else "") + f" (progress +{made})")
        RESULTS.parent.mkdir(exist_ok=True)
        with open(RESULTS, "a", newline="", encoding="utf-8") as fh:
            row = csv.writer(fh)
            if new:
                row.writerow(["when", "checkpoint", "model", "guidance", "started on", "ended on", "got past", "minutes"])
                new = False
            row.writerow([time.strftime("%Y-%m-%d %H:%M"), checkpoint.name, model_name(cfg), cfg.ai.guidance,
                          start, end, got_past, f"{took:.1f}"])
    listener.stop()


if __name__ == "__main__":
    main()
