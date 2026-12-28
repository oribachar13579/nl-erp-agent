"""Tests for the agent loop in agent/agent.py, with a fake OpenAI client.

No real model calls and no network: the client is replaced by a fake that
returns scripted responses (a stub) and records every request (a spy).
Tool calls run the real tools on the read-only Northwind database.

The expected values come from the spec, not from running the code.

Run with: pytest
"""

import copy
import json
import re
import socket
import ssl
from collections.abc import Callable
from types import SimpleNamespace

import httpx2
import pytest
from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)

import agent.agent as agent_module
import agent.tools as tools_module
from agent.agent import SYSTEM_PROMPT, UNSAFE_CODE, Agent, load_config, safe_code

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


def test_one_502_then_answer(make_agent):
    # 502 = bad gateway at the provider. Spec, section 5: retried like 429.
    agent, _ = make_agent([http_error(InternalServerError, 502), answer("ok")])
    result = agent.ask("Hello")
    assert result.stopped_reason == "answer"
    assert result.requests == 2


RETRY_WAIT_SEC = 5  # retry_wait_sec in config.toml
RETRIES = 3  # max_retries_on_429 in config.toml (spec, section 5)


def test_retry_wait_grows(monkeypatch):
    # Spec, section 5: "a growing wait". The wait doubles: 5, 10, 20.
    waits: list = []
    monkeypatch.setattr(agent_module.time, "sleep", waits.append)  # never really waits
    config = copy.deepcopy(TEST_CONFIG)
    config["agent"].update(retry_wait_sec=RETRY_WAIT_SEC, max_retries_on_429=RETRIES)
    monkeypatch.setenv(API_KEY_ENV, "test-key")
    agent = Agent(model_key="fake-model", config=config)
    agent.client = FakeClient([http_error(RateLimitError, 429)])  # repeats forever
    result = agent.ask("Hello")
    assert waits == [5, 10, 20]
    assert result.requests == 4
    assert result.stopped_reason == "rate_limit"


def test_client_has_no_own_retries_and_config_timeout(monkeypatch):
    created: list[dict] = []

    class FakeOpenAI:
        def __init__(self, **kwargs):
            created.append(kwargs)

    monkeypatch.setattr(agent_module, "OpenAI", FakeOpenAI)
    monkeypatch.setenv(API_KEY_ENV, "test-key")
    Agent(model_key="fake-model", config=TEST_CONFIG)
    assert len(created) == 1
    assert created[0]["max_retries"] == 0
    assert created[0]["timeout"] == TEST_CONFIG["agent"]["request_timeout_sec"]


def test_every_request_sends_the_3_tools_and_temperature_0(make_agent):
    agent, fake = make_agent([tool_call("list_tables", "{}"), answer("ok")])
    agent.ask("Which tables are there?")
    assert len(fake.requests) == 2
    for request in fake.requests:
        names = [t["function"]["name"] for t in request["tools"]]
        assert sorted(names) == ["describe_table", "list_tables", "run_select_query"]
        assert request["temperature"] == 0


def test_real_config_limits_match_the_spec():
    # Spec, section 5: at most 8 steps, and up to 3 retries.
    settings = load_config()["agent"]
    assert settings["max_steps"] == 8
    assert settings["max_retries_on_429"] == 3


@pytest.mark.parametrize("rule", [
    "Never invent numbers",
    "Do not guess",
    "You have read-only access",
    "OrderDate < '2023-10-29'",
])
def test_system_prompt_has_rule(rule):
    assert rule in SYSTEM_PROMPT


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


# Decided by us: duplicate or vague column names make the result table hard to read.
COLUMN_NAME_RULE = "Give every result column a clear, unique name that says what it holds"


def test_system_prompt_asks_for_clear_unique_column_names():
    assert COLUMN_NAME_RULE in SYSTEM_PROMPT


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


# ---------- result.error never holds the user's words (spec section 4) ----------
# result.error goes to the app log, and the log must never contain a question.
# Providers often quote the request in their error text (for example on HTTP 400).

