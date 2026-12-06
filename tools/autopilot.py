"""One command for a whole round: record, train, test, report. Start it, leave it for a few hours
(overnight), then read logs/autopilot/report.md, or ask Claude to (every step's output is kept
beside it).

    python tools/autopilot.py                       # the whole round
    python tools/autopilot.py --skip-record         # train and test on what's already recorded
    python tools/autopilot.py --skip-train          # test the model trained last time
    python tools/autopilot.py --self-play 3          # the trained model plays every checkpoint 3 times
                                                    # and learns from its own best runs (no teacher)
    python tools/autopilot.py --skip-record --hold-out "Badges: [1-8]"
                                                    # memorizing or learning? Train on the game up to
                                                    # Brock only, then test it on the Misty stretch

1. Record (or, with --self-play N, the trained model plays every checkpoint N times, a fifth of
   its steps random, each run's progress scored by the game's own record): --runs teacher runs from your save (saves/pokemon_red.state) to the end of the story the
   teacher knows, as fast as the emulator goes, with a checkpoint at each milestone. Each run
   differs a little (wild battles, timing), which is what training needs.
2. Dataset: tools/dataset.py (the latest 20% of decisions kept out, to test on; with --hold-out,
   every decision that matches it instead, so the scores and the play from that stretch's
   checkpoint are on a part of the game the model never trained on).
3. Untrained score: tools/evaluate.py on the Ollama model in config.toml (if Ollama runs), which is
   then unloaded so training has the GPU.
4. Train: tools/finetune.py, then --export, with the Python of --train-python (Unsloth).
5. Serve: llama-server (winget install llama.cpp) with the new model on port 8081.
6. Trained score: tools/evaluate.py on the kept-out decisions.
7. Play: the trained model from every milestone checkpoint, guidance "goals" (no suggested steps),
   4x speed, --play-minutes each: did it get past the milestone on its own?
8. Report: logs/autopilot/report.md (and logs/checkpoints.csv keeps every replay's row).
"""

from __future__ import annotations

import argparse
import json
from contextlib import contextmanager
from collections import Counter
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = Path("logs/autopilot")
PORT = 8081


