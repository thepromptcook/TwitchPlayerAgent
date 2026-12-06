import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from conftest import FakeClient, gta_cfg, make_cfg, msg
from twitchplayeragent.backends import LogBackend
from twitchplayeragent.config import Config
from twitchplayeragent.engine import Engine
from twitchplayeragent.agent import Frame, load_skills
from twitchplayeragent.llm import TOOL_NAME, Planner, format_chat, unavailable
from twitchplayeragent.modes import Mode


def ai_cfg(**ai):
    return make_cfg(ai={"enabled": True, **ai})


def test_the_ai_only_knows_the_games_commands():
    pokemon = Planner(Config())
    assert pokemon.schema["properties"]["steps"]["items"]["enum"] == ["a", "b", "down", "left", "right", "start", "up", "done"]
    assert pokemon.tool["strict"] is True and pokemon.tool["input_schema"] is pokemon.schema
    gta = Planner(gta_cfg())
    angles = {"ls", "rs", "holdls", "holdrs"}  # chat-only: they need a direction like ls45
    assert set(gta.schema["properties"]["steps"]["items"]["enum"]) == set(gta.cfg.game.commands) - angles | {"done"}
    assert "- drive: accelerate on/off" in gta.system and "Grand Theft Auto VI" in gta.system
    cfg = ai_cfg()
    cfg.game.name, cfg.game.ai_notes = "Tetris", "Left and right move the piece."
    prompt = Planner(cfg).system
    assert "Tetris" in prompt and "Left and right move the piece." in prompt
    assert "Pok" not in prompt  # no Pokémon text hardcoded in the core
    skills = load_skills("games/gta6.py")[0]
    with_skills = Planner(gta_cfg(), skills=skills)
    assert "drive_route" in with_skills.steps and "- drive_route: drive along the GPS route" in with_skills.system
    assert with_skills.system.index("Skills") < with_skills.system.index("Commands")  # small models favor what comes first
    assert "Prefer one skill that does the whole job over single presses" in with_skills.system


def test_the_goal_and_the_picture_reach_the_planner():
    client = FakeClient({"summary": "to the gym", "steps": ["up"]})
    p = Planner(ai_cfg(screenshots=True), client)
    assert asyncio.run(p.decide()) is None  # no chat and no goal: no call
    assert asyncio.run(p.decide("beat Brock", Frame(1, 1, bytes(4)), "Map 2.")) == ("to the gym", ["up"])
    image, text = client.calls[0]["messages"][0]["content"]  # a goal alone is enough to call
    assert image["type"] == "image" and image["source"]["media_type"] == "image/png"
    assert "<goal>beat Brock</goal>" in text["text"] and "<status>Map 2.</status>" in text["text"]
    assert "picture of the screen" in p.system


def test_format_chat_collapses_repeats():
    text = format_chat([msg("a", "up"), msg("b", "UP"), msg("c", "go into the grass"), msg("d", "up ")])
    assert text == "<chat>\n3x up\nc: go into the grass\n</chat>"


def test_planner_filters_and_caps_presses():
    client = FakeClient({"summary": "walk up", "steps": ["up", "select", "up", "up", "up"]})
    p = Planner(ai_cfg(max_presses=3), client)
    p.add(msg("ash", "go up"))
    assert asyncio.run(p.decide()) == ("walk up", ["up", "up", "up"])  # select isn't allowed; capped
    assert "go up" in client.calls[0]["messages"][0]["content"]
    assert client.calls[0]["model"] == "claude-haiku-5-5"


def test_planner_skips_quiet_windows_and_survives_errors():
    p = Planner(ai_cfg(), FakeClient(RuntimeError("network down")))
    assert asyncio.run(p.decide()) is None  # no chat: no call
    p.add(msg("ash", "a"))
    assert asyncio.run(p.decide()) is None  # the error is logged, not raised
    assert p.buffer == []


def test_previous_summary_is_passed_on():
    client = FakeClient({"summary": "heading to the gym", "steps": ["up"]},
                        {"summary": "still going", "steps": []})
    p = Planner(ai_cfg(), client)
    p.add(msg("a", "gym"))
    asyncio.run(p.decide())
    p.add(msg("b", "keep going"))
    asyncio.run(p.decide())
    assert "heading to the gym" in client.calls[1]["messages"][0]["content"]


