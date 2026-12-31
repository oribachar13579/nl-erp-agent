"""Ask the agent one question from the terminal and print every step.

Usage (from the project folder):
    python scripts/ask.py "How many orders did each shipper ship?"
    python scripts/ask.py "How many orders did each shipper ship?" nemotron-nvidia
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.agent import Agent, available_models  # noqa: E402


def short(text, limit=300):
    text = str(text)
    return text if len(text) <= limit else text[:limit] + " ..."


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        print("Models:", ", ".join(available_models()))
        sys.exit(1)

    question = sys.argv[1]
    model_key = sys.argv[2] if len(sys.argv) > 2 else None
    agent = Agent(model_key)

    print(f"Model: {agent.model_key} ({agent.model})")
    print(f"Question: {question}\n")

    result = agent.ask(question)

    for i, step in enumerate(result.steps, 1):
        print(f"--- step {i}: {step['tool']}({step['arguments']})")
        print(f"    result: {short(step['result'])}")

    print("\n=== answer ===")
    print(result.answer)
    print(f"\nstopped: {result.stopped_reason} | requests: {result.requests} "
          f"| time: {result.elapsed_sec}s")
    if result.error:
        print(f"error detail: {short(result.error)}")


if __name__ == "__main__":
    main()