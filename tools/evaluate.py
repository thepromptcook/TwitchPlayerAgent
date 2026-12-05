"""How often a model picks the teacher's step on decisions it never trained on: a check in minutes,
with no game running, of whether it learned to decide or only memorized.

    python tools/dataset.py                      # also writes logs/dataset-test.jsonl
    python tools/evaluate.py                     # the model in config.toml
    python tools/evaluate.py --limit 30          # a quicker look

The test file holds the latest part of the recorded game (tools/dataset.py keeps it out of
training), so a good score means the model carries what it learned to places it hasn't seen. Run it
on the untrained model too: the difference is what training bought. Ollama or an OpenAI-style
server (llama-server); prints the score, the time per decision, and where it chose differently.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from twitchplayeragent.config import load_config  # noqa: E402
from twitchplayeragent.llm import Planner, answer_schema, model_name  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("test", nargs="?", type=Path, default=Path("logs/dataset-test.jsonl"))
    p.add_argument("-c", "--config", action="append", help="default: config.toml")
    p.add_argument("--limit", type=int, default=0, help="only the first N examples")
    args = p.parse_args()
    cfg = load_config(args.config or (["config.toml"] if Path("config.toml").is_file() else []))
    if cfg.ai.provider not in ("ollama", "openai"):
        raise SystemExit("tools/evaluate.py asks a local model: set [ai] provider to \"ollama\" or \"openai\"")
    examples = [json.loads(line) for line in args.test.read_text(encoding="utf-8").splitlines() if line.strip()]
    examples = examples[:args.limit] if args.limit else examples
    planner = Planner(cfg)
    ask = planner._call_openai if cfg.ai.provider == "openai" else planner._call_ollama
    right, took, wrong = 0, 0.0, []
    for n, example in enumerate(examples, 1):
        system, user = example["messages"][0], example["messages"][1]
        planner.system = system["content"]
        read = "\n".join(part["text"] for part in user["content"] if part.get("type") == "text")
        started = time.monotonic()
        answer = ask(read, None, answer_schema(example["options"])) or {}
        took += time.monotonic() - started
        chosen = (answer.get("steps") or ["(nothing)"])[0]
        if chosen in example["teacher"]:
            right += 1
        else:
            goal = read.split("</goal>")[0].replace("<goal>", "")[:70]
            wrong.append(f"  goal: {goal}\n    model: {chosen}\n    teacher: {example['teacher'][0]}")
        print(f"\r{n}/{len(examples)}: {right} like the teacher", end="", flush=True)
    print(f"\n{model_name(cfg)} ({cfg.ai.provider}): {right}/{len(examples)} = {100 * right / max(len(examples), 1):.0f}% "
          f"like the teacher, {took / max(len(examples), 1):.1f} s a decision")
    if wrong:
        print("Where it chose differently (up to 10):\n" + "\n".join(wrong[:10]))


if __name__ == "__main__":
    main()