CURRENT_QUESTION = "How much did Maria Anders order in 2023?"  # personal data
EARLIER_QUESTION = "Show the phone number of Ana Trujillo"  # from the chat history
HISTORY = [{"role": "user", "content": EARLIER_QUESTION},
           {"role": "assistant", "content": "Here it is."}]
ECHO = f"messages: [{EARLIER_QUESTION!r}, {CURRENT_QUESTION!r}]"  # provider quotes the input
ERROR_CODE = "invalid_request_error"  # a short, fixed code from the provider body


def echoing_http_error(cls: type, status: int) -> Exception:
    """An APIStatusError whose message and body quote both questions, like a real 400."""
    body = {"message": f"Bad request. {ECHO}", "code": ERROR_CODE, "type": "invalid"}
    request = httpx2.Request("POST", "https://fake.test/v1/chat/completions")
    return cls(f"Error code: {status} - {body}",  # how openai builds the message
               response=httpx2.Response(status, request=request), body=body)


def error_body_response() -> SimpleNamespace:
    """HTTP 200 with no choices and an "error" body that quotes the input."""
    return SimpleNamespace(choices=[], error={"code": 502, "message": f"Upstream failed. {ECHO}"})


def assert_no_question(error: str | None) -> None:
    assert error
    assert CURRENT_QUESTION not in error
    assert EARLIER_QUESTION not in error
    assert "Maria Anders" not in error
    assert "Ana Trujillo" not in error


@pytest.mark.parametrize("cls, status", [
    (BadRequestError, 400),
    (AuthenticationError, 401),
    (RateLimitError, 429),
    (InternalServerError, 500),
], ids=["400", "401", "429 exhausted", "500"])
def test_status_error_does_not_contain_questions(make_agent, cls, status):
    agent, _ = make_agent([echoing_http_error(cls, status)])
    result = agent.ask(CURRENT_QUESTION, history=HISTORY)
    assert result.stopped_reason in ("error", "rate_limit")
    assert_no_question(result.error)
    # Still useful for the log: the type, the HTTP status and the error code.
    assert cls.__name__ in result.error
    assert str(status) in result.error
    assert ERROR_CODE in result.error


def test_200_error_body_logs_code_not_questions(make_agent):
    agent, _ = make_agent([error_body_response()])
    result = agent.ask(CURRENT_QUESTION, history=HISTORY)
    assert result.stopped_reason == "error"
    assert_no_question(result.error)
    assert "502" in result.error


def test_unexpected_exception_has_type_and_place_only(make_agent):
    agent, _ = make_agent([RuntimeError(f"failed on {ECHO}")])
    result = agent.ask(CURRENT_QUESTION, history=HISTORY)
    assert result.stopped_reason == "error"
    assert_no_question(result.error)
    assert "RuntimeError" in result.error
    # file:line of the place that raised (here the fake client in this file).
    assert re.search(r"test_agent\.py:\d+", result.error)


# ---------- connection errors stay useful in the log ----------

def connection_error(root: BaseException) -> APIConnectionError:
    """An APIConnectionError caused by `root`, chained the way httpx and openai chain it."""
    request = httpx2.Request("POST", "https://fake.test/v1/chat/completions")
    try:
        try:
            raise root
        except BaseException as low:
            raise httpx2.ConnectError(str(low)) from low
    except httpx2.ConnectError as mid:
        error = APIConnectionError(request=request)
        error.__cause__ = mid
        return error


DNS_ROOT = socket.gaierror(11001, "getaddrinfo failed")
SSL_ROOT = ssl.SSLCertVerificationError(1, "certificate verify failed: self-signed certificate")


@pytest.mark.parametrize("root, kind, text", [
    (DNS_ROOT, "gaierror", "getaddrinfo failed"),
    (SSL_ROOT, "SSLCertVerificationError", "certificate verify failed"),
], ids=["DNS", "SSL"])
def test_connection_error_logs_root_cause(make_agent, root, kind, text):
    agent, _ = make_agent([connection_error(root)])
    result = agent.ask("Hello")
    assert result.stopped_reason == "error"
    assert "APIConnectionError" in result.error
    assert kind in result.error
    assert text in result.error