def test_each_decision_is_recorded_to_learn_from(tmp_path):
    cfg = ai_cfg()
    cfg.ai.record = str(tmp_path / "decisions.jsonl")
    p = Planner(cfg, FakeClient(*[{"summary": "to the gym", "steps": ["up"]}] * 2))
    p.add(msg("a", "gym"))
    screen = Frame(160, 144, bytes(160 * 144 * 4))
    asyncio.run(p.decide("beat Brock", screen, suggested=["down"]))
    asyncio.run(p.decide("beat Brock"))
    lines = [json.loads(line) for line in open(cfg.ai.record, encoding="utf-8")]
    assert "system" in lines[0] and len(lines) == 3  # the system prompt once, then each decision
    assert "<goal>beat Brock</goal>" in lines[1]["read"] and lines[1]["answer"]["steps"] == ["up"]
    assert (tmp_path / lines[1]["image"]).read_bytes().startswith(b"\x89PNG") and "image" not in lines[2]

    import importlib.util  # tools/dataset.py turns them into chat examples, the suggestion as the answer
    spec = importlib.util.spec_from_file_location("dataset", "tools/dataset.py")
    dataset = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dataset)
    first, = dataset.examples(tmp_path / "decisions.jsonl")  # the second had no teacher's step: left out
    assert first["teacher"] == ["down"] and first["options"]
    assert first["messages"][1]["content"][0]["type"] == "image"
    assert json.loads(first["messages"][2]["content"])["steps"] == ["down"]
    assert len(list(dataset.examples(tmp_path / "decisions.jsonl", as_played=True))) == 2
    spec = importlib.util.spec_from_file_location("finetune", "tools/finetune.py")  # this round: text only
    finetune = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(finetune)
    plain = finetune.text_only(first["messages"])
    assert plain[1]["content"].startswith("<goal>beat Brock</goal>") and all(isinstance(m["content"], str) for m in plain)


