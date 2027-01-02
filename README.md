# Northwind Data Assistant

Ask business questions about sales in plain language and get an answer from the database, without knowing SQL.

**Live demo:** https://nl-erp-agent.streamlit.app
(If the app was asleep, the first load can take up to a minute.)

## What it does

A sales or operations manager types a question, for example "Who are the top 5 customers by revenue in the last year?".
An LLM agent checks the database structure, writes a `SELECT` query, runs it and returns:

- a short answer in words
- the result table, with a CSV download
- a simple bar chart, when the result fits one
- the SQL that ran
- the steps the agent took: which tool, with which arguments, and what came back

When the database does not hold the answer, the agent says what is missing and does not make up a number.
For example, there is no product cost, so it cannot calculate profit.

The data is the public [Northwind database for SQLite](https://github.com/jpwhite3/northwind-SQLite3) (MIT license):
16,282 orders from 2012-07-10 to 2023-10-28.

## How it works

The model decides which tool to call. Our code runs the tool and sends the result back, until there is a final answer.

| Tool | What it returns |
|---|---|
| `list_tables` | every table with its columns, types and keys |
| `describe_table` | columns, row count and 3 sample rows of one table |
| `run_select_query` | the result of a `SELECT` query, up to 50 rows |

The database is read-only in two layers: the code rejects anything that is not a `SELECT`, and the file itself is opened in read-only mode.

## Install

You need Python 3.12 and git.

```bash
git clone https://github.com/oribachar13579/nl-erp-agent.git
cd nl-erp-agent
python -m venv .venv
```

Activate the virtual environment:

```bash
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate
```

Install the packages:

```bash
pip install -r requirements.txt
```

The database is already in the repository (`data/northwind.db`), so there is nothing else to download.

## API keys and environment variables

Copy `.env.example` to a new file named `.env` and fill in the values. `.env` is in `.gitignore` and must never be committed.

| Variable | Required | What it is |
|---|---|---|
| `NVIDIA_API_KEY` | yes, for the default model | a free key from [build.nvidia.com](https://build.nvidia.com) |
| `OPENROUTER_API_KEY` | only for the OpenRouter scripts in `scripts/` | a free key from [openrouter.ai](https://openrouter.ai) |
| `MODEL_NAME` | no | a model key from `config.toml`, such as `nemotron-nvidia`. Overrides the default model |

On Streamlit Community Cloud the same keys are stored in the app's Secrets.

## Run

The web app:

```bash
streamlit run app.py
```

It opens at http://localhost:8501.

One question from the terminal, with every step printed:

```bash
python scripts/ask.py "How many customers do we have?"
python scripts/ask.py "How many customers do we have?" nemotron-nvidia
```

## Switch models

Models, providers and limits are defined in `config.toml`. Any OpenAI-compatible provider can be added there without changing the code.
In the app, the model is chosen in the sidebar.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
ruff check .
```

The tests use a fake client, so they need no API key and make no model calls.

## Evaluation

We compared two models on the same 35 questions, on 2026-12-30.

| Model | Correct | Wilson 95% | Median time |
|---|---|---|---|
| Nemotron 3 Ultra (chosen) | 30/35 | 70.6% - 93.7% | 5.1 s |
| Nemotron 3.5 Lightning | 24/35 | 52.0% - 81.4% | 30.0 s |

The intervals overlap, so this set cannot show which model is more reliable. Ultra was chosen because it is faster and
needs fewer requests. The full results are in `evaluation/results/summary.md`, and the rules are in
`docs/evaluation-questions.md`.

To compute the results again from the saved answers (no API key needed):

```bash
python evaluation/grade.py
python evaluation/chart.py
```

To ask the models again, first move `evaluation/results/` to another place, because saved questions are skipped. Then:

```bash
python evaluation/run_evaluation.py nemotron-nvidia
python evaluation/run_evaluation.py nemotron-ultra-nvidia
python evaluation/grade.py review
```

The last command writes `evaluation/results/review.html`, a page for the answers that a person must check. Save the
decisions file from that page in `evaluation/results/`, and run `grade.py` and `chart.py`.

## Project structure

| Path | What is in it |
|---|---|
| `app.py` | the Streamlit interface |
| `agent/agent.py` | the agent loop, the system prompt and retries |
| `agent/tools.py` | the three tools |
| `config.toml` | models, providers and limits |
| `data/northwind.db` | the database |
| `docs/` | specification, use case, data notes, model candidates and evaluation questions |
| `evaluation/` | the evaluation: reference answers, scripts and results |
| `scripts/` | helper scripts |
| `tests/` | automated tests |
| `CLAUDE.md` | the project rules for AI coding tools |

## Team

Ori Bachar and Noa Hartman. Course project, 2026.