def timeout_error(root: BaseException) -> APITimeoutError:
    """An APITimeoutError caused by `root`, chained through httpx ReadTimeout like the real one."""
    request = httpx2.Request("POST", "https://fake.test/v1/chat/completions")
    try:
        try:
            raise root
        except BaseException as low:
            raise httpx2.ReadTimeout(str(low)) from low
    except httpx2.ReadTimeout as mid:
        error = APITimeoutError(request=request)
        error.__cause__ = mid
        return error


def test_timeout_logs_type_and_root_cause_type(make_agent):
    agent, _ = make_agent([timeout_error(TimeoutError("The read operation timed out"))])
    result = agent.ask("Hello")
    assert result.stopped_reason == "error"
    assert "APITimeoutError" in result.error
    assert re.search(r"\bTimeoutError\b", result.error)  # the root cause, not only APITimeoutError


FREE_TEXT_CODE = f"Your input {CURRENT_QUESTION!r} is not valid"  # prose in the "code" field


def test_safe_code_replaces_free_text_with_placeholder():
    assert safe_code(FREE_TEXT_CODE) == UNSAFE_CODE
    assert safe_code("invalid_request_error") == "invalid_request_error"  # a real code is kept


def test_free_text_code_is_not_logged(make_agent):
    body = {"message": "Bad request.", "code": FREE_TEXT_CODE}
    request = httpx2.Request("POST", "https://fake.test/v1/chat/completions")
    error = BadRequestError(f"Error code: 400 - {body}",
                            response=httpx2.Response(400, request=request), body=body)
    agent, _ = make_agent([error])
    result = agent.ask(CURRENT_QUESTION, history=HISTORY)
    assert_no_question(result.error)
    assert UNSAFE_CODE in result.error


def test_dns_and_ssl_errors_look_different(make_agent):
    errors = []
    for root in (DNS_ROOT, SSL_ROOT):
        agent, _ = make_agent([connection_error(root)])
        errors.append(agent.ask("Hello").error)
    assert errors[0] != errors[1]


# ---------- progress messages (approved feature: on_progress) ----------
# The exact texts were decided with the user. Every list is compared whole, in order.

THINKING = "Thinking about your question..."  # before the first model request
CHECKING = "Checking what data is available..."  # before list_tables (or an unknown table)
QUERYING = "Getting the numbers..."  # before run_select_query
FAILED = "That did not work. Trying another way..."  # after a tool returned {"error": ...}
READING = "Reading the results..."  # after a tool returned anything else, also 0 rows


def looking(table: str) -> str:
    """The message before describe_table, with the real table name."""
    return f"Looking at the table {table}..."


def busy(seconds: int) -> str:
    """The message before a retry wait, with the real wait time."""
    return f"The model is busy. Trying again in {seconds} seconds..."


def tool_calls(*calls: tuple[str, str, str]) -> SimpleNamespace:
    """A response that asks for several tool calls: (name, arguments, call_id) each."""
    return response("", [SimpleNamespace(id=call_id,
                                         function=SimpleNamespace(name=name, arguments=args))
                         for name, args, call_id in calls])


def waiting_agent(monkeypatch, script: list, events: list) -> tuple[Agent, FakeClient]:
    """An agent with the real retry settings (5 s, 3 retries); time.sleep adds ("sleep", s)."""
    monkeypatch.setattr(agent_module.time, "sleep", lambda s: events.append(("sleep", s)))
    config = copy.deepcopy(TEST_CONFIG)
    config["agent"].update(retry_wait_sec=RETRY_WAIT_SEC, max_retries_on_429=RETRIES)
    monkeypatch.setenv(API_KEY_ENV, "test-key")
    agent = Agent(model_key="fake-model", config=config)
    fake = FakeClient(script)
    agent.client = fake
    return agent, fake


