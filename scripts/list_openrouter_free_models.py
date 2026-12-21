"""List free OpenRouter models (IDs ending in ':free') that support tool calling."""
import os

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

api_key = os.getenv("OPENROUTER_API_KEY")
if not api_key:
    raise SystemExit("OPENROUTER_API_KEY is missing - check your .env file")

client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=api_key)

free_with_tools = []
for model in client.models.list():
    info = model.model_dump()  # all fields OpenRouter returned, as a dict
    supported = info.get("supported_parameters") or []
    if model.id.endswith(":free") and "tools" in supported:
        context = info.get("context_length")
        free_with_tools.append((model.id, context))

print(f"Free models with tool calling: {len(free_with_tools)}\n")
for model_id, context in sorted(free_with_tools):
    print(f"  {model_id:60} context={context}")