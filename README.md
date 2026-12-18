# Enterprise Cost-of-Supply-Chain (CSC) AI Workflow — Reference Implementation

> **Note on Confidentiality:** This repository is an **anonymized, synthetic reference implementation** created to demonstrate the system architecture, engineering trade-offs, and production guardrails I designed and led for an enterprise Cost-of-Supply-Chain (CSC) AI & Simulation platform. All original production code, enterprise ERP integrations, and proprietary data remain confidential under employer NDA.

---

## Business Problem & Ownership

Global manufacturing organizations manage tens of thousands of raw materials across dozens of plants. Identical or near-identical materials are often sourced at significantly different unit prices across regions, while fragmented spreadsheets make it difficult to pinpoint high-cost drivers or simulate the financial impact of price reductions.

I architected and led the end-to-end engineering of a centralized **4-step Cost-of-Supply-Chain AI & Simulation workflow** (governing a €1.8B+ COGS scope in production):
1. **Pinpoint Costs** — Hierarchical drill-down (`Plant → Business Unit → Product Line → Family → Finished Good → Raw Material`) and variance waterfall analysis.
2. **Track Performance** — Action tracking across a 10-stage savings funnel (`Draft → Finished`) with delayed-action risk alerts.
3. **AI Recommendations** — Cross-plant material benchmarking that surfaces lower-cost sourcing opportunities with material match %, confidence scores, and human-in-the-loop feedback (`Add for Review`, `Not Applicable`, `Incorrect Recommendation`).
4. **What-If Simulator** — Interactive price-reduction simulation rolling up savings from Raw Material → Finished Good → Plant → Business Unit.

---

## Reference Architecture

```mermaid
flowchart LR
    User[Web Client / UI] -->|1. Submit Job + Auth Context| API1[POST /jobs/recommendations]
    API1 -->|2. Validate RBAC & Enqueue| Q[(Async Job Queue)]
    API1 -->|3. Return job_id immediately| User

    Q -->|4. Dequeue| Worker[AI Worker Pool]
    Worker -->|5. Fetch Raw Material/BOM Data| RawDB[(ERP / Material Data)]
    Worker -->|6. Cleanse & Normalize| Clean[Data Cleansing & Guardrails]
    Clean -->|7. Cross-Plant Match & Score| Rec[Recommendation Engine]
    Rec -->|8. Store Result| Store[(Job Result Store)]

    User -->|9. Poll Status & Result| API2[GET /jobs/:job_id]
    API2 --> Store
```

---

## Production Failures Turned into Permanent Guardrails

### 1. Dirty Raw Data Causing Wrong AI Recommendations
- **Failure:** In production, raw ERP material masters contained inconsistent material codes, currency/unit mismatches, zero/negative prices, and duplicate records. Feeding this directly into the AI engine produced false-positive savings recommendations.
- **Permanent Guardrail (`src/cleansing.py` & `src/recommender.py`):**
  - Built a deterministic **data cleansing & normalization pipeline** prior to inference (trimming/canonicalizing material codes, currency conversion to EUR, outlier/zero-price filtering, deduplication).
  - Enforced **post-inference sanity guardrails** (minimum material match threshold, positive savings check, upper-bound anomaly cap) plus a **human-in-the-loop feedback loop** (`Incorrect Recommendation` / `Not Applicable`) to suppress bad suggestions.

### 2. Synchronous AI Processing Timeouts
- **Failure:** Running cross-plant AI matching across large plant datasets inside a single synchronous HTTP request caused gateway timeouts and blocked the application UI.
- **Permanent Guardrail (`src/job_queue.py` & `src/api.py`):**
  - Optimized the inference/matching pass and decoupled execution into an **asynchronous queue-based job architecture**:
    - `POST /jobs/recommendations` enqueues the task and immediately returns a `job_id` (`202 Accepted`).
    - `GET /jobs/{job_id}` allows the client to poll job status (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`) and retrieve structured results once ready.

### 3. Cross-Plant Data Leakage Risk
- **Permanent Guardrail (`src/permissions.py`):** Enforced strict **Plant/Entity RBAC** at both the API submission layer and the data-query layer so users can only inspect targets and submit feedback for authorized plants.

---

## Project Structure

```text
csc-ai-workflow-reference/
├── src/
│   ├── __init__.py
│   ├── cleansing.py      # Raw ERP data cleansing & currency normalization
│   ├── permissions.py    # Plant-level RBAC enforcement
│   ├── recommender.py    # Cross-plant AI matching & deterministic guardrails
│   ├── job_queue.py      # Async queue-based job orchestrator (submit + poll)
│   ├── simulator.py      # Multi-level what-if COGS/CSC roll-up engine
│   └── api.py            # Zero-dependency REST API server
├── tests/
│   └── test_workflow.py  # Unit & integration tests
├── evals/
│   └── run_evals.py      # Quality, guardrail, permission, and latency evals
└── README.md
```

---

## Quick Start (Python 3.10+, Zero External Dependencies)

### Run Unit & Integration Tests
```bash
python -m unittest discover -s tests -v
```

### Run Automated Evaluations
```bash
python -m evals.run_evals
```

### Start the Local API & Web Dashboard
```bash
python -m src.api
```
Then open `http://127.0.0.1:8000` in your browser for the interactive anonymized dashboard (Pinpoint Costs, Async AI Job Recommendations, Human-in-the-Loop Feedback, and What-If Simulator).

Example async job flow:
```bash
# 1. Submit recommendation job (returns job_id immediately)
curl -X POST http://127.0.0.1:8000/jobs/recommendations \
  -H "Content-Type: application/json" \
  -H "X-User-Id: analyst_sg_01" \
  -d '{"target_plant": "PLANT_A", "min_confidence": 0.75}'

# 2. Poll job status & results
curl http://127.0.0.1:8000/jobs/<job_id> -H "X-User-Id: analyst_sg_01"
```