def test_progress_r1_plain_answer(make_agent):
    agent, _ = make_agent([answer("Hi")])
    events: list = []
    result = agent.ask("Hello", on_progress=events.append)
    assert events == [THINKING]
    assert result.answer == "Hi"
    assert result.stopped_reason == "answer"
    assert result.progress_error is None


def test_progress_r2_list_tables(make_agent):
    agent, _ = make_agent([tool_call("list_tables", "{}"), answer("There are tables.")])
    events: list = []
    agent.ask("Which tables are there?", on_progress=events.append)
    assert events == [THINKING, CHECKING, READING]


@pytest.mark.parametrize("table", [
    "Orders",
    "order details",
    '"Order Details"',
], ids=["Orders", "lower case", "in double quotes"])
def test_progress_r3_describe_table_shows_real_name(make_agent, table):
    real_name = "Orders" if table == "Orders" else "Order Details"
    agent, _ = make_agent([tool_call("describe_table", json.dumps({"table": table})),
                           answer("ok")])
    events: list = []
    agent.ask("Describe it", on_progress=events.append)
    assert events == [THINKING, looking(real_name), READING]


@pytest.mark.parametrize("sql, rows", [
    ("SELECT COUNT(*) AS n FROM Orders", 1),
    ("SELECT OrderID FROM Orders WHERE 1 = 0", 0),
], ids=["with rows", "0 rows"])
def test_progress_r4_query(make_agent, sql, rows):
    agent, _ = make_agent([tool_call("run_select_query", json.dumps({"sql": sql})),
                           answer("ok")])
    events: list = []
    result = agent.ask("Count", on_progress=events.append)
    assert events == [THINKING, QUERYING, READING]
    assert json.loads(result.steps[0]["result"])["row_count"] == rows  # really the case named


def test_progress_i1_failed_query_then_fixed(make_agent):
    agent, _ = make_agent([
        tool_call("run_select_query", json.dumps({"sql": "SELECT NoSuchColumn FROM Orders"})),
        tool_call("run_select_query", json.dumps({"sql": "SELECT COUNT(*) FROM Orders"}),
                  call_id="call_2"),
        answer("Fixed it."),
    ])
    events: list = []
    agent.ask("Count orders", on_progress=events.append)
    assert events == [THINKING, QUERYING, FAILED, QUERYING, READING]


@pytest.mark.parametrize("raw", [
    '{"table": "NoSuchTable"}',
    "{}",
    '{"table": 5}',
    "{not json",
    '["Orders"]',
], ids=["no such table", "no table", "table is a number", "not JSON", "a list"])
def test_progress_i2_describe_table_bad_arguments(make_agent, raw):
    agent, _ = make_agent([tool_call("describe_table", raw), answer("ok")])
    events: list = []
    agent.ask("Describe", on_progress=events.append)
    assert events == [THINKING, CHECKING, FAILED]


def test_progress_i3_unknown_tool(make_agent):
    agent, _ = make_agent([tool_call("drop_everything", "{}"), answer("ok")])
    events: list = []
    agent.ask("Do it", on_progress=events.append)
    assert events == [THINKING, FAILED]


def test_progress_i4_database_missing(make_agent, monkeypatch, tmp_path):
    monkeypatch.setattr(tools_module, "DB_PATH", tmp_path / "missing.db")
    agent, _ = make_agent([tool_call("describe_table", json.dumps({"table": "Orders"})),
                           answer("The database is not available.")])
    events: list = []
    result = agent.ask("Describe Orders", on_progress=events.append)
    assert events == [THINKING, CHECKING, FAILED]
    assert result.stopped_reason == "answer"
    assert result.answer == "The database is not available."


def test_progress_b1_two_tool_calls_in_one_response(make_agent):
    agent, _ = make_agent([
        tool_calls(("list_tables", "{}", "call_1"),
                   ("describe_table", json.dumps({"table": "Orders"}), "call_2")),
        answer("ok"),
    ])
    events: list = []
    agent.ask("Tell me about Orders", on_progress=events.append)
    assert events == [THINKING, CHECKING, READING, looking("Orders"), READING]


