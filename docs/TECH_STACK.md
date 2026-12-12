# Tech Stack - Healthcare Insurance Claims Review AI Agent

Author: Arya Gupta

The stack is deliberately small: Python, the standard library and **one runtime dependency**
(Pydantic). The OpenAI SDK is an optional extra that is only needed for `--llm openai`; the
offline demo, the tests and CI run without it.

## 1. At a glance

| Layer | Technology | Used for | Where in the code |
|---|---|---|---|
| Language | Python 3.11+ | Everything | `src/claims_agent/` |
| Standard library | `csv`, `json`, `decimal`, `datetime`, `re`, `argparse`, ... | Loading data, money, dates, regex planner, CLI | all modules (see section 2.2) |
| Validation and schemas | Pydantic v2 | Validate CSV rows and tool arguments; generate tool JSON schemas | `models.py`, `agent.py`, `tools.py`, `data.py` |
| Agent | Framework-free loop | Tool calling, approval gate, step limit, trace | `agent.py` - `Agent.run`, `Agent._execute` |
| LLM (optional) | OpenAI Python SDK | Real model with tool calling | `llm.py` - `OpenAIChat` |
| LLM (default) | Offline rule-based planner | Deterministic "LLM" with keyword rules | `llm.py` - `RuleBasedLLM`; `planner.py` - `OfflinePlanner` |
| Data | CSV files + in-memory store | Synthetic members, providers, procedures, claims | `data/*.csv`; `data.py` - `ClaimsStore` |
| Output | JSON audit file | Record of an approved routing action | `tools.py` - `route_claim` writes `outbox/route-<claim>.json` |
| Packaging | `pyproject.toml`, setuptools, src layout | Install and the `claims-agent` command | `pyproject.toml` |
| Testing | pytest + pytest-cov | 68 tests, coverage report | `tests/` |
| Lint and format | Ruff | Lint rules and formatting check | `[tool.ruff]` in `pyproject.toml` |
| CI | GitHub Actions | Lint, test and smoke-test on Python 3.11-3.13 | `.github/workflows/ci.yml` |
| License | MIT | Open reuse | `LICENSE` |

## 2. Each technology and why it is used

### 2.1 Python 3.11+

- **What it is:** a general-purpose language widely used for data and AI work.
- **Why this project uses it:** the code relies on features added in 3.11: `enum.StrEnum`
  (for `Severity` and `Queue`) and `datetime.UTC` (for the routing timestamp). `pyproject.toml`
  sets `requires-python = ">=3.11"`.
- **Where it is used:** every file in `src/claims_agent/`.
- **Alternatives considered:** TypeScript or Java. Python has the simplest path to Pydantic and
  the LLM SDKs and is easy to read in an interview.
- **Trade-offs and limits:** slower than compiled languages; type hints are not enforced at run
  time (Pydantic covers the important boundaries).
- **When I would switch:** if the team's platform were JVM or Node based.

### 2.2 Standard-library modules

Every `import` in `src/` was checked. Grouped by purpose:

| Group | Modules | What they do in this project |
|---|---|---|
| Data and files | `csv`, `json`, `pathlib` | `csv.DictReader` reads the CSV files (`read_csv`); `json` builds tool messages and the outbox file; `Path` for data and outbox folders |
| Money and time | `decimal`, `datetime` | `Decimal` for exact amounts and the 3x outlier limit; `date` for service and coverage dates; `datetime.now(UTC)` for `routed_at` |
| Data structures | `collections`, `collections.abc`, `dataclasses`, `enum`, `functools` | `defaultdict` builds the duplicate index, `Counter` counts claims per queue; `Callable`/`Iterable` for type hints; frozen `@dataclass` for `Rule`, `Tool`, `Step`, `ToolCall`; `StrEnum` for `Severity`/`Queue`; `cached_property` for `claims_by_key` |
| Typing and design | `typing`, `abc`, `__future__` | `Literal`, `Any`, `TypeVar`, `Protocol` (the `LLM` interface); `ABC`/`abstractmethod` for `RuleBasedLLM`; `from __future__ import annotations` in every module |
| Text | `re` | Regular expressions in `planner.py` find claim ids, rule ids and intent words |
| CLI and runtime | `argparse`, `sys`, `os`, `logging` | `argparse` parses `ask`/`demo` and flags; `sys.stdin.isatty()` decides whether to prompt; `os.environ` reads `OPENAI_API_KEY`/`OPENAI_MODEL`; `logging` for `--verbose` |

