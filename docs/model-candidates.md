# Model candidates and provider limits

All checks below were done on **2026-12-12**. Free-tier terms change often - re-check before the evaluation run (stage 7).

## Providers

| Provider | Base URL | Env variable | Free-tier limits (as checked) | Source |
|---|---|---|---|---|
| NVIDIA NIM | `https://integrate.api.nvidia.com/v1` | `NVIDIA_API_KEY` | ~40 requests/minute, no daily cap reported; for prototyping/dev use only | NVIDIA developer forums (build.nvidia.com) |
| OpenRouter | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | 20 requests/minute, 50 requests/day for `:free` models (1,000/day after a $10+ credit purchase - not planned). Failed requests also count. | OpenRouter docs / help center |

Notes:
- OpenRouter can also return `429 - Provider returned error` when the upstream provider of a free model is overloaded, even when we are within our own quota.
- Budget estimate for evaluation: N = 30+ questions x K = 4-6 requests per run = ~150-180 requests per model. NVIDIA fits in one run; on OpenRouter this needs ~3-4 days or several team keys.

## First tool-calling check (smoke test)

Script: `scripts/tool_call_smoke_test.py`
Question: "Which columns does the Orders table have?"
Pass rule: the model requests `describe_table` with `table="Orders"`.

| Provider | Model | Result | Time |
|---|---|---|---|
| NVIDIA | `z-ai/glm-5.3-flash` | PASS | 30.9s |
| NVIDIA | `nvidia/nemotron-3.5-lightning-30b-a3b` | PASS | 1.0s |
| OpenRouter | `nvidia/nemotron-3.5-lightning:free` | PASS | 0.8s |
| OpenRouter | `google/gemma-4-31b-it:free` | 429 x3 (provider overloaded, 04:35-04:46 Israel time) - retry later | - |
| OpenRouter | `google/gemma-4-26b-a4b-it:free` | 429 x2 (provider overloaded, 04:41-04:46 Israel time) - retry later | - |

A single passing call shows the model *can* call tools. It says nothing yet about reliability - that is measured in stage 7 (30+ questions, Wilson interval).

## Other candidates seen (not tested yet)

- NVIDIA: `mistralai/mistral-large-4-1t-a52b`, `moonshotai/kimi-k3.1-pro`, `nvidia/nemotron-3-ultra-550b-a55b`
- OpenRouter (free, with tools): `nvidia/nemotron-3-ultra-550b-a55b:free`, `meta/muse-ember-1.1:free`, `recursive/flint-v1.1:free`