@pytest.mark.parametrize("cls, status", [
    (RateLimitError, 429),
    (InternalServerError, 502),
    (InternalServerError, 503),
], ids=["429", "502", "503"])
def test_progress_w1_busy_before_every_wait(monkeypatch, cls, status):
    events: list = []
    agent, fake = waiting_agent(monkeypatch, [http_error(cls, status)], events)  # repeats
    agent.ask("Hello", on_progress=events.append)
    assert events == [
        THINKING, busy(5), ("sleep", 5),
        THINKING, busy(10), ("sleep", 10),
        THINKING, busy(20), ("sleep", 20),
        THINKING,
    ]
    assert len(fake.requests) == 4


def test_progress_w2_wait_after_a_tool_repeats_the_last_message(monkeypatch):
    events: list = []
    agent, _ = waiting_agent(monkeypatch, [tool_call("list_tables", "{}"),
                                           http_error(RateLimitError, 429),
                                           answer("ok")], events)
    agent.ask("Which tables are there?", on_progress=events.append)
    assert events == [THINKING, CHECKING, READING, busy(5), ("sleep", 5), READING]


@pytest.mark.parametrize("name, args, start", [
    ("list_tables", "{}", CHECKING),
    ("describe_table", json.dumps({"table": "Orders"}), looking("Orders")),
    ("run_select_query", json.dumps({"sql": "SELECT 1"}), QUERYING),
], ids=["list_tables", "describe_table", "run_select_query"])
def test_progress_t1_start_message_comes_before_the_tool_runs(make_agent, monkeypatch,
                                                              name, args, start):
    events: list = []

    def fake_tool(**kwargs) -> str:
        events.append("tool ran")
        return "{}"

    monkeypatch.setitem(agent_module.TOOL_FUNCTIONS, name, fake_tool)
    agent, _ = make_agent([tool_call(name, args), answer("ok")])
    agent.ask("Go", on_progress=events.append)
    assert events == [THINKING, start, "tool ran", READING]


def test_progress_m1_requests_to_the_model_do_not_change(make_agent):
    script = [
        tool_call("list_tables", "{}"),
        tool_call("run_select_query", json.dumps({"sql": "SELECT NoSuchColumn FROM Orders"}),
                  call_id="call_2"),
        answer("ok"),
    ]
    agent_without, fake_without = make_agent(script)
    agent_without.ask("Count orders")
    agent_with, fake_with = make_agent(script)
    agent_with.ask("Count orders", on_progress=lambda text: None)
    assert len(fake_with.requests) == 3
    assert fake_with.requests == fake_without.requests


def test_progress_m2_no_api_key_no_messages(monkeypatch):
    monkeypatch.delenv(API_KEY_ENV, raising=False)
    agent = Agent(model_key="fake-model", config=TEST_CONFIG)
    events: list = []
    agent.ask("Hello", on_progress=events.append)
    assert events == []


def test_progress_f1_broken_callback_does_not_stop_the_answer(make_agent):
    def broken(text: str) -> None:
        raise RuntimeError("private words")

    agent, fake = make_agent([tool_call("list_tables", "{}"), answer("There are tables.")])
    result = agent.ask("Which tables are there?", on_progress=broken)
    assert result.answer == "There are tables."
    assert result.stopped_reason == "answer"
    assert len(fake.requests) == 2
    assert len(result.steps) == 1
    assert result.progress_error == "RuntimeError"  # the type only, never the text


class StopRun(BaseException):
    """Like Streamlit's StopException: a BaseException that is not an Exception."""


def test_progress_f2_base_exception_is_not_caught(make_agent):
    def stop(text: str) -> None:
        raise StopRun

    agent, fake = make_agent([answer("should not be used")])
    with pytest.raises(StopRun):
        agent.ask("Hello", on_progress=stop)
    assert fake.requests == []