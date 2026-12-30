"""Ask one model all 35 evaluation questions and save everything it answered.

Usage (from the project folder):
    python evaluation/run_evaluation.py nemotron-nvidia
    python evaluation/run_evaluation.py nemotron-ultra-nvidia

Every question is a new conversation. The result is saved after each question, one file per
question in evaluation/results/<model>/. To continue a run that stopped, run the same command
again: finished questions are skipped.

This script does not decide what is correct. checker.py does that later, from the saved files,
so fixing a reference answer never needs a new run.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.agent import Agent, load_config  # noqa: E402
from evaluation.checker import PROVIDER, check, load_questions  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = ROOT / "evaluation" / "results"

MODELS = ("nemotron-nvidia", "nemotron-ultra-nvidia")  # the two models we compare

# Replaced glm-nvidia on 2026-12-30, because GLM did not respond (docs/model-candidates.md).
# It is added here and not in config.toml, so the settings file is the same for both runs.
ADDED_MODELS = {
    "nemotron-ultra-nvidia": {"label": "Nemotron 3 Ultra (NVIDIA)", "provider": "nvidia",
                              "model": "nvidia/nemotron-3-ultra-550b-a55b"},
}
MAX_ATTEMPTS = 2      # when the provider fails: one more try, the same for both models
RETRY_PAUSE_SEC = 60  # provider limits are per minute, so wait one minute before the second try

# What must stay the same in all runs of both models. Only the model may change.
FROZEN_FILES = ("agent/agent.py", "agent/tools.py", "config.toml", "data/northwind.db")
SETUP_STATUS = ("status=401", "status=403", "status=404")  # wrong key or model name: our side


class RunStopped(Exception):
    """The run cannot go on. The message tells the user what to do."""


# ---------- what exactly was run ----------

def fingerprint() -> str:
    """A short code that changes if the agent, the settings, the data or a question changes."""
    digest = hashlib.sha256()
    for name in FROZEN_FILES:
        content = (ROOT / name).read_bytes()
        if not name.endswith(".db"):
            content = content.replace(b"\r\n", b"\n")  # the same on Windows and Linux
        digest.update(content)
    digest.update(json.dumps({key: q["question"] for key, q in load_questions().items()}).encode())
    return digest.hexdigest()[:12]


def git_commit() -> str:
    """The current commit. Stops if a frozen file has changes that are not committed."""
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    try:
        changed = git("status", "--porcelain", "--", *FROZEN_FILES, "docs/evaluation-questions.md")
        commit = git("rev-parse", "--short", "HEAD")
    except (OSError, subprocess.CalledProcessError) as error:
        raise RunStopped(f"Could not read the git version ({type(error).__name__}).") from error
    if changed:
        raise RunStopped(f"These files have changes that are not committed:\n{changed}")
    return commit


def check_same_agent(current: str) -> None:
    """Stop if a saved result, of any model, came from a different agent or question set."""
    for path in sorted(RESULTS_DIR.glob("*/*.json")):
        if load(path)["fingerprint"] != current:
            raise RunStopped(
                f"{path.relative_to(RESULTS_DIR)} was made with a different agent, settings, data "
                "or questions, so the results cannot be compared.")


# ---------- saving ----------

def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, record: dict) -> None:
    """Write to a temporary file and swap, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporary, path)


# ---------- one question ----------

def is_our_side(result: dict) -> bool:
    """True if the failure is not the provider's: no internet, a wrong key, a bug in our code."""
    error = result["error"] or ""
    if result["stopped_reason"] != "error" or error == "empty content":
        return False
    if any(status in error for status in SETUP_STATUS):
        return True
    return not (error.startswith(("APITimeoutError", "no choices")) or "status=" in error)


def counted(record: dict) -> list:
    """The attempts that count: not the ones that failed because of our side."""
    return [attempt for attempt in record["attempts"] if not attempt["our_side"]]


def is_done(record: dict) -> bool:
    """Done = the model answered (right or wrong), or the provider failed in every try."""
    attempts = counted(record)
    if not attempts:
        return False
    return len(attempts) >= MAX_ATTEMPTS or check(record["id"], attempts[-1]).verdict != PROVIDER


def ask_until_done(agent: Agent, record: dict, path: Path, sleep: Callable = time.sleep) -> None:
    """Ask one question, save each attempt, and try again only if the provider failed."""
    while not is_done(record):
        if counted(record):
            print(f"      the provider failed, trying again in {RETRY_PAUSE_SEC} seconds")
            sleep(RETRY_PAUSE_SEC)
        started = datetime.now().astimezone().isoformat(timespec="seconds")
        result = asdict(agent.ask(record["question"]))
        our_side = is_our_side(result)
        record["attempts"].append({"started_at": started, "our_side": our_side, **result})
        save(path, record)
        if our_side:
            raise RunStopped(
                f"The problem is on our side ({result['error']}). Check the internet connection "
                "and the .env file. This attempt does not count.")


# ---------- the whole run ----------

def evaluation_config() -> dict:
    """config.toml, plus the model that was added for the comparison."""
    config = load_config()
    config["models"] = config["models"] | ADDED_MODELS
    return config


def run(model_key: str, agent: Agent | None = None, sleep: Callable = time.sleep) -> None:
    """Ask every question that is not done yet."""
    commit, current = git_commit(), fingerprint()
    check_same_agent(current)
    agent = agent or Agent(model_key, evaluation_config())
    questions = load_questions()
    print(f"Model: {model_key} ({agent.model}) | git {commit} | agent {current}")

    for number, (question_id, question) in enumerate(questions.items(), start=1):
        path = RESULTS_DIR / model_key / f"{question_id}.json"
        record = load(path) if path.exists() else {
            "id": question_id, "question": question["question"], "group": question["group"],
            "model_key": model_key, "model": agent.model, "temperature": agent.temperature,
            "git_commit": commit, "fingerprint": current, "attempts": []}
        label = f"[{number:2}/{len(questions)}] {question_id}"
        if is_done(record):
            print(f"{label}  already saved")
            continue
        print(f"{label}  asking...", flush=True)
        ask_until_done(agent, record, path, sleep)
        last = record["attempts"][-1]
        print(f"      {last['stopped_reason']}, {last['elapsed_sec']:.1f} s, "
              f"{last['requests']} requests")

    records = [load(RESULTS_DIR / model_key / f"{question_id}.json") for question_id in questions]
    requests = sum(attempt["requests"] for record in records for attempt in record["attempts"])
    print(f"\nFinished: {len(records)} questions, {requests} requests. "
          f"Saved in evaluation/results/{model_key}/")


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask one model all the evaluation questions.")
    parser.add_argument("model", choices=MODELS)
    try:
        run(parser.parse_args().model)
    except RunStopped as error:
        print(f"\nStopped. {error}")
        return 1
    except KeyboardInterrupt:
        print("\nStopped by you. Run the same command to continue; saved questions are skipped.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
