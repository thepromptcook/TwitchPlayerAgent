"""Turn recorded decisions into a fine-tuning set for a local (vision) model.

    python tools/dataset.py                 # logs/decisions.jsonl -> logs/dataset.jsonl
    python tools/dataset.py --as-played     # keep the model's own answers instead
    python tools/dataset.py --own           # self-play: its own answers from its best runs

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

Self-play (--own): the model plays each checkpoint several times with some random detours
(tools/checkpoints.py --times --explore); each run's result says how much progress it made by the
game's own record. Its answers in the runs that made the most progress a minute become the labels
(the better half from each checkpoint; its random detours and the worse runs are left out). This
needs no teacher, so it reaches past the story the teacher knows; --no-teacher drops the teacher's
labels altogether.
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


TEACHER = "the game's own planner"  # the model name the teacher's runs are recorded with


def runs(recorded: Path) -> list[tuple[dict, list[dict], dict | None]]:
    """The recorded runs: (the run's first line, its decisions, its result from tools/checkpoints.py,
    None when there is none)."""
    found = []
    for line in recorded.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if "system" in entry:
            found.append((entry, [], None))
        elif "end" in entry and found:
            found[-1] = (*found[-1][:2], entry["end"])
        elif found:
            found[-1][1].append(entry)
    return found


def best(found: list) -> set[int]:
    """Self-play's winners: of a model's runs from each checkpoint, those that made the most progress
    a minute (the better half, and only runs that made some). The game is the judge, not a teacher."""
    rates: dict[str, list[tuple[float, int]]] = {}
    for n, (head, _, end) in enumerate(found):
        if end and head.get("model") != TEACHER:
            rates.setdefault(end["checkpoint"], []).append((end["progress"] / max(end["minutes"], 0.5), n))
    keep = set()
    for runs_there in rates.values():
        runs_there.sort()
        middle = runs_there[len(runs_there) // 2][0]
        keep |= {n for rate, n in runs_there if rate > 0 and rate >= middle}
    return keep


def examples(recorded: Path, as_played: bool = False, own: bool = False, no_teacher: bool = False):
    """Chat examples. Labels: the teacher's suggestion (default), the model's own answer (as_played),
    or with `own` the model's own answers in its self-play runs that went best (worse ones are left
    out, and so are its random detours); `no_teacher` keeps nothing the teacher labeled."""
    found = runs(recorded)
    winners, seen = best(found) if own or no_teacher else set(), set()
    for n, (head, decisions, end) in enumerate(found):
        system, places, mine = head["system"], Counter(), n in winners
        if (own or no_teacher) and end and head.get("model") != TEACHER and not mine:
            continue  # a self-play run that went worse than the others from there: nothing to learn
        for entry in decisions:
            answer = entry["answer"]
            if mine:
                if entry.get("explored"):  # a random detour, not the model's choice
                    continue
            elif not as_played:
                if no_teacher or not entry.get("suggested"):  # no teacher's step: nothing to learn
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
    p.add_argument("--own", action="store_true", help="self-play: learn the model's own answers from its runs "
                   "that made the most progress (the game judges), not the teacher's")
    p.add_argument("--no-teacher", action="store_true", help="with --own: leave out everything the teacher labeled")
    p.add_argument("--test", type=float, default=0.2,
                   help="the latest share of decisions kept out of training, to test on (tools/evaluate.py)")
    p.add_argument("--hold-out", metavar="REGEX", help='instead of --test, keep every decision whose input '
                   'matches out ("Badges: [1-8]": everything after Brock), so the test is a part of the game '
                   'the model never saw')
    args = p.parse_args()
    found = list(examples(args.recorded, args.as_played, args.own or args.no_teacher, args.no_teacher))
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