- **What it is:** the modules that ship with Python itself.
- **Why this project uses it:** no extra dependency for things Python already does well.
- **Where it is used:** see the table above.
- **Alternatives considered:** Click or Typer instead of `argparse`; pandas instead of `csv`.
- **Trade-offs and limits:** `argparse` is more verbose than Click or Typer, but two commands do
  not need more.
- **When I would switch:** a CLI with many subcommands (Typer), or large tabular data (pandas).

### 2.3 Pydantic v2

- **What it is:** a library that validates data against Python type hints and produces JSON Schema.
- **Why this project uses it:** one model does three jobs. It validates each CSV row (`Claim`,
  `Member`, ...), validates tool arguments from the LLM (`ClaimInput`, `RouteInput`, ...) and
  generates the JSON schema the LLM sees (`Tool.schema()` calls `model_json_schema()`).
- **Where it is used:** `models.py` (`Record` with `frozen=True, extra="forbid"`, `Field`
  patterns such as `^CLM-\d{4}$`, `field_validator` for `allowed_dx_prefixes`, `computed_field`
  for `highest_severity`); `agent.py` (`ToolInput`, `ValidationError`, `to_jsonable_python` from
  `pydantic_core`); `tools.py` (input models); `data.py` (`model_validate`).
- **Alternatives considered:** dataclasses with hand-written checks (more code, no schema), or
  marshmallow (separate schema classes).
- **Trade-offs and limits:** a compiled dependency; error messages need shortening for the model
  (`_describe` in `agent.py` does that).
- **When I would switch:** rarely; it is the common choice for this job.

### 2.4 Framework-free agent loop

- **What it is:** about 100 lines of logic in `agent.py`: send messages and tool schemas to the
  LLM, run requested tools, feed results back, stop on a text answer or after `max_steps`.
- **Why this project uses it:** every guardrail is visible and testable: unknown-tool errors,
  argument validation, the approval gate, the step limit and the `Step` trace.
- **Where it is used:** `Agent.run`, `Agent._execute`, `Tool`, `ToolInput`, `AgentResult`.
- **Alternatives considered:** LangChain, LangGraph, CrewAI and the OpenAI Agents SDK. They add
  memory, graphs, multi-agent roles and tracing, but also many concepts and dependencies that a
  six-tool, single-agent project does not need.
- **Trade-offs and limits:** no persistence between questions, no streaming, no parallel
  branches; tool calls run one after another.
- **When I would switch:** multi-step workflows that must pause and resume, several cooperating
  agents, or built-in tracing dashboards (LangGraph or the OpenAI Agents SDK would fit).

### 2.5 OpenAI Python SDK (optional extra) and OpenAI-compatible endpoints

- **What it is:** the official client for the Chat Completions API, which supports tool calling.
- **Why this project uses it:** to show the same agent working with a real model.
- **Where it is used:** `llm.py` - `OpenAIChat`. The import is lazy (inside `__init__`), so
  offline mode never needs the package. It uses a 30-second timeout and `max_retries=2`. The model
  comes from the argument, then `OPENAI_MODEL`, then `gpt-4.1-mini`. `OPENAI_BASE_URL` points the
  SDK at any OpenAI-compatible endpoint. `cli.make_llm` refuses to start without `OPENAI_API_KEY`.
- **Alternatives considered:** other vendor SDKs. The agent depends only on the small `LLM`
  protocol (`complete(messages, tools) -> LLMReply`), so a new provider means one new adapter.
- **Trade-offs and limits:** network, cost and non-deterministic answers; not used in CI.
- **When I would switch:** if an organisation standardises on another provider.

