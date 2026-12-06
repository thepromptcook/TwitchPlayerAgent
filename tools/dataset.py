"""Turn recorded decisions into a fine-tuning set for a local (vision) model.

    python tools/dataset.py                 # logs/decisions.jsonl -> logs/dataset.jsonl
    python tools/dataset.py --as-played     # keep the model's own answers instead

Every recorded decision becomes one chat example: the run's system prompt, the screen (when one
was recorded) and the text the model read, and the answer to learn. By default the answer is the
game's own suggestion (decisions without one are left out: past the story it knows, the teacher
has no opinion; --as-played keeps everything and the model's own answers): the planner the model is
meant to replace is the teacher, so the 9b's detours don't get learned. The format is the common "messages" one, with
images as paths, which Unsloth and similar fine-tuning tools read. Repeats (the same input and
answer, as a stuck loop makes them) are kept once, and a run gives at most 3 examples of the same step
in the same place (a loop's thousand heals taught the 2b to heal forever). Against memorizing: the steps list is shuffled in
each example, and the latest 20% of decisions (later parts of the game) go to a separate test file
that tools/evaluate.py scores a model on; with --hold-out "Badges: [1-8]", everything after Brock
does instead, so the model is trained on one stretch and tested on one it never saw.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path


def shuffled(read: str, options: list[str], seed: int) -> str:
    """The steps list in a random order: a model that learned "the first one" or a position in
    the list has memorized, not read. The answer stays the same step."""
    shown = [o for o in options if o != "done"]
    listed = f"Steps you can take now: {'; '.join(shown)}."
    if listed not in read:
        return read
    mixed = shown[:]
    random.Random(seed).shuffle(mixed)
    return read.replace(listed, f"Steps you can take now: {'; '.join(mixed)}.")


def where(read: str) -> str:
    """The place a decision was taken in: the status up to its first " at " ("In Mt. Moon B2F")."""
    status = read.split("<status>")[-1]
    return status.split(" at ")[0][:60]


def examples(recorded: Path, as_played: bool = False):
    system, seen, places = "", set(), Counter()
    for line in recorded.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if "system" in entry:  # a run starts
            system, places = entry["system"], Counter()
            continue
        answer = entry["answer"]
        if not as_played:
            if not entry.get("suggested"):  # no teacher's step: nothing to learn
                continue
            answer = {"summary": answer["summary"], "steps": entry["suggested"]}
        same = (entry["read"].split("<chat>")[0], tuple(answer["steps"]))
        place = (answer["steps"][:1] and answer["steps"][0], where(entry["read"]))
        if not answer["steps"] or same in seen or places[place] >= 3:  # a stuck loop asks it thousands of times
            continue
        seen.add(same)
        places[place] += 1
        user = [{"type": "text", "text": shuffled(entry["read"], entry.get("options", []), len(seen))}]
        if entry.get("image"):
            user.insert(0, {"type": "image", "image": str(recorded.parent / entry["image"])})
        yield {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user},
                            {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)}],
               "options": entry.get("options", []), "teacher": entry.get("suggested") or answer["steps"]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("recorded", nargs="?", type=Path, default=Path("logs/decisions.jsonl"))
    p.add_argument("-o", "--out", type=Path, default=Path("logs/dataset.jsonl"))
    p.add_argument("--as-played", action="store_true", help="learn the model's answers, not the suggestions")
    p.add_argument("--test", type=float, default=0.2,
                   help="the latest share of decisions kept out of training, to test on (tools/evaluate.py)")
    p.add_argument("--hold-out", metavar="REGEX", help='instead of --test, keep every decision whose input '
                   'matches out ("Badges: [1-8]": everything after Brock), so the test is a part of the game '
                   'the model never saw')
    args = p.parse_args()
    found = list(examples(args.recorded, args.as_played))
    if args.hold_out:
        unseen = re.compile(args.hold_out)
        kept = [e for e in found if unseen.search(e["messages"][1]["content"][-1]["text"])]
        train = [e for e in found if not unseen.search(e["messages"][1]["content"][-1]["text"])]
    else:
        cut = len(found) - int(len(found) * args.test)  # the latest part of the game: tests what carries over
        train, kept = found[:cut], found[cut:]
    test = args.out.with_name(args.out.stem + "-test.jsonl")
    for path, part in ((args.out, train), (test, kept)):
        path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in part), encoding="utf-8")
    pictures = sum(any(part.get("type") == "image" for part in e["messages"][1]["content"]) for e in found)
    print(f"{len(train)} examples to train on in {args.out}, {len(kept)} kept out to test on in {test}"
          f"{f' (all that match {args.hold_out!r})' if args.hold_out else ''} ({pictures} with the screen)")


if __name__ == "__main__":
    main()
