"""Tests for the agent loop in agent/agent.py, with a fake OpenAI client.

No real model calls and no network: the client is replaced by a fake that
returns scripted responses (a stub) and records every request (a spy).
Tool calls run the real tools on the read-only Northwind database.

The expected values come from the spec, not from running the code.

Run with: pytest
"""

import copy
import json
from collections.abc import Callable
from types import SimpleNamespace

import httpx2
import pytest
from openai import AuthenticationError, InternalServerError, RateLimitError

from agent.agent import SYSTEM_PROMPT, Agent

API_KEY_ENV = "FAKE_AGENT_API_KEY"
MAX_STEPS = 4
MAX_RETRIES = 2  # different from MAX_STEPS, so the two limits can be told apart

TEST_CONFIG = {
    "agent": {
        "default_model": "fake-model",
        "max_steps": MAX_STEPS,
        "request_timeout_sec": 1,
        "max_retries_on_429": MAX_RETRIES,
        "retry_wait_sec": 0,  # no sleeping in tests
        "temperature": 0,
    },
    "providers": {
        "fakeprovider": {"base_url": "https://fake.test/v1", "api_key_env": API_KEY_ENV},
    },
    "models": {
        "fake-model": {"label": "Fake", "provider": "fakeprovider", "model": "fake/model"},
    },
}


# ---------- fake client (stub + spy) ----------

class FakeCompletions:
    """Returns scripted items in order; the last item repeats when the script runs out."""

    def __init__(self, script: list, requests: list):
        self.script = list(script)
        self.requests = requests
        self.index = 0

    def create(self, **kwargs):
        # Deep copy: the agent keeps mutating the same messages list after each call.
        self.requests.append(copy.deepcopy(kwargs))
        item = self.script[min(self.index, len(self.script) - 1)]
        self.index += 1
        if isinstance(item, BaseException):
            raise item
        return item


class FakeClient:
    """Stands in for openai.OpenAI: only client.chat.completions.create is used."""

    def __init__(self, script: list):
        self.requests: list[dict] = []
        self.chat = SimpleNamespace(completions=FakeCompletions(script, self.requests))


# ---------- response and error builders ----------

def response(content: str | None, tool_calls: list | None = None) -> SimpleNamespace:
    """A chat completion with one choice."""
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def answer(text: str) -> SimpleNamespace:
    """A final answer without tool calls."""
    return response(text)


def tool_call(name: str, arguments: str, call_id: str = "call_1") -> SimpleNamespace:
    """A response that asks for one tool call."""
    function = SimpleNamespace(name=name, arguments=arguments)
    return response("", [SimpleNamespace(id=call_id, function=function)])


def no_choices() -> SimpleNamespace:
    """A response with an empty choices list."""
    return SimpleNamespace(choices=[])


def http_error(cls: type, status: int) -> Exception:
    """Build an openai APIStatusError subclass in memory (no network)."""
    request = httpx2.Request("POST", "https://fake.test/v1/chat/completions")
    return cls(f"HTTP {status}", response=httpx2.Response(status, request=request), body=None)


def tool_messages(request: dict) -> list[dict]:
    """The role=tool messages in one recorded request."""
    return [m for m in request["messages"] if m["role"] == "tool"]


# ---------- fixture ----------

@pytest.fixture
def make_agent(monkeypatch) -> Callable[[list], tuple[Agent, FakeClient]]:
    """Return a factory: script -> (agent with a fake client, the fake)."""

    def factory(script: list) -> tuple[Agent, FakeClient]:
        monkeypatch.setenv(API_KEY_ENV, "test-key")
        agent = Agent(model_key="fake-model", config=TEST_CONFIG)
        fake = FakeClient(script)
        agent.client = fake
        return agent, fake

    return factory


# ---------- cases ----------

def test_answer_without_tools(make_agent):
    agent, _ = make_agent([answer("Hi")])
    result = agent.ask("Hello")
    assert result.stopped_reason == "answer"
    assert result.answer == "Hi"
    assert result.requests == 1
    assert result.steps == []


def test_one_tool_call_then_answer(make_agent):
    agent, fake = make_agent([tool_call("list_tables", "{}"), answer("There are tables.")])
    result = agent.ask("Which tables are there?")
    assert result.stopped_reason == "answer"
    assert result.requests == 2
    assert len(result.steps) == 1
    step = result.steps[0]
    assert step["tool"] == "list_tables"
    assert step["arguments"] == {}
    assert isinstance(step["result"], str)
    json.loads(step["result"])  # must be valid JSON
    tools = tool_messages(fake.requests[1])
    assert len(tools) == 1
    assert tools[0]["tool_call_id"] == "call_1"


