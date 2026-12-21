"""Smoke test: does a model request the right tool with the right argument?

Usage:
    python scripts/tool_call_smoke_test.py <provider> <model>
Example:
    python scripts/tool_call_smoke_test.py nvidia z-ai/glm-5.3-flash
"""
import json
import os
import sys
import time

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

# provider name -> (base URL, name of the env variable that holds the key)
PROVIDERS = {
    "nvidia": ("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
}

# Tool definitions in the OpenAI format (only the description - no real code yet)
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_tables",
            "description": "Return the names of all tables in the company's ERP database.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe_table",
            "description": "Return the columns, their types and 3 sample rows of one table.",
            "parameters": {
                "type": "object",
                "properties": {
                    "table": {
                        "type": "string",
                        "description": "Exact table name, e.g. 'Orders'",
                    }
                },
                "required": ["table"],
            },
        },
    },
]

SYSTEM_PROMPT = (
    "You answer questions about a company's ERP database. "
    "Always use the tools to look at the database; never guess table or column names."
)
QUESTION = "Which columns does the Orders table have?"
EXPECTED_TOOL = "describe_table"
EXPECTED_TABLE = "Orders"


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in PROVIDERS:
        raise SystemExit(__doc__)
    provider, model = sys.argv[1], sys.argv[2]

    base_url, key_name = PROVIDERS[provider]
    api_key = os.getenv(key_name)
    if not api_key:
        raise SystemExit(f"{key_name} is missing - check your .env file")

    client = OpenAI(base_url=base_url, api_key=api_key)
    print(f"Provider: {provider} | Model: {model}")
    print(f"Question: {QUESTION}\n")

    start = time.time()
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": QUESTION},
            ],
            tools=TOOLS,
            tool_choice="auto",
            temperature=0,
        )
    except Exception as error:  # show a short, readable error instead of a traceback
        print(f"REQUEST FAILED: {type(error).__name__}: {error}")
        return
    elapsed = time.time() - start

    message = response.choices[0].message
    if not message.tool_calls:
        print("RESULT: FAIL - the model answered in text instead of calling a tool:")
        print(message.content)
        print(f"\nTime: {elapsed:.1f}s")
        return

    passed = False
    for call in message.tool_calls:
        name = call.function.name
        raw_args = call.function.arguments
        print(f"Tool requested: {name}")
        print(f"Arguments:      {raw_args}")
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError:
            print("  -> arguments are not valid JSON")
            continue
        if name == EXPECTED_TOOL and str(args.get("table", "")).strip() == EXPECTED_TABLE:
            passed = True

    print()
    if passed:
        print("RESULT: PASS - right tool, right argument")
    else:
        print(f"RESULT: FAIL - expected {EXPECTED_TOOL}(table='{EXPECTED_TABLE}')")
    print(f"Time: {elapsed:.1f}s")


if __name__ == "__main__":
    main()