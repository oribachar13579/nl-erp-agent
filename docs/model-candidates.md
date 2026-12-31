# Model candidates and provider limits

All checks below were done on **2026-12-12**. Free-tier terms change often - re-check before the evaluation run.

## Providers

| Provider | Base URL | Env variable | Free-tier limits (as checked) | Source |
|---|---|---|---|---|
| NVIDIA NIM | `https://integrate.api.nvidia.com/v1` | `NVIDIA_API_KEY` | ~40 requests/minute according to the forum, varies by model; no daily cap reported; for prototyping/dev use only | NVIDIA developer forums (build.nvidia.com). Limits are not published and not shown in the account (checked 2026-12-19); measured in the evaluation run. |
| OpenRouter | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | 20 requests/minute, 50 requests/day for `:free` models (1,000/day after a $10+ credit purchase - not planned). Failed requests also count. | OpenRouter docs / help center |

Notes:
- OpenRouter can also return `429 - Provider returned error` when the upstream provider of a free model is overloaded, even when we are within our own quota.
- Budget estimate for evaluation: N = 30+ questions x K = 4-6 requests per run = ~150-180 requests per model. NVIDIA fits in one run; on OpenRouter this needs ~3-4 days or several team keys.

## Privacy and data use (checked 2026-12-19)

Lesson 5 criterion: what happens to what we send. We send only questions about the
public Northwind sample data and the tool results, so there is no personal data in our own use.

| Provider | What happens to prompts | Our setting |
|---|---|---|
| NVIDIA NIM | Trial service for testing and evaluation, not production. The API Trial Terms (section 3.3) let NVIDIA use prompts and outputs to improve its products, and forbid sending personal or sensitive data. | Nothing to set. Rate limits are per model and are not published or shown in the account (checked 2026-12-19); we measure them in the evaluation run. |
| OpenRouter | OpenRouter itself does not store prompts unless prompt logging is turned on. Each upstream provider has its own policy; free endpoints may train on requests. | Account privacy settings: "free endpoints that train on request data" = ON (kept on so the `:free` model stays available); "free endpoints that publish prompts" = OFF; paid endpoints that train = OFF; 1% data discount = OFF; provisional providers = OFF. |

Decision: both providers are acceptable for this project, because the data is a public sample.
Because the live demo is public, the app should tell users not to enter personal data (task 18).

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

A single passing call shows the model *can* call tools. It says nothing yet about reliability - that is measured in the evaluation (30+ questions, Wilson interval).

## Decisions (2026-12-19)

- Default model: `nemotron-nvidia` (`nvidia/nemotron-3.5-lightning-30b-a3b`) - passed the smoke test in 1.0s; no daily cap reported.
- Comparison model: `glm-nvidia` (`z-ai/glm-5.3-flash`) - passed, but slower (30.9s).
- Gemma on OpenRouter (free): not used for now - repeated 429 (provider overloaded).
- The final choice is made after the evaluation, in the model selection table (weights set before the scores).

## Other candidates seen (not tested yet)

- NVIDIA: `mistralai/mistral-large-4-1t-a52b`, `moonshotai/kimi-k3.1-pro`, `nvidia/nemotron-3-ultra-550b-a55b`
- OpenRouter (free, with tools): `nvidia/nemotron-3-ultra-550b-a55b:free`, `meta/muse-ember-1.1:free`, `recursive/flint-v1.1:free`

## Selection weights (set 2026-12-28, before the evaluation run)

Method: lesson 5. First a pass/fail filter, then a score of 1-5 per criterion.
Total = sum of (score x weight).

| Criterion | Weight | Why |
|---|---|---|
| Tool-calling reliability | 0.7 | A wrong number is worse than a slow answer |
| Cost (time and requests) | 0.2 | Both models are free, but the manager waits for the answer |
| Integration | 0.1 | Same provider and same code, so both models get the same score |
| Autonomy | 0 | Not relevant to this choice: it is set in our own code |
| Privacy | filter | Pass/fail, no weight. Both pass, because the data is a public sample |

How a measurement becomes a score:

| Score | Correct answers (c/R) | Median time per question | Average requests per question |
|---|---|---|---|
| 5 | 95% or more | up to 10 s | up to 3.5 |
| 4 | 85% or more | up to 20 s | up to 4.5 |
| 3 | 70% or more | up to 40 s | up to 5.5 |
| 2 | 50% or more | up to 60 s | up to 6.5 |
| 1 | less than 50% | more than 60 s | more than 6.5 |

Rules:
- Cost score = the lower of the time score and the requests score. Time includes waiting after a 429 error.
- Integration: 5 = a change in `config.toml` only, 3 = a small code change, 1 = separate code.
- If the 95% Wilson intervals of the two models overlap, we cannot say which one is more reliable.
  Both then get the same reliability score, from their combined result, and the other criteria decide.
- If the totals are equal, the faster model is chosen.

What we already knew when we set the weights: one full question per model (2026-12-12),
6.1 s and 5 requests for Nemotron, 84.4 s and 3 requests for GLM. No evaluation results existed yet.

Check again: right before the evaluation run, and whenever the model, temperature, tools or system prompt change.

## Check on the day of the run (2026-12-30): GLM replaced

Limits checked again: still about 40 requests/minute according to the NVIDIA developer forums, no published daily cap.

Trial question, not from the evaluation set: "How many customers do we have?" (93), with our own agent and settings.
Limit for one request: 60 seconds.

| Model | Answered 93 | Time | What happened |
|---|---|---|---|
| `nvidia/nemotron-3.5-lightning-30b-a3b` | 1 of 1 | 10.1 s | works |
| `z-ai/glm-5.3-flash` | 0 of 7 (17:36-18:37) | - | timeout after 60 s, every time |
| `mistralai/mistral-large-4-1t-a52b` | 0 of 3 | - | HTTP 410, not available to us |
| `moonshotai/kimi-k3.1-pro` | 0 of 3 | - | timeout after 60 s, every time |
| `nvidia/nemotron-3-ultra-550b-a55b` | 3 of 3 | 2.5 s | works |

- Other developers report the same GLM timeouts on the NVIDIA forum since September 2026, so we did not wait for it.
- Rule, set before the trial: a candidate passes with at least 2 of 3 right answers, and the fastest one that passes is chosen.
- Decision: compare `nemotron-nvidia` with `nemotron-ultra-nvidia` (Nemotron 3 Ultra). GLM is out because it does not respond, not because of its answers.
- When this was decided, the run of the first model was finished, but its results had not been shown to the team (Claude had read the answers, to fix writing-style bugs in the checker).
- The weights, the score steps and the comparison rules did not change.

## Final choice (2026-12-31)

- Default model: `nemotron-ultra-nvidia` (Nemotron 3 Ultra). Weighted score 3.6, compared with 3.2 for `nemotron-nvidia`.
- The app shows only the two models we compared. GLM and the OpenRouter model were removed from `config.toml`.
- The results are in `evaluation/results/summary.md`.
