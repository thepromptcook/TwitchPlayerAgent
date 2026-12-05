"""Shared test helpers: `from conftest import FakeClient, drain, gta_cfg, make_cfg, msg`."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from twitchplayeragent.chat import ChatMessage
from twitchplayeragent.config import Config, load_config
from twitchplayeragent.llm import TOOL_NAME, Planner


@pytest.fixture(autouse=True)
def no_decision_log(monkeypatch):
    """Tests don't add to logs/decisions.jsonl; one that sets an absolute [ai].record still records."""
    real = Planner.record
    monkeypatch.setattr(Planner, "record", lambda self, entry, frame=None: real(self, entry, frame)
                        if Path(self.cfg.ai.record).is_absolute() else None)


def msg(user: str, text: str, mod: bool = False) -> ChatMessage:
    return ChatMessage(user, user, text, mod)


def make_cfg(**sections) -> Config:
    """Defaults with overrides per section, e.g. make_cfg(meter={"min_votes": 1})."""
    cfg = Config()
    for section, values in sections.items():
        for key, value in values.items():
            setattr(getattr(cfg, section), key, value)
    cfg.validate()
    return cfg


def gta_cfg() -> Config:
    return load_config(["config.example.toml", "games/gta6.toml"])


def drain(engine) -> list[str]:
    """Every press the engine has queued, in order."""
    return list(iter(engine.next_press, None))


class FakeClient:
    """Stands in for anthropic.AsyncAnthropic: records calls, returns canned answers."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        block = SimpleNamespace(type="tool_use", name=TOOL_NAME, input=answer)
        return SimpleNamespace(stop_reason="tool_use", content=[block])