def run(name: str, args: list[str], python: str = sys.executable) -> str:
    """A step's tool, its output kept in logs/autopilot/<name>.log and returned."""
    print(f"== {name}: {' '.join(args)}", flush=True)
    started = time.monotonic()
    done = subprocess.run([python, *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    text = done.stdout + done.stderr
    (OUT / f"{name}.log").write_text(text, encoding="utf-8")
    print(f"   {'done' if done.returncode == 0 else f'FAILED ({done.returncode})'} in "
          f"{(time.monotonic() - started) / 60:.1f} min", flush=True)
    return text if done.returncode == 0 else f"FAILED\n{text[-3000:]}"


def toml(name: str, ai: dict) -> str:
    """A config layer over config.toml for one step (which model and server)."""
    path = OUT / f"{name}.toml"
    path.write_text("[ai]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in ai.items()), encoding="utf-8")
    return str(path)


def answers(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3):
            return True
    except OSError:
        return False


def cannot_serve(gguf: Path) -> str:
    """Why the trained model can't be served now, or ""."""
    if not sorted(gguf.glob("*.gguf")):
        return f"no GGUF in {gguf}"
    if not (shutil.which("llama-server") or shutil.which("llama-server.exe")):
        return "llama-server is not on PATH (winget install llama.cpp)"
    if answers(f"http://127.0.0.1:{PORT}/v1/models"):
        return f"something already answers on port {PORT}: close your own llama-server first"
    return ""


@contextmanager
def served(gguf: Path, log_name: str = "llama-server"):
    """The newest trained model in llama-server on PORT while the block runs; yields the config
    layer that points the AI at it."""
    model = sorted(gguf.glob("*.gguf"), key=lambda f: f.stat().st_mtime)[-1]
    server = shutil.which("llama-server") or shutil.which("llama-server.exe")
    print(f"== serve: {model.name} on port {PORT}", flush=True)
    log = open(OUT / f"{log_name}.log", "w", encoding="utf-8")
    proc = subprocess.Popen([server, "-m", str(model), "--jinja", "--port", str(PORT), "-ngl", "99", "-c", "8192"],
                            cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(120):
            if answers(f"http://127.0.0.1:{PORT}/v1/models"):
                break
            time.sleep(1)
        yield ["-c", toml("trained", {"provider": "openai", "model": "trained-2b",
                                      "openai_url": f"http://localhost:{PORT}/v1"})]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=30)  # the GPU is free for what comes next
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


def checkpoints(save: str, later: bool) -> list[Path]:
    """The save and every milestone checkpoint the teacher runs kept; `later`: also those past the
    story the teacher knows (self-play learns there; the play test has no teacher to compare with)."""
    from games.pokemon_red.story import LATER
    beyond = ["".join(c for c in "-".join(what.lower().split()[:4]) if c.isalnum() or c in "-_")
              for _, what in LATER]  # as checkpoints.py names them (save names keep only these)
    return [ROOT / save] + sorted(c for c in (ROOT / "logs").glob(f"{Path(save).stem}-m*.state")
                                  if later or not any(b[:12] in c.stem for b in beyond))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--save", default="saves/pokemon_red.state", help="where the teacher runs start")
    p.add_argument("--runs", type=int, default=4, help="teacher runs; all but the first take a random detour "
                                                          "a fifth of the time (varied places to learn from)")
    p.add_argument("--minutes", type=float, default=45, help="time limit of each teacher run")
    p.add_argument("--play-minutes", type=float, default=15, help="time limit of each checkpoint the model plays")
    p.add_argument("--train-python", default=str(Path.home() / "unsloth_env" / "Scripts" / "python.exe"))
    p.add_argument("--skip-record", action="store_true")
    p.add_argument("--skip-train", action="store_true")
    p.add_argument("--self-play", type=int, metavar="N", help="instead of teacher runs, the trained model plays "
                   "every checkpoint N times (a fifth of its steps random) and learns from its best runs, judged by "
                   "the game's own progress: no teacher needed, so it can learn past the story the teacher knows")
    p.add_argument("--no-teacher", action="store_true", help="train on self-play alone: no teacher's labels at all")
    p.add_argument("--hold-out", metavar="REGEX", help='train without the decisions that match it and test '
                   'on them ("Badges: [1-8]": the model never sees the game after Brock)')
    args = p.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    config = ["-c", "config.toml"] if (ROOT / "config.toml").is_file() else []
    report = [f"# Autopilot round, {time.strftime('%Y-%m-%d %H:%M')}", ""]
    started = time.monotonic()

    gguf = ROOT / "models" / "pokemon_gguf"
    if args.self_play:  # 1, without a teacher: the trained model plays, the game judges
        why = cannot_serve(gguf)
        report += [f"## 1. Self-play: the trained model plays each checkpoint {args.self_play} times", ""]
        if why:
            report += [f"skipped: {why}", ""]
        else:
            with served(gguf, "llama-server-selfplay") as trained:
                for checkpoint in checkpoints(args.save, later=True):
                    text = run(f"selfplay-{checkpoint.stem[:40]}", [
                        "tools/checkpoints.py", str(checkpoint.relative_to(ROOT)), *config, *trained, "--guidance",
                        "goals", "--speed", "4", "--minutes", str(args.play_minutes), "--times", str(args.self_play),
                        "--explore", "0.2"])
                    report += [f"- {line}" for line in text.splitlines() if "got past" in line or "stuck on" in line]
            report.append("")
    elif not args.skip_record:  # 1
        report += ["## 1. Teacher runs (no model)", ""]
        for n in range(1, args.runs + 1):
            text = run(f"record-{n}", ["tools/checkpoints.py", args.save, *config, "--teacher", "--guidance",
                                       "goals", "--save-milestones", "--speed", "0", "--milestones", "99",
                                       "--minutes", str(args.minutes), "--explore", "0" if n == 1 else "0.2"])
            result = [line for line in text.splitlines() if " in " in line and ("got past" in line or "stuck on" in line)]
            stuck = len(re.findall(r"Stuck:|Goal dropped:", text))
            report.append(f"- run {n}: {result[-1] if result else text.splitlines()[-1] if text else 'no output'}"
                          f" ({stuck} stuck warnings)")
        report.append("")

    text = run("dataset", ["tools/dataset.py", *(["--hold-out", args.hold_out] if args.hold_out else []),
                           *(["--own"] if args.self_play else []), *(["--no-teacher"] if args.no_teacher else [])])  # 2
    report += ["## 2. Dataset", "", text.strip().splitlines()[-1] if text.strip() else "no output", ""]
    if args.hold_out:
        report += [f"Held out of training: every decision matching `{args.hold_out}`. The scores below and the "
                   "play from checkpoints in that stretch are on a part of the game the model never saw: "
                   "passing there is learning, not memorizing.", ""]

    scores = []
    ollama = config and answers("http://localhost:11434/api/tags")
    if ollama:  # 3
        text = run("score-untrained", ["tools/evaluate.py", *config, "-c", toml("untrained", {"provider": "ollama"}),
                                       "--limit", "40"])  # a baseline: 40 are enough to compare
        scores.append(("untrained (Ollama, config.toml's model)", text))
        try:  # unload it: training needs the GPU
            from twitchplayeragent.config import load_config
            model = load_config([config[1]]).ai.model or "qwen3.5:27b"
            urllib.request.urlopen(urllib.request.Request("http://localhost:11434/api/generate", method="POST",
                                   data=json.dumps({"model": model, "keep_alive": 0}).encode()), timeout=30)
        except Exception:
            pass

    if not args.skip_train:  # 4
        if not Path(args.train_python).is_file():
            report += ["## 4. Training", "", f"skipped: no Unsloth Python at {args.train_python}", ""]
        else:
            text = run("train", ["tools/finetune.py"], python=args.train_python)
            if text.startswith("FAILED") and "'loss'" in text:  # trained, but the GGUF step failed: once more
                text = run("export", ["tools/finetune.py", "--export"], python=args.train_python)
            report += ["## 4. Training", "", "\n".join(l for l in text.splitlines() if "'loss'" in l)[-600:] or text[-600:], ""]

    why = cannot_serve(gguf)
    if why:  # 5
        report += ["## 5-7. Trained model", "", f"skipped: {why}", ""]
    else:
        with served(gguf) as trained:
            scores.append(("trained (llama-server)", run("score-trained", ["tools/evaluate.py", *config, *trained])))  # 6
            report += ["## 7. The trained model playing alone (guidance goals, from each milestone checkpoint)", ""]
            for checkpoint in checkpoints(args.save, later=False):  # 7
                text = run(f"play-{checkpoint.stem[:40]}", ["tools/checkpoints.py", str(checkpoint.relative_to(ROOT)),
                                                             *config, *trained, "--guidance", "goals", "--speed", "4",
                                                             "--minutes", str(args.play_minutes)])
                result = [line for line in text.splitlines() if "got past" in line or "stuck on" in line]
                off = len(re.findall(r"the teacher would have chosen", text))
                chosen = Counter(re.findall(r"SKILL (\w+(?: [^:\n]+)?)\n", text)).most_common(3)  # a loop shows here
                report.append(f"- {result[-1] if result else 'no result (see the log)'}; {off} decisions unlike the "
                              f"teacher's; {len(re.findall('Stuck:', text))} stuck warnings; most run: "
                              + ", ".join(f"{step} x{n}" for step, n in chosen))
            report.append("")

    report += ["## 3 and 6. Scores on the kept-out decisions (agreement with the teacher)", ""]
    for name, text in scores:
        line = next((l for l in text.splitlines() if "like the teacher," in l), text.strip()[-300:])
        report.append(f"- {name}: {line}")
        wrong = text.split("Where it chose differently (up to 10):")
        if len(wrong) > 1:
            report += ["", "```", wrong[1].strip()[:1500], "```"]
    report += ["", f"Round took {(time.monotonic() - started) / 3600:.1f} h. Every step's output: {OUT}/*.log"]
    (OUT / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))


if __name__ == "__main__":
    main()
