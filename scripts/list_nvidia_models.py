"""List the models currently available on NVIDIA NIM (build.nvidia.com)."""
import os

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()  # reads .env and puts its values into environment variables

api_key = os.getenv("NVIDIA_API_KEY")
if not api_key:
    raise SystemExit("NVIDIA_API_KEY is missing - check your .env file")

client = OpenAI(
    base_url="https://integrate.api.nvidia.com/v1",
    api_key=api_key,
)

models = sorted(m.id for m in client.models.list())
print(f"Total models available: {len(models)}")

# Show only general-purpose chat model families likely to support tool calling
keywords = ("llama", "qwen", "mistral", "gpt-oss", "deepseek", "nemotron", "kimi", "glm")
print("\nCandidates for our agent:")
for model_id in models:
    if any(k in model_id.lower() for k in keywords):
        print("  ", model_id)