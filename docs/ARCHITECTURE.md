# Architecture - Healthcare Insurance Claims Review AI Agent

Author: Arya Gupta

## 1. Overview

**Problem.** Before a health insurance claim is paid, an analyst checks routine things: is the
member covered, was the claim filed on time, is prior authorization present, is it a duplicate,
is the amount reasonable? These checks are repetitive, and missing one causes rework or improper
payments.

**Users.** Claims analysts and operations leads.

**What the system does**

- Runs eight deterministic policy rules on each pending claim and explains every finding.
- Recommends a work queue and ranks claims so the most urgent ones are handled first.
- Answers plain-English questions through a tool-calling agent.
- Routes a claim to a queue only after a human approves, and saves an audit record.

**Out of scope.** Final payment decisions, medical-necessity review, real patient data, and real
claim formats such as X12 837.

## 2. System diagram

```mermaid
flowchart LR
    U([Claims analyst]) -->|question| CLI[cli.py]
    CLI --> AG[Agent loop - agent.py]
    AG <-->|messages + tool schemas| LLM{{LLM - OfflinePlanner or OpenAIChat}}
    AG -->|validated tool call| T[tools.py]
    T --> R[rules.py - R01-R08, routing, ranking]
    R --> S[(ClaimsStore - in memory)]
    D[/CSV files in the data folder/] -->|data.py validates rows| S
    T -->|route_claim| AP{Human approval}
    AP -->|approved| O[/audit JSON file in the outbox folder/]
    AP -->|denied| X[Rejected step returned to the LLM]
```

The LLM never reads files or decides a rule outcome. It can only call tools, and tools call the
deterministic rule engine.

## 3. Request walkthrough

Question: *"Review claim CLM-1004 and route it to the right queue."*

```mermaid
sequenceDiagram
    actor Analyst
    participant CLI as cli.py
    participant Agent as Agent loop
    participant LLM as LLM (OfflinePlanner)
    participant Tools as tools.py
    participant Rules as rules.py
    Analyst->>CLI: ask "Review claim CLM-1004 and route it..."
    CLI->>Agent: run(question)
    Agent->>LLM: system prompt + question + 6 tool schemas
    LLM-->>Agent: call review_claim(claim_id=CLM-1004)
    Agent->>Tools: validate ClaimInput, run handler
    Tools->>Rules: review_claim(claim, store)
    Rules-->>Tools: findings R04, R05, R07 and queue request_information
    Tools-->>Agent: status ok + review JSON
    Agent->>LLM: conversation + tool result
    LLM-->>Agent: call route_claim(CLM-1004, request_information, note)
    Agent->>Analyst: Approve route_claim? [y/N]
    Analyst-->>Agent: no
    Agent->>LLM: tool result: rejected
    LLM-->>Agent: final answer (findings + "needs human approval")
    Agent-->>CLI: AgentResult(answer, steps)
    CLI-->>Analyst: step trace + answer
```

Actual step trace printed by `claims-agent demo`:

```text
step 1: review_claim({"claim_id": "CLM-1004"}) -> ok
step 2: route_claim({"claim_id": "CLM-1004", "queue": "request_information", "note": "Pre-review recommendation (rules fired: R04, R05, R07)."}) -> rejected
```

## 4. Components

| Module | Responsibility | Key functions and classes |
|---|---|---|
| `models.py` | Typed, validated records and enums | `Claim`, `Member`, `Procedure`, `Finding`, `ClaimReview`, `Severity`, `Queue` |
| `data.py` | Load CSV files; report the exact bad row | `read_csv`, `load_store`, `ClaimsStore.claim`, `claims_by_key` |
| `rules.py` | Business rules, routing and ranking | `@rule`, `review_claim`, `recommend_queue`, `review_pending` |
| `tools.py` | Agent-facing API: typed inputs, plain outputs | `build_tools`, `SYSTEM_PROMPT` |
| `planner.py` | Offline "LLM" made of keyword rules | `OfflinePlanner.next_step` |
| `agent.py` | Generic tool-calling loop with guardrails | `Agent.run`, `Tool`, `ToolInput`, `AgentResult` |
| `llm.py` | LLM abstraction and adapters | `LLM` protocol, `OpenAIChat`, `RuleBasedLLM` |
| `cli.py` | Command line, approval prompt, trace output | `main`, `build_agent`, `make_approver` |

Dependencies point one way: `cli -> agent/tools -> rules -> data/models`. The rule engine does not
know an agent exists, so it can be reused by a batch job or an API.

## 5. Data model

| File | Fields | Notes |
|---|---|---|
| `members.csv` | member_id, plan_id, coverage_start, coverage_end | blank end = still covered |
| `providers.csv` | provider_id, specialty, in_network | |
| `procedures.csv` | code, description, typical_amount, requires_prior_auth, allowed_dx_prefixes | `allowed_dx_prefixes` like `M;S` |
| `claims.csv` | claim_id, member_id, provider_id, service_date, submitted_date, procedure_code, diagnosis_code, billed_amount, prior_auth_number, status | 15 claims |