def test_a_stretch_of_the_game_can_be_held_out_to_test_on(tmp_path):
    import subprocess
    import sys
    lines = [{"system": "play"}] + [
        {"read": f"<status>In Route {n} at x 1, y 3. Badges: {n // 3}.</status>", "options": ["heal"],
         "answer": {"summary": "", "steps": ["heal"]}, "suggested": ["heal"]} for n in range(6)]
    (tmp_path / "d.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    out = subprocess.run([sys.executable, "tools/dataset.py", str(tmp_path / "d.jsonl"), "-o",
                          str(tmp_path / "set.jsonl"), "--hold-out", "Badges: [1-8]"], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    train = (tmp_path / "set.jsonl").read_text(encoding="utf-8").splitlines()
    test = (tmp_path / "set-test.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(train) == 3 and len(test) == 3 and all("Badges: 1" in line for line in test)


def test_a_loop_gives_at_most_three_examples_of_a_step_in_a_place(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("dataset", "tools/dataset.py")
    dataset = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dataset)
    lines = [{"system": "play"}] + [
        {"read": f"<status>In Mt. Moon B2F at x {x}, y 3. Steps you can take now: heal; train.</status>",
         "options": ["heal", "train"], "answer": {"summary": "", "steps": ["heal"]}, "suggested": ["heal"]}
        for x in range(10)]
    (tmp_path / "d.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    assert len(list(dataset.examples(tmp_path / "d.jsonl"))) == 3


def test_the_steps_list_is_shuffled_in_training_examples():
    """A model that learned "pick the first step" memorized; shuffling the list makes it read."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("dataset", "tools/dataset.py")
    dataset = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dataset)
    options = [f"walk {d}" for d in ("up", "down", "left", "right")] + ["heal", "train", "done"]
    read = f"<status>Here. Steps you can take now: {'; '.join(options[:-1])}.</status>"
    mixed = {dataset.shuffled(read, options, seed) for seed in range(5)}
    listed = [m.split("now: ")[1].split(".</status>")[0].split("; ") for m in mixed]
    assert len(mixed) > 1 and all(sorted(steps) == sorted(options[:-1]) for steps in listed)


def test_the_teacher_takes_the_games_own_step_without_a_model():
    """[ai] provider = "teacher": no model call, the suggestion (or the first option) is played,
    and recorded like any decision: fast runs to learn from, and a check of the game's own planner."""
    cfg = ai_cfg()
    cfg.ai.provider = "teacher"
    assert unavailable(cfg) == ""
    p = Planner(cfg, client=None)
    assert asyncio.run(p.decide("beat Brock", options=["walk up", "travel_to Route 2"], suggested=["travel_to Route 2"]))[1] == ["travel_to Route 2"]
    assert asyncio.run(p.decide("beat Brock", options=["answer yes", "answer no"]))[1] == ["answer yes"]


def test_skills_wait_in_game_time_when_the_emulator_counts_frames():
    """At 4x emulation a skill's "wait 1 s" is a quarter second: waits count frames, not the clock."""
    import threading as th
    import time as t
    from twitchplayeragent.agent import Game, Screen

    class Fast(LogBackend):
        frames = 0

    backend, stop = Fast(), th.Event()

    def run():
        while not stop.is_set():
            backend.frames += 4  # 240 frames a second: 4x speed
            t.sleep(1 / 60)

    th.Thread(target=run, daemon=True).start()
    began = t.monotonic()
    Game(backend, Screen(), th.Event(), 10).wait(1)
    stop.set()
    assert t.monotonic() - began < 0.6


def test_a_new_goal_starts_without_the_old_summary():
    """After "!goal walk down" the owner's 9b copied the story's plan from the previous summary."""
    e = Engine(make_cfg(ai={"enabled": True}))
    client = FakeClient({"summary": "walking down", "steps": ["down"]})
    e.planner = Planner(e.cfg, client)
    e.planner.previous, e.working_on = "Still to do: go_to a Poké Ball", "the story"
    e.set_goal("walk down")
    asyncio.run(e._decide(LogBackend()))
    assert "Poké Ball" not in client.calls[0]["messages"][0]["content"]


def test_a_goal_the_game_wont_allow_is_dropped():
    """"!goal leave the building" before Oak gives you a Pokémon: he calls you back every time, so
    the 9b chose travel_to forever. The same choice from the same spot 3 times drops the goal."""
    from twitchplayeragent.engine import View
    e = Engine(make_cfg(ai={"enabled": True}))
    client = FakeClient(*[{"summary": "leaving", "steps": ["down"]}] * 3)
    e.planner = Planner(e.cfg, client)
    e.view = lambda backend: View(state="In Oak's Lab at x 5, y 11.", options=["down", "up"])
    e.set_goal("leave the building")
    for _ in range(3):
        e.outcome = "travel_to Pallet Town: stopped: text on screen: OAK: Hey! Don't go away yet!"
        asyncio.run(e._decide(LogBackend()))
    assert e.goal == "" and "Don't go away yet" in e.stuck and not e.queue


def test_engine_in_ai_mode():
    e = Engine(ai_cfg())
    assert e.mode is Mode.AI
    e.handle(msg("v", "democracy"), 0)  # mode votes go to the AI like any chat
    e.handle(msg("v", "up"), 0)
    assert e.next_press() is None  # nothing pressed until the AI decides
    assert [m.text for m in e.planner.buffer] == ["democracy", "up"]
    e.apply_ai("go up", ["up", "up"])
    e.apply_ai("actually left", ["left"])  # a new decision replaces the old one
    assert [e.next_press(), e.next_press()] == ["left", None]


def test_run_end_to_end():
    e = Engine(ai_cfg(window_seconds=0.1))
    e.planner.client = FakeClient({"summary": "open the menu", "steps": ["start", "a"]})

    async def chat():
        yield msg("ash", "open the menu please")

    backend = LogBackend(delay=0)
    asyncio.run(asyncio.wait_for(e.run(chat(), backend), timeout=5))
    assert backend.pressed == ["start", "a"]  # the replay waited for the AI's answer


@pytest.fixture
def fake_ollama():
    """A tiny stand-in for Ollama's HTTP API on a random localhost port."""
    state = {"models": ["qwen3.5:27b"], "reply": {"summary": "go up", "steps": ["up", "up"]}, "requests": [],
             "capabilities": ["completion", "vision"]}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body):
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # /api/tags; /v1/models
            self._send({"models": [{"name": n} for n in state["models"]], "data": []})

        def do_POST(self):  # /api/chat; /v1/chat/completions (an OpenAI-style server)
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/show":
                return self._send({"capabilities": state["capabilities"]})
            state["requests"].append(body)
            answer = {"role": "assistant", "content": json.dumps(state["reply"])}
            self._send({"choices": [{"message": answer}]} if self.path.startswith("/v1/") else {"message": answer})

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


def test_ollama_decides_with_the_schema(fake_ollama):
    p = Planner(ai_cfg(provider="ollama", ollama_url=fake_ollama["url"]))
    p.add(msg("ash", "walk up a bit"))
    assert asyncio.run(p.decide()) == ("go up", ["up", "up"])
    sent = fake_ollama["requests"][0]
    assert sent["model"] == "qwen3.5:27b" and sent["format"] == p.schema
    assert sent["think"] is False and sent["stream"] is False
    assert "walk up a bit" in sent["messages"][1]["content"] and "JSON" in sent["messages"][0]["content"]
    p.cfg.ai.screenshots = True  # a picture goes along as an image
    p.add(msg("ash", "up"))
    asyncio.run(p.decide(frame=Frame(1, 1, bytes(4))))
    assert len(fake_ollama["requests"][1]["messages"][1]["images"]) == 1
    fake_ollama["reply"] = "not an object"  # a bad answer is skipped
    p.add(msg("ash", "up"))
    assert asyncio.run(p.decide()) is None


def test_an_openai_style_server_decides_with_the_schema(fake_ollama):
    """llama-server (or LM Studio, vLLM) running a fine-tuned GGUF: provider "openai"."""
    cfg = ai_cfg(provider="openai", openai_url=fake_ollama["url"] + "/v1")
    assert unavailable(cfg) == ""
    p = Planner(cfg)
    p.add(msg("ash", "walk up a bit"))
    assert asyncio.run(p.decide()) == ("go up", ["up", "up"])
    sent = fake_ollama["requests"][0]
    assert sent["response_format"]["json_schema"]["schema"] == p.schema
    assert "walk up a bit" in sent["messages"][1]["content"][0]["text"]
    assert "no model server" in unavailable(ai_cfg(provider="openai", openai_url="http://127.0.0.1:9/v1"))


def test_ollama_startup_checks(fake_ollama):
    cfg = ai_cfg(provider="ollama", ollama_url=fake_ollama["url"])
    assert unavailable(cfg) == ""
    cfg.ai.model = "llama9:70b"
    assert "ollama pull llama9:70b" in unavailable(cfg)
    assert unavailable(cfg, check_server=False) == ""  # !mode ai never waits on the network
    cfg.ai.model, cfg.ai.screenshots, fake_ollama["capabilities"] = "", True, ["completion"]
    assert "can't read images" in unavailable(cfg)
    cfg.ai.ollama_url = "http://127.0.0.1:9"  # nothing listening
    assert "isn't reachable" in unavailable(cfg)


def test_a_slow_local_model_doesnt_hold_up_quitting():
    """The owner's Ctrl+C waited on a minute of Ollama thinking, then needed a second one."""
    import time
    from twitchplayeragent.llm import in_daemon_thread

    assert asyncio.run(in_daemon_thread(lambda a, b: a + b, 2, 3)) == 5
    with pytest.raises(ValueError):
        asyncio.run(in_daemon_thread(lambda: int("x")))
    started = time.monotonic()

    async def give_up():
        try:
            await asyncio.wait_for(in_daemon_thread(time.sleep, 30), timeout=0.1)
        except asyncio.TimeoutError:
            pass

    asyncio.run(give_up())  # asyncio.run's shutdown would join a to_thread worker for 30 s
    assert time.monotonic() - started < 2


def test_self_play_learns_from_its_own_best_runs(tmp_path):
    """No teacher: the model's own answers in the runs that made the most progress, judged by the game."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("dataset", "tools/dataset.py")
    dataset = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dataset)

    def decision(place, answer, suggested, explored=False):
        return {"read": f"<status>In {place} at x 1, y 1.</status>", "options": ["heal", "train", "travel_to Gym"],
                "answer": {"summary": "", "steps": [answer]}, "suggested": [suggested],
                **({"explored": True} if explored else {})}

    lines = [{"system": "play", "model": dataset.TEACHER}, decision("Route 1", "heal", "heal"),
             {"system": "play", "model": "trained-2b"}, decision("Route 2", "train", "heal"),
             decision("Route 3", "heal", "heal", explored=True),
             {"end": {"checkpoint": "a.state", "progress": 20, "minutes": 2}},
             {"system": "play", "model": "trained-2b"}, decision("Route 4", "heal", "train"),
             {"end": {"checkpoint": "a.state", "progress": 2, "minutes": 2}}]
    (tmp_path / "d.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    labels = lambda **how: [(json.loads(e["messages"][2]["content"])["steps"][0], dataset.where(
        e["messages"][1]["content"][-1]["text"])) for e in dataset.examples(tmp_path / "d.jsonl", **how)]
    assert labels(own=True) == [("heal", "In Route 1"), ("train", "In Route 2")]  # the better run, no detour
    assert labels(own=True, no_teacher=True) == [("train", "In Route 2")]
    assert labels() == [("heal", "In Route 1"), ("heal", "In Route 2"), ("heal", "In Route 3"), ("train", "In Route 4")]


def test_explore_takes_a_random_step_and_says_so(tmp_path):
    cfg = ai_cfg()
    cfg.ai.record, cfg.ai.explore = str(tmp_path / "d.jsonl"), 1.0
    p = Planner(cfg, FakeClient({"summary": "up we go", "steps": ["up"]}))
    summary, steps = asyncio.run(p.decide("beat Brock", options=["up", "down"]))
    assert steps == ["down"]  # the only other step
    lines = [json.loads(line) for line in open(cfg.ai.record, encoding="utf-8")]
    assert lines[1]["explored"] is True
    p.end_run({"checkpoint": "a.state", "progress": 3, "minutes": 1.0})
    assert json.loads(open(cfg.ai.record, encoding="utf-8").read().splitlines()[-1])["end"]["progress"] == 3
