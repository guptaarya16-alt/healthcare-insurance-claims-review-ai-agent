# Healthcare Insurance Claims Review AI Agent

[![CI](https://github.com/guptaarya16-alt/healthcare-insurance-claims-review-ai-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/guptaarya16-alt/healthcare-insurance-claims-review-ai-agent/actions/workflows/ci.yml)

A small, tool-calling AI agent that **pre-reviews health insurance claims** before adjudication.
It checks each claim against eight deterministic policy rules (eligibility, timely filing, prior
authorization, duplicates, ...), explains every finding with evidence, recommends a work queue and
routes the claim **only after a human approves**.

**Author:** Arya Gupta

> All data is synthetic and for learning and portfolio purposes only. This is not a tool for real
> coverage or payment decisions.

## What it does

Claims analysts spend a lot of time on routine pre-checks before a claim can be paid. This agent
answers questions such as:

- "Which pending claims need attention?"
- "Review claim CLM-1004 and route it to the right queue."
- "What does rule R06 check?"

| Rule | Checks | Severity |
|---|---|---|
| R01 | Required fields; provider and procedure exist | high |
| R02 | Member has coverage on the date of service | high |
| R03 | Claim submitted within 180 days of service | high |
| R04 | Prior authorization present when required | medium |
| R05 | Diagnosis is accepted for the procedure | medium |
| R06 | Same service not billed twice | high |
| R07 | Billed amount not above 3x the typical amount | medium |
| R08 | Out-of-network provider (informational) | low |

## Demo

Output of `claims-agent demo` (offline mode, no API key needed; the routing action is blocked
because nobody approved it):

```text
Question: Which pending claims need attention?
  step 1: review_pending_claims({"limit": 5}) -> ok

Reviewed 14 pending claims (ready_for_adjudication: 5, request_information: 4, eligibility_review: 3, duplicate_review: 1, clinical_review: 1).
Most urgent:
  - CLM-1003 [high] -> duplicate_review (rules R06)
  - CLM-1005 [high] -> eligibility_review (rules R02)
  - CLM-1006 [high] -> eligibility_review (rules R03)
  - CLM-1007 [high] -> request_information (rules R01)
  - CLM-1012 [high] -> request_information (rules R01)


Question: Review claim CLM-1004 and route it to the right queue.
  step 1: review_claim({"claim_id": "CLM-1004"}) -> ok
  step 2: route_claim({"claim_id": "CLM-1004", "queue": "request_information", "note": "Pre-review recommendation (rules fired: R04, R05, R07)."}) -> rejected

CLM-1004: 3 finding(s); recommended queue: request_information.
  - [MEDIUM] R04 Prior authorization: PRC-210 (MRI of the knee) requires prior authorization, but the claim has no authorization number.
  - [MEDIUM] R05 Diagnosis supports procedure: Diagnosis J45.909 is not in the accepted groups (M, S) for PRC-210 (MRI of the knee).
  - [MEDIUM] R07 Billed amount outlier: Billed $4800.00 is 4.0x the typical $1200.00 for PRC-210.
  Routing was NOT done: it needs human approval.
Findings come from deterministic policy rules; an analyst makes the decision.


Question: What does rule R06 check?
  step 1: explain_rule({"rule_id": "R06"}) -> ok

R06 - Duplicate claim (high): The same member, provider, procedure and service date must not be billed twice.
```

## How it works

- **Deterministic rules decide; the LLM only plans and explains.** Every finding comes from plain
  Python functions in `rules.py`, so the same claim always gets the same result.
- **Tools are the only way to touch data.** The agent can call six tools; their arguments are
  validated by Pydantic models before anything runs.
- **Human in the loop.** `route_claim` is the only tool that changes anything. It runs only when a
  person approves it and writes an auditable JSON file to `outbox/`.
- **Two "brains", one loop.** An offline rule-based planner runs without an API key; an OpenAI
  adapter uses a real model. Both plug into the same agent loop.
- **Guardrails.** Unknown tools, invalid arguments and lookup errors go back to the model as errors;
  a step limit stops runaway loops; every tool call is recorded in a trace.

```mermaid
flowchart LR
    Q([Analyst question]) --> A[Agent loop]
    A <--> L{{LLM - offline planner or OpenAI}}
    A --> T[Validated tools]
    T --> R[Policy rules R01-R08]
    R --> S[(Claims data)]
    T --> H{Human approval}
    H -->|yes| O[/outbox JSON/]
```

## Quick start

Requires Python 3.11 or newer.

```powershell
# Windows PowerShell
git clone https://github.com/guptaarya16-alt/healthcare-insurance-claims-review-ai-agent.git
cd healthcare-insurance-claims-review-ai-agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest
claims-agent demo
```

```bash
# macOS / Linux
git clone https://github.com/guptaarya16-alt/healthcare-insurance-claims-review-ai-agent.git
cd healthcare-insurance-claims-review-ai-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
claims-agent demo
```

Ask your own questions. You are prompted before any routing action; `--approve` approves
automatically:

```bash
claims-agent ask "Review claim CLM-1015 and route it"
claims-agent --approve ask "Review claim CLM-1015 and route it"
claims-agent --verbose ask "Which pending claims need attention?"
```

## Use a real LLM (optional)

```bash
pip install -e ".[llm]"
export OPENAI_API_KEY="..."        # PowerShell: $env:OPENAI_API_KEY = "..."
export OPENAI_MODEL="gpt-4.1-mini" # optional
claims-agent --llm openai ask "Which pending claims need attention, and why?"
```

`OPENAI_BASE_URL` can point the client at any OpenAI-compatible endpoint (for example Azure
OpenAI). Keys are read from environment variables only and never stored in the repository.

## Project structure

```text
src/claims_agent/
  models.py    Pydantic records: Member, Provider, Procedure, Claim, Finding, ClaimReview
  data.py      CSV loading with row-level validation; in-memory ClaimsStore
  rules.py     Policy rules R01-R08 (decorator registry), routing and prioritisation
  tools.py     Six agent tools with typed inputs; route_claim needs approval
  planner.py   Offline rule-based planner (works without an API key)
  agent.py     Generic tool-calling loop: validation, approval gate, step limit, trace
  llm.py       LLM protocol, OpenAI adapter, offline base class
  cli.py       claims-agent ask / demo
data/          Synthetic members, providers, procedures and claims (with planted issues)
tests/         68 pytest tests
docs/          Business problem, architecture, tech stack and interview guide
```

## Testing

```bash
pytest --cov=claims_agent
```

68 tests cover every rule (including boundary values), routing priority, CSV validation, the tools,
the agent loop (scripted fake LLM), the OpenAI adapter (fake client), approval handling and
end-to-end questions. GitHub Actions runs Ruff and the tests on Python 3.11, 3.12 and 3.13.

## Documentation

- [Business problem](docs/BUSINESS_PROBLEM.md) - who has the problem, why it matters and how the agent helps
- [Architecture](docs/ARCHITECTURE.md) - design, data model, algorithms and key decisions
- [Tech stack](docs/TECH_STACK.md) - every technology used and why it was chosen
- [Interview questions](docs/INTERVIEW_QUESTIONS.md) - questions, model answers and coding practice for this project

## License

MIT - see [LICENSE](LICENSE).
