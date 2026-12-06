"""The Twitch Plays engine: chat messages in, one queue of steps out. Anarchy appends every
input, democracy appends each round's winner, AI mode replaces the queue with each decision (its
steps may be skills, which play on their own), and a mode switch clears it. The decision methods
are synchronous and take `now`, so tests drive them directly; run() wires them to a chat source
and a backend."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from dataclasses import field as dc_field
from pathlib import Path
from typing import AsyncIterable

from .agent import Frame, Game, Screen, load_skills, run_skill
from .backends import Backend
from .chat import ChatMessage
from .commands import WAIT, parse_command, parse_mode_vote
from .config import Config, command_spec, describe_command
from .llm import DONE, Planner, counted, in_daemon_thread, unavailable
from .modes import DemocracyTally, Mode, ModeMeter
from .overlay import Overlay

log = logging.getLogger(__name__)


@dataclass
class View:
    """What the AI gets before a decision, read from the game by the skills file's hooks."""
    frame: Frame | None = None
    state: str = ""
    options: list[str] = dc_field(default_factory=list)  # the steps that make sense now; [] = all
    objective: str = ""  # what to do next when no !goal is set (Pokémon: the story's next step)
    milestone: str = ""  # the bigger goal it's part of ("Beat Brock"), for [ai] guidance = "goals"
    suggest: list[str] = dc_field(default_factory=list)  # the steps that do the objective, offered first


