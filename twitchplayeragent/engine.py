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


class Engine:
    def __init__(self, cfg: Config, overlay: Overlay | None = None, screen: Screen | None = None) -> None:
        self.cfg, self.overlay, self.screen = cfg, overlay, screen or Screen()
        m = cfg.meter
        self.meter = ModeMeter(m.to_democracy, m.to_anarchy, m.vote_lifetime, m.min_votes, Mode(m.start_mode))
        self.tally = DemocracyTally()
        self.round_ends_at: float | None = None
        self.queue: deque[str] = deque(maxlen=cfg.anarchy.max_queue)
        self.skills, self.game_state = load_skills(cfg.game.skills)
        clash = set(self.skills) & cfg.allowed_commands
        if clash:
            raise SystemExit(f"Skills named like commands: {sorted(clash)}. Rename them in {cfg.game.skills}.")
        self.planner = Planner(cfg, skills=self.skills)
        self.ai_on = cfg.ai.enabled  # !mode switches it too
        self.ai_summary = self.goal = ""
        self.running: str | None = None  # the skill playing now
        self.outcome = ""  # how the last skill ended, for the planner's next decision
        self.progress: list[tuple[str, str]] = []  # (step, how it ended) taken for the goal so far
        self._last_state, self._acted = "", False  # to tell the planner when its steps changed nothing
        self._stop_skill = threading.Event()
        self.recent: deque[str] = deque(maxlen=cfg.overlay.max_lines)  # the overlay's input lines
        saved = Path(cfg.overlay.ticker_file)  # the last !ticker beats the config default
        self.ticker = saved.read_text(encoding="utf-8").strip() if saved.is_file() else cfg.overlay.ticker
        self.pressing = self.thinking = False
        self._wake = asyncio.Event()  # tells the press worker there's something to press

    @property
    def mode(self) -> Mode:
        return Mode.AI if self.ai_on else self.meter.mode

    def handle(self, msg: ChatMessage, now: float) -> None:
        """One chat message."""
        word, _, rest = msg.text.strip().partition(" ")
        streamer = {"!ticker": self.set_ticker, "!mode": self.force_mode, "!goal": self.set_goal}.get(word.lower())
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
        """!goal: what AI mode works toward, chat then only suggests ("" clears it)."""
        self.goal, self.progress = " ".join(text.split())[:300], []
        log.info("Goal %s%s", f"set by {by}: " if by else "set: ", self.goal or "(cleared)")

    def apply_ai(self, summary: str, steps: list[str]) -> None:
        """An AI decision: its steps replace those still waiting, and one that starts with the
        skill already running lets it carry on. No steps lets everything carry on; `done` clears the
        goal when it's reached in the queue, and so does no steps with a goal and nothing left to run."""
        if not steps and self.goal and not (self.running or self.queue):  # nothing left to do for it
            steps = [DONE]
        self.ai_summary, self._acted = summary, bool(steps)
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

    async def _ai_loop(self, backend: Backend) -> None:
        loop = asyncio.get_running_loop()
        deadline = last = loop.time()
        while True:  # a fixed cadence: a slow call shortens the next wait instead of drifting
            deadline = max(deadline + self.cfg.ai.window_seconds, loop.time())
            while loop.time() < deadline:  # with a goal, decide again as soon as the steps are done
                if self.ai_on and self.goal and not (self.queue or self.pressing) and loop.time() - last > 0.5:
                    deadline = loop.time()
                    break
                await asyncio.sleep(0.05)
            last = loop.time()
            busy = self.goal and (self.queue or self.pressing) and not self.planner.buffer
            if self.ai_on and (self.planner.buffer or self.goal) and not busy:  # with a goal it plays on its own
                # (and lets its steps finish: a new plan mid-way dropped the owner's walk_left)
                self.thinking = True
                status = self._status()
                frame, state, targeted = await asyncio.to_thread(self._look, backend)
                unchanged = state and state == self._last_state and self._acted
                self._last_state = state
                if unchanged:  # small models don't notice on their own
                    state += " This is the same as before your last steps: they changed nothing (a wall? a text box?). Try something else."
                aims = f"Steps with a target right now: {'; '.join(targeted)}." if targeted else ""
                decision = await self.planner.decide(self.goal, frame, " ".join(filter(None, [state, status, aims])),
                                                     self._progress(), targeted)
                self.thinking = False
                if decision is not None and self.ai_on:  # a !mode switch may land mid-call
                    self.apply_ai(*decision)

    def _status(self) -> str:
        """For the planner: the skill running (or how the last one ended) and the steps still waiting."""
        notes = [f"Running {self.running}." if self.running else f"Last skill: {self.outcome}." if self.outcome else "",
                 f"Steps still waiting: {counted(list(self.queue))}." if self.queue else ""]
        self.outcome = ""  # said once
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

    def _look(self, backend: Backend) -> tuple[Frame | None, str, list[str]]:
        """The picture for the planner (with [ai].screenshots), the game's own state text, and the
        steps of skills with a target that make sense now ("go_to Professor Oak")."""
        state, targeted, game = "", [], Game(backend, self.screen, threading.Event(), seconds=5)
        try:
            state = self.game_state(game) if self.game_state is not None else ""
            targeted = [f"{s.name} {t}" for s in self.skills.values() if s.targets for t in s.targets(game)]
        except Exception as exc:  # e.g. no emulator memory in a dry run
            log.debug("No game state: %s", exc)
        return (self.screen.get() if self.cfg.ai.screenshots else None), state, targeted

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
            name, _, target = step.partition(" ")  # a skill with a target: "go_to Professor Oak"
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
            if self.goal and self.ai_on:
                self.progress.append((step, ended))
                del self.progress[:-500]
                if ended and self.progress[-3:] == [(step, ended)] * 3:  # the 9b chose a Pokédex 9 times over
                    log.warning("Goal dropped: %s ended the same way 3 times in a row (%s)", step, ended)
                    self.goal, self.progress = "", []
                    self.queue.clear()
            self.pressing = False