Procedure codes (`PRC-...`) are invented on purpose: real CPT codes are licensed. Diagnosis codes
follow the public ICD-10-CM format. Members and providers are opaque ids, not people.

Planted scenarios (verified by `tests/test_rules.py`):

| Claim | Planted issue | Rules | Recommended queue |
|---|---|---|---|
| CLM-1001 | clean claim | - | ready_for_adjudication |
| CLM-1002 | MRI without prior authorization | R04 | request_information |
| CLM-1003 | duplicate of CLM-1001 | R06 | duplicate_review |
| CLM-1004 | no prior auth, asthma diagnosis for knee MRI, billed 4x typical | R04, R05, R07 | request_information |
| CLM-1005 | service after coverage ended | R02 | eligibility_review |
| CLM-1006 | submitted 237 days after service | R03 | eligibility_review |
| CLM-1007 | missing diagnosis code | R01 | request_information |
| CLM-1008 | out-of-network provider | R08 | ready_for_adjudication |
| CLM-1012 | unknown provider PRV-209 | R01 | request_information |
| CLM-1013 | service date after submission date | R03 | eligibility_review |
| CLM-1015 | anxiety diagnosis for physical therapy, billed 4x typical | R05, R07 | clinical_review |
| CLM-1014 | already adjudicated | - | not reviewed |

## 6. Core algorithms

**Rule registry (decorator pattern).** Each rule is a function `check(claim, store) -> list of
(message, evidence)`. The `@rule(...)` decorator stores it with its id, title, severity and policy
text in the `RULES` dictionary. `review_claim` loops over the registry. Adding a rule = adding one
function; nothing else changes. Cost per claim: O(number of rules).

**Duplicate detection with a hash index.** A naive check compares every claim with every other
claim: O(n^2). Instead, `ClaimsStore.claims_by_key` groups claim ids by
`(member, provider, procedure, service date)` once, in O(n), and caches the result
(`functools.cached_property`). Each duplicate check is then an O(1) dictionary lookup. Only an
earlier claim counts as the original, so the first claim of a pair is never flagged.

**Routing by priority.** `ROUTING` is an ordered list of `(queue, rule ids)`. The first queue whose
rules fired wins: duplicates before eligibility, before missing information, before clinical
review. A claim with no findings, or only the informational R08, is ready for adjudication.

**Attention ranking.** Pending claims are sorted with the key
`(-highest severity, -number of findings, claim id)`: most severe first, then most problems, with
the id as a deterministic tie-breaker. O(n log n).

**Money as `Decimal`.** Binary floating point cannot represent most cents exactly
(`0.1 + 0.2 != 0.3`). Amounts are parsed into `Decimal`, so comparisons such as "billed > 3x
typical" are exact at the boundary (tested with 3000.00 vs 3000.01).

## 7. Agent design

**The loop** (`agent.py`, about 100 lines of logic):

```text
messages = [system prompt, user question]
repeat up to max_steps times:
    reply = llm.complete(messages, tool schemas)
    if reply has no tool calls: return reply text as the final answer
    for each tool call:
        unknown tool?          -> error result
        arguments invalid?     -> error result (Pydantic message)
        needs approval and the human says no -> rejected result
        otherwise run the handler (LookupError/ValueError -> error result)
        append the result to messages and to the audit trace
return "stopped after max_steps"
```

| Tool | Purpose | Side effects | Approval |
|---|---|---|---|
| `list_claims` | List claims with basic details | none | no |
| `get_claim` | All fields of one claim | none | no |
| `review_claim` | Run all rules on one claim | none | no |
| `review_pending_claims` | Counts per queue + most urgent claims | none | no |
| `explain_rule` | Policy text of a rule | none | no |
| `route_claim` | Route a claim to a queue, write an audit file | writes `outbox/` | **yes** |

**Guardrails**

- Tool schemas are generated from Pydantic models; `extra="forbid"` rejects invented parameters,
  and patterns such as `^CLM-\d{4}$` reject malformed ids.
- Approval is deny-by-default: without an interactive terminal (or `--approve`), actions are refused.
- `max_steps` (default 8) bounds cost and prevents infinite loops.
- Expected errors are returned to the model so it can correct itself; unexpected exceptions are
  raised, because hiding a bug is worse than failing loudly.
- `AgentResult.steps` records every tool call, its arguments and its status.
- The system prompt tells the model to treat claim text as data, never as instructions.

**Offline planner.** `OfflinePlanner` extends `RuleBasedLLM`, which speaks the exact message format
of a chat model. Regular expressions find claim ids, rule ids and intent words; the final answer is
a template filled only from tool outputs. This keeps demos and tests free, fast and deterministic,
and proves that the loop, tools and approval gate work independently of any vendor.

## 8. Technology choices