class Engine:
    def __init__(self, cfg: Config, overlay: Overlay | None = None, screen: Screen | None = None) -> None:
        self.cfg, self.overlay, self.screen = cfg, overlay, screen or Screen()
        m = cfg.meter
        self.meter = ModeMeter(m.to_democracy, m.to_anarchy, m.vote_lifetime, m.min_votes, Mode(m.start_mode))
        self.tally = DemocracyTally()
        self.round_ends_at: float | None = None
        self.queue: deque[str] = deque(maxlen=cfg.anarchy.max_queue)
        self.skills, self.hooks = load_skills(cfg.game.skills)
        clash = set(self.skills) & cfg.allowed_commands
        if clash:
            raise SystemExit(f"Skills named like commands: {sorted(clash)}. Rename them in {cfg.game.skills}.")
        self.planner = Planner(cfg, skills=self.skills)
        self.ai_on = cfg.ai.enabled  # !mode switches it too
        self.ai_summary = self.goal = ""  # goal: the streamer's !goal
        self.working_on = ""  # the goal or objective the AI worked on last
        self.running: str | None = None  # the skill playing now
        self.outcome = ""  # how the last skill ended, for the planner's next decision
        self.progress: list[tuple[str, str]] = []  # (step, how it ended) taken for what it works on
        self.stuck = ""  # said once in the next decision when a step keeps ending the same way
        self.choices: list[tuple[str, str]] = []  # (first step, the game's state) of recent decisions
        self.banned: dict[str, int] = {}  # step -> decisions it stays off the list after getting stuck on it
        self._stop_skill = threading.Event()
        self.backend: Backend | None = None
        self.recent: deque[str] = deque(maxlen=cfg.overlay.max_lines)  # the overlay's input lines
        saved = Path(cfg.overlay.ticker_file)  # the last !ticker beats the config default
        self.ticker = saved.read_text(encoding="utf-8").strip() if saved.is_file() else cfg.overlay.ticker
        self.pressing = self.thinking = False
        self._wake = asyncio.Event()  # tells the press worker there's something to press

    def hook(self, name: str):
        return getattr(self.hooks, name, None)

    @property
    def mode(self) -> Mode:
        return Mode.AI if self.ai_on else self.meter.mode

    def handle(self, msg: ChatMessage, now: float) -> None:
        """One chat message."""
        word, _, rest = msg.text.strip().partition(" ")
        streamer = {"!ticker": self.set_ticker, "!mode": self.force_mode, "!goal": self.set_goal,
                    "!look": self.look, "!save": self.save}.get(word.lower())
        if streamer is not None:  # streamer commands, never game input
            if msg.mod:
                streamer(rest, msg.display)
            return
        if self.ai_on:  # all chat goes to the AI
            self.planner.add(msg)
            return
        vote = parse_mode_vote(msg.text)
        if vote is not None:
            changed = self.meter.vote(msg.user, vote, now)
            anarchy, dem = self.meter.counts(now)
            log.info("%s votes %s (democracy %d / anarchy %d, need %d votes to switch)",
                     msg.display, vote.value, dem, anarchy, self.meter.min_votes)
            self.recent.append(f"{msg.display}  {vote.value}")
            if changed:
                self._switch(changed)
        elif self.mode is Mode.ANARCHY:
            command = self._command(msg.text)
            if command is not None:
                self.queue.append(command)
                log.info("%s: %s", msg.display, command)
                self.recent.append(f"{msg.display}  {command}")
                self._wake.set()
        else:  # democracy: one command (or "wait") per vote
            choice = WAIT if msg.text.strip().lower() == WAIT else self._command(msg.text)
            if choice is not None:
                if self.round_ends_at is None:  # the first vote opens the round
                    self.round_ends_at = now + self.cfg.democracy.window_seconds
                self.tally.vote(msg.user, choice)
                log.info("%s votes %s", msg.display, choice)
                self.recent.append(f"{msg.display}  {choice}")

    def _command(self, text: str) -> str | None:
        c = self.cfg
        return parse_command(text, c.allowed_commands, c.analog("button"), c.analog("stick"))

    def tick(self, now: float) -> None:
        """Advance the clocks: vote decay on the meter and the democracy round."""
        if self.ai_on:
            return
        changed = self.meter.update(now)
        if changed:
            self._switch(changed)
        if self.round_ends_at is not None and now >= self.round_ends_at:
            self.round_ends_at = None
            winner = self.tally.close()
            if winner is not None:
                log.info("Democracy chose %s", winner)
                if winner != WAIT:
                    self.queue.append(winner)
                self.recent.append(f">> {winner}")
                self._wake.set()

    def force_mode(self, name: str, by: str = "") -> None:
        """!mode anarchy|democracy|ai from the streamer or a moderator."""
        name = name.strip().lower()
        if name not in ("anarchy", "democracy", "ai"):
            log.info("!mode needs anarchy, democracy or ai, got %r", name)
            return
        problem = unavailable(self.cfg, check_server=False) if name == "ai" else ""
        if problem:
            log.warning("!mode ai ignored: %s", problem)
            return
        mode = Mode(name)
        changed, self.ai_on = mode is not self.mode, mode is Mode.AI
        if not self.ai_on:
            self.meter.force(mode)
        self.planner.buffer.clear()  # the AI only reads chat from after the switch
        log.info("Mode set to %s by %s", name.upper(), by or "the streamer")
        if changed:
            self._switch(mode)

    def set_ticker(self, text: str, by: str = "") -> None:
        """The scrolling message ("" hides it), saved for the next start."""
        self.ticker = " ".join(text.split())[:500]
        log.info("Ticker %s%s", f"set by {by}: " if by else "set: ", self.ticker or "(cleared)")
        path = Path(self.cfg.overlay.ticker_file)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.ticker, encoding="utf-8")
        except OSError as exc:
            log.warning("Couldn't save the ticker to %s: %s", path, exc)

    def set_goal(self, text: str, by: str = "") -> None:
        """!goal: what AI mode works toward, chat then only suggests ("" clears it, and the AI goes
        back to the game's own objective, if the skills file has one)."""
        self.goal = " ".join(text.split())[:300]
        log.info("Goal %s%s", f"set by {by}: " if by else "set: ", self.goal or "(cleared)")

    def look(self, _: str = "", by: str = "") -> None:
        """!look: log what the AI would read now, and the skills file's extra detail (Pokémon: a map
        of the walls around the player), to check what it sees without asking it anything."""
        if self.backend is None:
            log.info("!look: the game isn't running yet")
            return
        view = self.view(self.backend)
        game = Game(self.backend, self.screen, threading.Event(), seconds=5)
        extra = ""
        if self.hook("look"):
            try:
                extra = self.hook("look")(game)
            except Exception as exc:
                extra = f"(look failed: {exc!r})"
        log.info("!look\nGoal: %s\nState: %s\nOptions: %s\n%s", self.goal or view.objective or "(none)",
                 view.state or "(none)", "; ".join(view.options) or "(all)", extra)

    def save(self, name: str, by: str = "") -> None:
        """!save <name>: keep the game as it is now in saves/<name>.state, to test from it again."""
        if self.backend is not None:
            self.backend.save_state(name.strip() or "saved")

    def apply_ai(self, summary: str, steps: list[str]) -> None:
        """An AI decision: its steps replace those still waiting, and one that starts with the
        skill already running lets it carry on. No steps lets everything carry on; `done` clears the
        !goal when it's reached in the queue, and so does no steps with a !goal and nothing left."""
        if not steps and self.goal and not (self.running or self.queue):  # nothing left to do for it
            steps = [DONE]
        self.ai_summary = summary
        if not steps:
            return
        if steps[0] == self.running:
            steps = steps[1:]
        elif self.running:
            self._stop_skill.set()
        self.queue.clear()
        self.queue.extend(steps)
        self.recent.append(f">> {counted(steps) or self.running}")
        self._wake.set()

    def next_press(self) -> str | None:
        return self.queue.popleft() if self.queue else None

    @property
    def busy(self) -> bool:
        """Work left: presses queued or running, an open round, or chat the AI hasn't answered."""
        return bool(self.queue or self.pressing or self.thinking or self.round_ends_at is not None
                    or (self.ai_on and self.planner.buffer))

    def _switch(self, mode: Mode) -> None:
        log.info("Mode switched to %s", mode.value.upper())
        self._stop_skill.set()
        self.queue.clear()
        self.tally.close()
        self.round_ends_at = None
        self.recent.append(f"*** {mode.value.upper()} ***")

    def overlay_state(self, now: float) -> dict:
        """What the overlay page shows, JSON-ready."""
        return {
            "mode": self.mode.value, "inputs": list(self.recent),
            "summary": self.ai_summary + (f"  ({self.running})" if self.running else ""),
            "share": self.meter.democracy_share(now), "threshold": self.meter.threshold_for_switch(),
            "votes": self.tally.results(), "total_votes": self.tally.total, "ticker": self.ticker,
            "seconds_left": None if self.round_ends_at is None else max(0.0, self.round_ends_at - now),
        }

    async def run(self, chat: AsyncIterable[ChatMessage], backend: Backend) -> None:
        """Read chat, run the clocks, press, and ask the AI while it's on, until chat ends."""
        self.backend = backend
        jobs = [self._read_chat(chat), self._clock(), self._press_worker(backend), self._ai_loop(backend)]
        tasks = [asyncio.create_task(j) for j in jobs]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                t.result()  # surface errors
        finally:
            self._stop_skill.set()  # a skill thread ends at its next check
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _read_chat(self, chat: AsyncIterable[ChatMessage]) -> None:
        async for msg in chat:
            self.handle(msg, time.monotonic())
        while self.busy:  # chat ended (a replayed file): finish what's pending, then stop
            await asyncio.sleep(0.02)

    async def _clock(self) -> None:
        while True:
            now = time.monotonic()
            self.tick(now)
            if self.overlay is not None:
                self.overlay.update(self.overlay_state(now))
            await asyncio.sleep(0.25)

    @property
    def working(self) -> bool:
        """A !goal or the game's objective to work on: the AI then plays on its own, deciding again
        as soon as its steps are done, and chat only suggests."""
        return bool(self.goal or self.hook("objective"))

    async def _ai_loop(self, backend: Backend) -> None:
        loop = asyncio.get_running_loop()
        deadline = last = loop.time()
        while True:  # a fixed cadence: a slow call shortens the next wait instead of drifting
            deadline = max(deadline + self.cfg.ai.window_seconds, loop.time())
            while loop.time() < deadline:
                if self.ai_on and self.working and not (self.queue or self.pressing) and loop.time() - last > 0.1:
                    break
                await asyncio.sleep(0.05)
            last = loop.time()
            waiting = (self.queue or self.pressing) and not self.planner.buffer  # let a plan run to its end
            if self.ai_on and (self.planner.buffer or self.working) and not waiting:
                self.thinking = True
                try:
                    await self._decide(backend)
                finally:
                    self.thinking = False

    async def _decide(self, backend: Backend) -> None:
        view = await asyncio.to_thread(self.view, backend)
        goal = self.goal or self._own_goal(view)
        if self.cfg.ai.guidance == "steps" and view.suggest:  # the game's own next step, first
            view.options = list(dict.fromkeys(view.suggest + view.options))
        if self.banned:  # a step the AI got stuck on is off the list for a while: a small model ignores
            view.options = [o for o in view.options if o not in self.banned] or view.options  # "try something else"
            self.banned = {step: left - 1 for step, left in self.banned.items() if left > 1}
        if goal != self.working_on:  # a new goal, or the story moved on: count afresh
            self.working_on, self.progress = goal, []
            self.planner.previous = ""  # the 9b kept doing the story's steps after "!goal walk down"
        idle = not (self.queue or self.pressing)
        if len(view.options) == 1 and idle and not self.planner.buffer:  # nothing to choose: no model call
            log.info("AUTO: %s", view.options[0])
            self.apply_ai(self.ai_summary, view.options)
            return
        last = self.outcome  # _status says it once and clears it
        notes = [view.state, self._status()]
        if view.options:
            notes.append(f"Steps you can take now: {'; '.join(view.options)}.")
        asked = self.goal
        decision = await self.planner.decide(goal, view.frame, " ".join(filter(None, notes)), self._progress(),
                                             view.options, can_finish=bool(self.goal), idle=idle,
                                             suggested=view.suggest)  # recorded at any guidance: the label to learn
        if decision is None or not self.ai_on or self.goal != asked:  # !mode or !goal landed mid-call
            return
        if decision[1] and view.state:  # the same choice from the same spot: the game won't have it
            self.choices = [*self.choices[-2:], (decision[1][0], view.state)]
            if self.choices.count(self.choices[-1]) == 3:
                self.give_up(f"chose {decision[1][0]} 3 times and nothing changed (last: {last or 'nothing'})",
                             decision[1][0])
                return
        self.apply_ai(*decision)

    def give_up(self, why: str, step: str = "") -> None:
        """The game won't let a step happen ("!goal leave the building" before Oak gives you a
        Pokémon: he calls you back each time). A !goal is dropped, so the AI goes back to the game's
        objective; without one the next decision is told to try something else."""
        self.queue.clear()
        self.progress, self.choices = [], []
        if self.goal:
            log.warning("Goal dropped: %s", why)
            self.stuck = f'Gave up on "{self.goal}": {why}. The game may need something else done first.'
            self.goal = ""
        else:
            log.warning("Stuck: %s", why)
            self.stuck = f"Stuck: {why}. Try something else."
            if step:  # off the list for the next 10 decisions (the 2b healed 130 times after the note)
                self.banned[step] = 10

    def _own_goal(self, view: View) -> str:
        """The goal without a !goal, by [ai] guidance: the game's next step ("steps"), only the
        milestone it's part of ("goals"), or nothing to go on ("none": the model works it out)."""
        if not (view.objective or view.milestone):
            return ""
        return {"steps": view.objective, "goals": view.milestone or view.objective,
                "none": "Play the game to its end: work out what to do next yourself."}[self.cfg.ai.guidance]

    def _status(self) -> str:
        """For the planner: the skill running (or how the last one ended) and the steps still waiting."""
        notes = [f"Running {self.running}." if self.running else f"Last skill: {self.outcome}." if self.outcome else "",
                 f"Steps still waiting: {counted(list(self.queue))}." if self.queue else "", self.stuck]
        self.outcome = self.stuck = ""  # said once
        return " ".join(filter(None, notes))

    def _progress(self) -> str:
        """For the planner: the steps taken for the goal so far, repeats counted, each run with how
        its last step ended ("walk_down 8 times: now at x 17, y 10"). Without it the owner's 9b
        lost count across decisions and walked on past "walk down 8 squares"."""
        runs: list[list] = []  # [step, times, how the last one ended]
        for step, ended in self.progress:
            if runs and runs[-1][0] == step and runs[-1][2].split(" ")[0] == ended.split(" ")[0]:
                runs[-1][1:] = [runs[-1][1] + 1, ended]  # same step, same kind of ending ("now at…")
            else:
                runs.append([step, 1, ended])
        told = [f"{s} {'once' if n == 1 else f'{n} times'}" + (f": {e}" if e else "") for s, n, e in runs[-12:]]
        return ("earlier steps; then " if len(runs) > 12 else "") + "; then ".join(told)

    def view(self, backend: Backend) -> View:
        """The picture (with [ai].screenshots) and what the skills file's hooks read from the game."""
        game, view = Game(backend, self.screen, threading.Event(), seconds=5), View()
        view.frame = self.screen.get() if self.cfg.ai.screenshots or self.cfg.ai.record else None
        for name in ("state", "objective", "milestone", "options", "suggest"):
            if self.hook(name) is None:
                continue
            try:
                value = self.hook(name)(game)
                setattr(view, name, list(value) if name in ("options", "suggest") else value)
            except NotImplementedError:  # no emulator memory (a dry run)
                pass
            except Exception:  # a bug in the skills file: the rest of the view still counts
                log.warning("The skills file's %s() failed (traceback in logs/last-run.log)", name)
                log.debug("%s() failed", name, exc_info=True)
        return view

    async def _press_worker(self, backend: Backend) -> None:
        while True:
            step = self.next_press()
            if step is None:
                self._wake.clear()
                await self._wake.wait()
                continue
            if step == DONE:  # the AI's steps for the goal are all done, and so is the goal
                log.info("Goal reached, says the AI: %s", self.goal or "(none was set)")
                self.goal, self.progress = "", []
                continue
            self.pressing, ended = True, ""
            name, _, target = step.partition(" ")  # a skill with a target: "talk_to Professor Oak"
            if name in self.skills:  # plays on its own until it ends or the planner moves on
                self.running = step
                self._stop_skill.clear()
                log.info("SKILL %s", step)
                game = Game(backend, self.screen, self._stop_skill, self.skills[name].seconds)
                ended = await in_daemon_thread(run_skill, self.skills[name], game, target)  # Ctrl+C won't wait on it
                self.outcome = f"{step}: {ended}"
                log.info("SKILL %s", self.outcome)
                self.running = None
            else:
                spec = command_spec(self.cfg.game.commands, step)  # a controller command: say what it does
                log.info("INPUT %s%s", step, f": {describe_command(spec)}" if spec else "")
                await in_daemon_thread(backend.press, step)
            if self.ai_on and self.working:
                self.progress.append((step, ended))
                del self.progress[:-500]
                if ended and self.progress[-3:] == [(step, ended)] * 3:  # the 9b chose a Pokédex 9 times over
                    self.give_up(f"{step} ended the same way 3 times in a row ({ended})", step)
            self.pressing = False