### 2.6 Offline rule-based planner

- **What it is:** `RuleBasedLLM` (in `llm.py`) speaks the same message format as a chat model;
  `OfflinePlanner` (in `planner.py`) subclasses it and decides the next step with regular
  expressions (`CLAIM_ID`, `RULE_ID`, `ROUTE_WORDS`, `PENDING_WORDS`).
- **Why this project uses it:** the demo, tests and CI run with no key, no network and no cost,
  and the answers are templates filled only from tool outputs.
- **Where it is used:** `OfflinePlanner.next_step`, `_claims_flow`, `_pending_answer` and
  `_rules_answer` in `planner.py`; chosen by `cli.make_llm` when `--llm offline` (the default).
- **Alternatives considered:** recorded LLM responses. They break when prompts change.
- **Trade-offs and limits:** only understands a fixed set of question shapes; anything else gets
  a help message.
- **When I would switch:** never removed - it is also the test double for the loop.

### 2.7 CSV/JSON files and an in-memory store

- **What it is:** four CSV files in `data/` loaded into `ClaimsStore` (dictionaries keyed by id);
  approved routing actions are written as JSON files to `outbox/` (git-ignored).
- **Why this project uses it:** 15 claims fit easily in memory, and CSV files are easy to read
  and edit. `read_csv` validates each row and reports the file name and row number.
- **Where it is used:** `data.py` - `read_csv`, `load_store`, `ClaimsStore.claim`,
  `ClaimsStore.claims_by_key`; `tools.py` - `route_claim` for the outbox file.
- **Alternatives considered:** SQLite or PostgreSQL.
- **Trade-offs and limits:** no concurrent users, no history, data reloaded on every start;
  routing the same claim again overwrites its outbox file.
- **When I would switch:** thousands of claims or several users - a database behind the same
  `ClaimsStore` methods.

### 2.8 Packaging: pyproject.toml, setuptools, src layout, console script

- **What it is:** a single `pyproject.toml` with the setuptools build backend; code lives in
  `src/claims_agent/`.
- **Why this project uses it:** `pip install -e ".[dev]"` installs the package and creates the
  `claims-agent` command (`[project.scripts] claims-agent = "claims_agent.cli:main"`). The src
  layout keeps the importable package separate from `tests/`, `data/` and `docs/`.
- **Where it is used:** `pyproject.toml` (`[build-system]`, `[project]`, `[project.scripts]`,
  `[tool.setuptools.packages.find] where = ["src"]`); `cli.main` is the entry point.
- **Alternatives considered:** Poetry, uv, Hatch. setuptools needs no extra tool.
- **Trade-offs and limits:** no lock file, so dependency versions are minimums only.
- **When I would switch:** for a deployed service I would add a lock file (for example with uv).

### 2.9 pytest and pytest-cov

- **What it is:** the standard Python test runner, plus a coverage plugin.
- **Why this project uses it:** fixtures and `parametrize` keep the 68 tests short, e.g. the
  boundary tests for R03 (180 vs 181 days) and R07 (3000.00 vs 3000.01).
- **Where it is used:** `tests/`; `pythonpath = ["src"]` in `pyproject.toml` lets `pytest` run
  before installation. When I ran `pytest --cov=claims_agent` locally, total coverage was 97%.
- **Alternatives considered:** `unittest` (more boilerplate).
- **Trade-offs and limits:** coverage shows lines run, not that every behaviour is correct.
- **When I would switch:** no reason to.

### 2.10 Ruff

- **What it is:** a fast linter and formatter.
- **Why this project uses it:** one tool replaces several (style, import sorting, bug patterns,
  formatting). Configured with `line-length = 100`, `target-version = "py311"` and rule sets
  `E, F, W, I, B, UP, SIM, RUF`.
- **Where it is used:** `[tool.ruff]` in `pyproject.toml`; the `Lint` step in CI runs
  `ruff check .` and `ruff format --check .`.