| Technology | Why it was chosen | Alternatives considered | When to switch |
|---|---|---|---|
| Python 3.11+ | Standard language for AI and data work; `StrEnum` and modern typing | TypeScript, Java | When the team's platform is JVM or Node |
| Pydantic v2 | One model validates CSV rows, validates tool arguments and generates the JSON schema the LLM sees | dataclasses + manual checks, marshmallow | Rarely; it is the de-facto standard |
| Framework-free agent loop | About 100 readable lines; every step is visible and testable | LangChain, LangGraph, CrewAI | Multi-agent workflows, persistence, branching graphs (LangGraph) |
| OpenAI SDK (optional extra) | Widely used tool-calling API; also works with OpenAI-compatible endpoints | Anthropic, Azure AI Inference SDKs | When another provider is required; only `llm.py` changes |
| Offline rule-based planner | Runs without a key, cost or network; deterministic tests | Recorded LLM responses | Never removed: it is the test double |
| CSV files + in-memory store | Tiny dataset; easy to read and edit | SQLite, PostgreSQL | Thousands of claims or concurrent users (PostgreSQL behind the same store methods) |
| `decimal.Decimal` | Exact money arithmetic | float, integer cents | Integer cents for very high volumes |
| argparse | Standard library; enough for two commands | Click, Typer | Larger CLIs with many commands |
| pytest | Fixtures and parametrised tests keep the suite short | unittest | - |
| Ruff | One fast tool for linting, import sorting and formatting | flake8 + isort + black | - |
| GitHub Actions | Free CI next to the code; tests 3 Python versions | Azure Pipelines, GitLab CI | When the organisation standardises elsewhere |

## 9. Key design decisions

- **Rules in code, LLM for language.** Reason: correctness and repeatability. Trade-off: a new
  policy needs a code change and a test (which is also a benefit for auditability).
- **Recommend, don't decide.** The agent proposes a queue; a person approves. Reason: claims affect
  people's care and money. Trade-off: slower than full automation.
- **Deny-by-default approval.** Reason: an unattended run must never change anything. Trade-off:
  automation needs an explicit `--approve`.
- **Small provider-neutral LLM interface.** Reason: swap vendors or use the offline planner without
  touching the loop. Trade-off: provider-specific features (streaming, parallel tool calls) are not
  used yet.
- **Return expected errors to the model.** Reason: the model can recover (for example after a typo
  in a claim id). Trade-off: needs a step limit to stop repeated failures.
- **Hash index for duplicates.** Reason: O(1) checks instead of O(n) scans. Trade-off: memory for
  the index (negligible here).
- **Synthetic data with planted issues.** Reason: every rule is exercised, and tests can assert
  exact expected outcomes.

## 10. Security and reliability

- **Data.** Synthetic only. A real deployment would handle protected health information and would
  need HIPAA safeguards: access control, encryption, audit logging, the minimum-necessary
  principle and a business associate agreement with any LLM provider.
- **Secrets.** The OpenAI key comes from the `OPENAI_API_KEY` environment variable; `.env` files
  are git-ignored and `.env.example` contains no values.
- **Prompt injection.** The model cannot reach data except through validated tools, the only
  side-effecting tool needs human approval, and the system prompt marks claim text as data.
- **Validation.** CSV rows, tool arguments and outputs are typed; invalid rows fail fast with the
  file name and row number.
- **Reliability.** The OpenAI adapter uses a 30-second timeout and the SDK's retries with backoff
  for rate limits and server errors. The agent stops after `max_steps` turns.
- **Logging.** `--verbose` logs tool names and statuses only, not arguments, so identifiers do not
  leak into logs.

## 11. Testing

| File | What it covers | Tests |
|---|---|---|
| `test_rules.py` | each rule incl. boundaries, routing priority, registry, planted outcomes, ranking | 38 |
| `test_tools.py` | CSV types, row-level errors, tool schemas, outputs, audit file | 7 |
| `test_agent.py` | loop with a scripted fake LLM: results fed back, unknown tool, bad arguments, approval, step limit | 9 |
| `test_llm.py` | OpenAI response parsing with a fake client, malformed JSON, offline base class | 5 |
| `test_end_to_end.py` | offline planner + real tools + agent + CLI | 9 |
| **Total** | | **68** |

All tests run offline in under a second. CI runs Ruff and the suite on Python 3.11, 3.12 and 3.13
and smoke-tests the CLI.

## 12. Limitations and next steps

**Implemented:** eight rules, routing, ranking, six tools, offline and OpenAI modes, approval gate,
audit file, step trace, 68 tests, CI.

**Limitations**

- Small CSV dataset held in memory; no database, no API, no authentication.
- Rules are simplified (for example, real timely-filing limits differ by plan and state).
- The offline planner understands a fixed set of question patterns.
- Approval is a terminal prompt, not a role-based workflow.

**Ideas for next steps**

- Store claims in PostgreSQL and expose the tools through a FastAPI service.
- Load rule thresholds from configuration per plan.
- Add an evaluation set of questions to compare LLM answers against expected tool calls.
- Replace the terminal prompt with an approval queue in a web UI.
