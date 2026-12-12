# Business Problem - Healthcare Insurance Claims Review AI Agent

Author: Arya Gupta

> Note: synthetic-data portfolio project; it describes a general industry problem, not a specific company.

## 1. The problem in one paragraph

When a doctor's office or clinic sends a claim to a health insurer, someone has to check it
before it is paid. This check happens before **adjudication** (the formal step where the insurer
decides what it will pay). Many of the checks are routine: is the member covered on that date,
was the claim sent on time, is a required prior authorization present, has the same service
already been billed, is the amount unusually high? Claims analysts do these checks by hand, one
claim at a time, across several systems. The work is repetitive, easy to get slightly wrong and
hard to prioritise, so urgent problems can sit in a queue next to claims that are already clean.

## 2. Who is affected

| Role | What they need | Pain today |
|---|---|---|
| Claims analyst | To know quickly what is wrong with a claim and why | Repeats the same lookups for every claim; findings live in notes, not in a consistent format |
| Operations lead | To see the backlog, which claims are most urgent and which queue each one belongs to | Has no simple ranked view; queue assignment depends on who looked at the claim |
| Specialist reviewers (eligibility, clinical, pricing) | To receive only the claims that really need their skills | Receive claims that were routed by habit, or that still miss basic information |
| Members and providers | Correct, timely payment | Delays and rework when a problem is found late |

## 3. How the work is done today

A typical manual pre-review looks like this:

1. Open the next claim in the work list (often in arrival order, not by urgency).
2. Look up the member in the eligibility system and compare the coverage dates with the service date.
3. Count the days between the service date and the submission date to check timely filing.
4. Check the fee schedule: does this procedure need prior authorization, and is the number present?
5. Check that the diagnosis makes sense for the procedure.
6. Search earlier claims for the same member, provider, procedure and date (possible duplicate).
7. Compare the billed amount with the typical amount for the procedure.
8. Decide which queue the claim should go to, and write a note.

Why this is slow, inconsistent or risky:

- **Slow.** Each step is a separate lookup; the duplicate search in step 6 gets harder as the
  number of claims grows.
- **Inconsistent.** Two analysts can route the same claim to different queues, because the order
  of priorities (for example "duplicates before missing information") is not written down in one
  place.
- **Risky.** A missed duplicate or a missed eligibility gap can lead to an improper payment that
  must be recovered later. A missed timely-filing problem creates rework.
- **Hard to audit.** The reason for a routing decision is often a free-text note.

## 4. Why it matters

The impact is described qualitatively; this project does not measure it.

- **Money.** Catching duplicates, coverage gaps and unusual amounts before payment avoids paying
  claims that should not be paid and the cost of recovering that money afterwards.
- **Risk and compliance.** Insurers must apply their policies consistently and be able to explain
  each decision. A written rule with evidence is easier to defend than an undocumented judgement.
- **Member and provider experience.** Claims with real problems reach the right specialist
  sooner; clean claims are not held up behind them.
- **Staff time.** Analysts spend less time on repetitive lookups and more time on the cases that
  need human judgement.

## 5. What this project does

| Pain point | How the agent helps | Where in the code |
|---|---|---|
| Repeated manual checks | Eight deterministic rules (R01-R08) run on every claim | `src/claims_agent/rules.py` - `@rule` functions, `review_claim` |
| Findings are free text | Each finding has a rule id, severity, message and evidence fields | `src/claims_agent/models.py` - `Finding`, `ClaimReview` |
| Slow duplicate search | A dictionary groups claims by member, provider, procedure and date | `src/claims_agent/data.py` - `ClaimsStore.claims_by_key`; rule `R06` |
| Inconsistent routing | One ordered routing policy picks the queue | `src/claims_agent/rules.py` - `ROUTING`, `recommend_queue` |
| No urgency view | Pending claims are ranked by severity, then number of findings | `src/claims_agent/rules.py` - `attention_order`, `review_pending`; tool `review_pending_claims` |
| Questions need system knowledge | Analysts ask in plain English; the agent calls tools | `src/claims_agent/agent.py` - `Agent.run`; `src/claims_agent/tools.py` - `build_tools` |
| Actions without oversight | Routing runs only after a human approves and writes an audit file | tool `route_claim` in `src/claims_agent/tools.py`; approval gate in `Agent._execute` |
| Bad input data | Every CSV row is validated; errors name the file and row | `src/claims_agent/data.py` - `read_csv` |

