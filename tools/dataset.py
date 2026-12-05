"""Turn recorded decisions into a fine-tuning set for a local (vision) model.

    python tools/dataset.py                 # logs/decisions.jsonl -> logs/dataset.jsonl
    python tools/dataset.py --as-played     # keep the model's own answers instead

Every recorded decision becomes one chat example: the run's system prompt, the screen (when one
was recorded) and the text the model read, and the answer to learn. By default the answer is the
game's own suggestion where there was one (decisions recorded before suggestions were are left
out; --as-played keeps everything): the planner the model is
meant to replace is the teacher, so the 9b's detours don't get learned. Elsewhere (questions,
battles, chat) it's the model's own answer. The format is the common "messages" one, with
images as paths, which Unsloth and similar fine-tuning tools read. Repeats (the same input and
answer, as a stuck loop makes them) are kept once.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def examples(recorded: Path, as_played: bool = False):
    system, seen = "", set()
    for line in recorded.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if "system" in entry:  # a run starts
            system = entry["system"]
            continue
        answer = entry["answer"]
        if not as_played and "suggested" not in entry:  # recorded before the teacher's step was: no label
            continue
        if not as_played and entry.get("suggested"):
            answer = {"summary": answer["summary"], "steps": entry["suggested"]}
        same = (entry["read"].split("<chat>")[0], tuple(answer["steps"]))
        if not answer["steps"] or same in seen:  # a stuck loop asks the same thing thousands of times
            continue
        seen.add(same)
        user = [{"type": "text", "text": entry["read"]}]
        if entry.get("image"):
            user.insert(0, {"type": "image", "image": str(recorded.parent / entry["image"])})
        yield {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user},
                            {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)}]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("recorded", nargs="?", type=Path, default=Path("logs/decisions.jsonl"))
    p.add_argument("-o", "--out", type=Path, default=Path("logs/dataset.jsonl"))
    p.add_argument("--as-played", action="store_true", help="learn the model's answers, not the suggestions")
    args = p.parse_args()
    found = list(examples(args.recorded, args.as_played))
    args.out.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in found), encoding="utf-8")
    pictures = sum(any(part.get("type") == "image" for part in e["messages"][1]["content"]) for e in found)
    print(f"{len(found)} examples ({pictures} with the screen) in {args.out}")


if __name__ == "__main__":
    main()