def test_tool_error_is_sent_back_and_loop_continues(make_agent):
    args = json.dumps({"sql": "SELECT NoSuchColumn FROM Orders"})
    agent, fake = make_agent([tool_call("run_select_query", args), answer("Fixed it.")])
    result = agent.ask("Bad query please")
    assert "error" in json.loads(result.steps[0]["result"])
    tools = tool_messages(fake.requests[1])
    assert "error" in json.loads(tools[0]["content"])
    assert result.stopped_reason == "answer"
    assert result.requests == 2


def test_unknown_tool(make_agent):
    agent, _ = make_agent([tool_call("drop_everything", "{}"), answer("ok")])
    result = agent.ask("Do it")
    assert "Unknown tool" in result.steps[0]["result"]
    assert result.stopped_reason == "answer"
    assert result.requests == 2


def test_invalid_tool_arguments(make_agent):
    agent, _ = make_agent([tool_call("describe_table", "{not json"), answer("ok")])
    result = agent.ask("Describe")
    assert "Invalid tool arguments" in result.steps[0]["result"]
    assert result.stopped_reason == "answer"
    assert result.requests == 2


def test_max_steps(make_agent):
    agent, _ = make_agent([tool_call("list_tables", "{}")])  # repeats forever
    result = agent.ask("Loop")
    assert result.stopped_reason == "max_steps"
    assert result.requests == MAX_STEPS


def test_rate_limit_exhausted(make_agent):
    agent, _ = make_agent([http_error(RateLimitError, 429)])  # repeats forever
    result = agent.ask("Hello")
    assert result.stopped_reason == "rate_limit"
    assert result.requests == MAX_RETRIES + 1


def test_one_429_then_answer(make_agent):
    agent, _ = make_agent([http_error(RateLimitError, 429), answer("ok")])
    result = agent.ask("Hello")
    assert result.stopped_reason == "answer"
    assert result.requests == 2


def test_one_503_then_answer(make_agent):
    # 503 = provider overloaded. It is retried like 429.
    agent, _ = make_agent([http_error(InternalServerError, 503), answer("ok")])
    result = agent.ask("Hello")
    assert result.stopped_reason == "answer"
    assert result.answer == "ok"
    assert result.requests == 2


def test_503_exhausted_is_an_error(make_agent):
    agent, _ = make_agent([http_error(InternalServerError, 503)])  # repeats forever
    result = agent.ask("Hello")
    assert result.stopped_reason == "error"
    assert result.requests == MAX_RETRIES + 1


def test_missing_api_key(monkeypatch):
    monkeypatch.delenv(API_KEY_ENV, raising=False)
    agent = Agent(model_key="fake-model", config=TEST_CONFIG)
    fake = FakeClient([answer("should not be used")])  # never attached
    assert agent.client is None
    result = agent.ask("Hello")
    assert result.stopped_reason == "error"
    assert result.requests == 0
    assert fake.requests == []


def test_empty_answer(make_agent):
    agent, _ = make_agent([answer("   ")])
    assert agent.ask("Hello").stopped_reason == "error"


def test_no_choices(make_agent):
    agent, _ = make_agent([no_choices()])
    assert agent.ask("Hello").stopped_reason == "error"


def test_history_order(make_agent):
    agent, fake = make_agent([answer("a2")])
    history = [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]
    agent.ask("q2", history=history)
    messages = fake.requests[0]["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert [m["content"] for m in messages] == [SYSTEM_PROMPT, "q1", "a1", "q2"]


# Spec, section 4: without exact ranges the same question can get different answers.
@pytest.mark.parametrize("period", [
    '"last year" = 2022-10-29 to 2023-10-28',
    '"last quarter" = 2023-07-01 to 2023-09-30',
    '"last month" = 2023-09-01 to 2023-09-30',
])
def test_system_prompt_defines_relative_periods(period):
    assert period in SYSTEM_PROMPT


def test_unexpected_exception(make_agent):
    agent, _ = make_agent([RuntimeError("boom")])
    result = agent.ask("Hello")
    assert result.stopped_reason == "error"
    assert "Traceback" not in result.answer
    assert "boom" not in result.answer
    # Not only what is missing: the user gets a real message that says what to do.
    assert result.answer.strip()
    assert "try again" in result.answer.lower()


def test_authentication_error(make_agent):
    agent, _ = make_agent([http_error(AuthenticationError, 401)])
    result = agent.ask("Hello")
    assert result.stopped_reason == "error"
    assert "fakeprovider" in result.answer