- **Alternatives considered:** flake8 + isort + black.
- **Trade-offs and limits:** does not type-check (no mypy in this project).
- **When I would switch:** I would add a type checker rather than replace Ruff.

### 2.11 GitHub Actions

- **What it is:** CI that runs on every push to `main` and on pull requests.
- **Why this project uses it:** proves the project installs and passes on a clean machine.
- **Where it is used:** `.github/workflows/ci.yml` - Python 3.11, 3.12 and 3.13 on `ubuntu-latest`;
  install `.[dev]`, `ruff check .`, `ruff format --check .`, `pytest --cov=claims_agent
  --cov-report=term-missing`, then `claims-agent demo` as a smoke test; `contents: read` only.
- **Alternatives considered:** other hosted CI services.
- **Trade-offs and limits:** Linux only in the matrix.
- **When I would switch:** if the organisation uses another CI system.

### 2.12 MIT license

- **What it is:** a short permissive open-source license (`LICENSE`, `license = "MIT"`).
- **Why this project uses it:** anyone can read, run and reuse the sample.
- **Where it is used:** `LICENSE`; `license` and `license-files` in `pyproject.toml`.
- **Alternatives considered:** Apache-2.0 (adds a patent clause; longer to read).
- **Trade-offs and limits:** others may reuse the code commercially; fine for a portfolio project.
- **When I would switch:** if an employer or contributors required a different license.

## 3. What is deliberately not used, and why

| Not used | Why not here |
|---|---|
| pandas / numpy | 15 claims and simple per-claim rules; dictionaries and lists are enough and easier to explain |
| A database (SQLite, PostgreSQL) | Read-only, tiny dataset; `ClaimsStore` hides storage so it can be added later |
| A web framework (FastAPI, Flask) | The user interface is a CLI; an API is a future idea |
| Docker | Pure Python with one dependency; `pip install -e .` is enough |
| LangChain and other agent frameworks | The loop is small and fully visible; see 2.4 |
| Vector databases and embeddings | Answers come from exact lookups and rules, not from searching documents |
| An LLM for rule decisions | Rule outcomes must be repeatable and explainable, so they are plain Python |

## 4. Dependencies

```toml
[project]
requires-python = ">=3.11"
dependencies = ["pydantic>=2.7"]

[project.optional-dependencies]
llm = ["openai>=1.40"]                            # only for --llm openai
dev = ["pytest>=8", "pytest-cov>=5", "ruff>=0.6"]
```

- **Runtime:** `pydantic` only (it brings `pydantic_core`, which `agent.py` imports directly).
- **Optional (`[llm]`):** `openai`, imported lazily by `OpenAIChat`.
- **Development (`[dev]`):** `pytest`, `pytest-cov`, `ruff`.
- **Build:** `setuptools>=77`.

## 5. How the pieces fit together

1. **`cli.py` - `main`** parses the command (`ask` or `demo`) and flags (`--llm`, `--approve`,
   `--data-dir`, `--outbox`, `--verbose`).
2. **`data.py` - `load_store`** reads the four CSV files with `read_csv`; each row becomes a
   validated Pydantic model from **`models.py`**.
3. **`tools.py` - `build_tools`** creates six tools as closures over the store and the outbox folder.
4. **`cli.py` - `make_llm`, `make_approver`** pick `OfflinePlanner` (**`planner.py`**) or `OpenAIChat`
   (**`llm.py`**), and the approver (`--approve`, interactive prompt, or deny).
5. **`agent.py` - `Agent.run`** sends the system prompt, the question and the tool schemas to the LLM.
6. The LLM replies with a tool call. **`Agent._execute`** checks the tool exists, validates the
   arguments, asks for approval if needed and runs the handler.
7. The handler calls **`rules.py`** (`review_claim`, `review_pending`, `RULES`), which runs the
   rules and picks the queue.
8. The result goes back to the LLM as a `tool` message; steps 6-8 repeat until the LLM answers
   with text or `max_steps` (8) is reached.
9. **`cli.py` - `print_result`** prints the question, each step with its status, and the answer.