## 6. A day in the life

A claims analyst starts the morning by asking the agent about the backlog:

```text
Question: Which pending claims need attention?
  step 1: review_pending_claims({"limit": 5}) -> ok

Reviewed 14 pending claims (ready_for_adjudication: 5, request_information: 4, eligibility_review: 3, duplicate_review: 1, clinical_review: 1).
Most urgent:
  - CLM-1003 [high] -> duplicate_review (rules R06)
  - CLM-1005 [high] -> eligibility_review (rules R02)
  ...
```

The analyst sees that five of the fourteen claims look ready and that CLM-1003 is a possible duplicate.
Next the analyst looks at a claim the operations lead asked about and asks the agent to route it:

```text
Question: Review claim CLM-1004 and route it to the right queue.
  step 1: review_claim({"claim_id": "CLM-1004"}) -> ok
  step 2: route_claim({"claim_id": "CLM-1004", "queue": "request_information", ...}) -> rejected

CLM-1004: 3 finding(s); recommended queue: request_information.
  - [MEDIUM] R04 Prior authorization: PRC-210 (MRI of the knee) requires prior authorization, ...
  - [MEDIUM] R05 Diagnosis supports procedure: Diagnosis J45.909 is not in the accepted groups (M, S) ...
  - [MEDIUM] R07 Billed amount outlier: Billed $4800.00 is 4.0x the typical $1200.00 for PRC-210.
  Routing was NOT done: it needs human approval.
```

The routing step was rejected because nobody approved it (this is the demo run with no
approval). In an interactive terminal the analyst would see `Approve? [y/N]`; if the analyst types `y`, the
agent writes `outbox/route-CLM-1004.json`. Finally the analyst checks a rule:

```text
R06 - Duplicate claim (high): The same member, provider, procedure and service date must not be billed twice.
```

## 7. Why an AI agent

The project splits the work on purpose:

| Deterministic code does | The LLM (or offline planner) does |
|---|---|
| Load and validate data | Understand the question |
| Run rules R01-R08 and produce evidence | Choose which tools to call, in which order |
| Pick the recommended queue and rank claims | Turn tool results into a short answer |
| Write the routing audit file after approval | Nothing that changes data on its own |

- **Why not only a script?** A script answers one fixed question. Analysts ask many different
  questions ("this claim", "these two claims", "the backlog", "what does R04 mean?"). The agent
  picks the right tools for each one, while the rules stay the same.
- **Why not only a dashboard?** A dashboard shows numbers but does not explain a single claim in
  words or take an action. The agent explains every finding with evidence and can route a claim.
- **Human approval.** `route_claim` is the only tool that changes anything, and it runs only after
  a person approves. The agent recommends; people decide.

## 8. How success would be measured

These KPIs (key performance indicators) are what a real deployment would track. **None of them
is measured in this project**, which uses 15 synthetic claims.

- Average time from claim arrival to the first pre-review decision.
- Share of claims routed to a queue where the specialist agreed with the routing.
- Number of duplicates and eligibility problems caught before payment.
- How often analysts accept the recommended queue versus choosing another one (the audit file
  stores both `queue` and `recommended_queue`).
- Rework rate: claims that come back because a check was missed.

## 9. Scope, assumptions and limitations

- **Synthetic data only:** 8 members, 7 providers, 6 procedures and 15 claims in `data/`.
  Procedure codes (`PRC-...`) are invented because real CPT codes are licensed; diagnosis codes
  follow the public ICD-10-CM format.
- **Pre-review only.** The agent does not decide payment, medical necessity or benefits.
- **Simplified rules.** For example, timely filing uses one fixed limit of 180 days and the
  outlier rule uses one fixed multiple (3x the typical amount); real limits vary by plan.
- **Small scale.** Data is read from CSV files into memory; there is no database, API or login.
- **Approval is a terminal prompt**, not a role-based workflow.
- **The offline planner** understands a fixed set of question patterns (claim ids, rule ids and
  words such as "pending" or "route").

## 10. Next steps for the business

Ideas only - **not implemented**:

- Pilot with a small team on historical, de-identified claims and compare its routing with what
  analysts actually did.
- Make thresholds (filing limit, outlier multiple) configurable per plan.
- Replace the terminal prompt with an approval queue that records who approved each action.
- Add rules that analysts ask for most often, each with its own tests.
- Track the KPIs in section 8 from the routing audit files.
