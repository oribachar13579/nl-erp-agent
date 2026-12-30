"""Tests for evaluation/run_evaluation.py, with a fake agent. No model and no network.

Run with: pytest tests/test_run_evaluation.py
"""

from types import SimpleNamespace

import pytest

from agent.agent import Agent, AgentResult, load_config
from evaluation import run_evaluation as runner
from evaluation.checker import load_questions

ANSWER = AgentResult(answer="ok", requests=3, elapsed_sec=1.5)
WRONG_ANSWER = AgentResult(answer="I made this up", requests=1)
MAX_STEPS = AgentResult(answer="x", stopped_reason="max_steps", requests=8)
EMPTY = AgentResult(answer="x", stopped_reason="error", error="empty content", requests=1)
RATE_LIMIT = AgentResult(answer="x", stopped_reason="rate_limit", requests=4,
                         error="RateLimitError status=429 code=None")
TIMEOUT = AgentResult(answer="x", stopped_reason="error", error="APITimeoutError", requests=1)
NO_INTERNET = AgentResult(answer="x", stopped_reason="error", requests=1,
                          error="APIConnectionError root=gaierror: [Errno 11001] getaddrinfo failed")


class FakeAgent:
    """Returns scripted results in order, then ANSWER; records how it was asked."""

    model, temperature = "fake/model", 0

    def __init__(self, *script: AgentResult):
        self.script, self.calls = list(script), []

    def ask(self, *args, **kwargs) -> AgentResult:
        self.calls.append((args, kwargs))
        item = self.script.pop(0) if self.script else ANSWER
        if isinstance(item, BaseException):
            raise item
        return item


@pytest.fixture
def results(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(runner, "git_commit", lambda: "abc1234")
    return tmp_path


def run(agent: FakeAgent, model: str = "nemotron-nvidia") -> list:
    """Run without waiting; return the waits that were asked for."""
    waits = []
    runner.run(model, agent, waits.append)
    return waits


def attempts(results, question_id: str = "J8", model: str = "nemotron-nvidia") -> list:
    return runner.load(results / model / f"{question_id}.json")["attempts"]


def test_every_question_is_asked_once_in_a_new_conversation(results):
    agent = FakeAgent()
    assert run(agent) == []
    assert agent.calls == [((q["question"],), {}) for q in load_questions().values()]  # no history
    assert len(list(results.glob("nemotron-nvidia/*.json"))) == 35


def test_everything_is_saved(results):
    run(FakeAgent())
    record = runner.load(results / "nemotron-nvidia" / "J8.json")
    assert record["git_commit"] == "abc1234" and record["model"] == "fake/model"
    attempt = record["attempts"][0]
    assert (attempt["answer"], attempt["requests"], attempt["elapsed_sec"]) == ("ok", 3, 1.5)
    assert attempt["steps"] == [] and attempt["started_at"]


@pytest.mark.parametrize("failure", [RATE_LIMIT, TIMEOUT])
def test_provider_failure_is_tried_once_more_and_both_are_saved(results, failure):
    assert run(FakeAgent(failure, ANSWER)) == [runner.RETRY_PAUSE_SEC]
    assert [a["stopped_reason"] for a in attempts(results)] == [failure.stopped_reason, "answer"]


def test_two_provider_failures_end_the_question(results):
    agent = FakeAgent(TIMEOUT, TIMEOUT)
    run(agent)
    assert len(attempts(results)) == 2
    assert len(agent.calls) == 36  # 35 questions + one second try


@pytest.mark.parametrize("result", [WRONG_ANSWER, MAX_STEPS, EMPTY])
def test_a_model_mistake_is_never_tried_again(results, result):
    assert run(FakeAgent(result)) == []
    assert len(attempts(results)) == 1


def test_no_internet_stops_and_does_not_count(results):
    with pytest.raises(runner.RunStopped):
        run(FakeAgent(NO_INTERNET))
    assert attempts(results)[0]["our_side"] is True
    run(FakeAgent(TIMEOUT, ANSWER))  # it still gets both of its tries
    assert [a["our_side"] for a in attempts(results)] == [True, False, False]


@pytest.mark.parametrize("error", [
    "missing env var NVIDIA_API_KEY", "AuthenticationError status=401 code=None",
    "NotFoundError status=404 code=None", "KeyError at agent.py:10"])
def test_setup_problem_stops_the_run(results, error):
    with pytest.raises(runner.RunStopped):
        run(FakeAgent(AgentResult(answer="x", stopped_reason="error", error=error)))


def test_a_stopped_run_continues_from_the_same_place(results):
    with pytest.raises(KeyboardInterrupt):
        run(FakeAgent(ANSWER, ANSWER, KeyboardInterrupt()))
    agent = FakeAgent()
    run(agent)
    assert len(agent.calls) == 33


def test_a_changed_agent_stops_the_run_of_the_other_model(results, monkeypatch):
    run(FakeAgent())
    monkeypatch.setattr(runner, "fingerprint", lambda: "different")
    with pytest.raises(runner.RunStopped, match="different agent"):
        run(FakeAgent(), "nemotron-ultra-nvidia")


def test_fingerprint_changes_with_the_config(tmp_path, monkeypatch):
    for name in runner.FROZEN_FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"one\r\n")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    before = runner.fingerprint()
    (tmp_path / "config.toml").write_bytes(b"one\n")  # only the line ending changed
    assert runner.fingerprint() == before
    (tmp_path / "config.toml").write_bytes(b"two\n")
    assert runner.fingerprint() != before


def test_both_models_get_the_same_settings():
    first, second = (Agent(model, runner.evaluation_config()) for model in runner.MODELS)
    assert first.model != second.model
    for name in ("provider", "max_steps", "max_retries", "retry_wait", "temperature"):
        assert getattr(first, name) == getattr(second, name)


def test_the_added_model_is_not_written_to_the_settings_file():
    assert set(runner.evaluation_config()["models"]) - set(load_config()["models"]) <= set(runner.ADDED_MODELS)
    assert runner.evaluation_config()["agent"] == load_config()["agent"]


def test_uncommitted_change_in_the_agent_stops_the_run(monkeypatch):
    monkeypatch.setattr(runner.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout=" M agent/agent.py\n"))
    with pytest.raises(runner.RunStopped, match="agent.py"):
        runner.git_commit()
