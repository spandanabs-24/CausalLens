# CausalLens

**CausalLens** is an explainable Root Cause Analysis (RCA) dashboard MVP for simulated microservice failures.

## Problem Statement

Modern microservice architectures generate cascading failures where a single degraded dependency (such as a lock-contended database or leaking authentication service) triggers latency spikes and error storms across dozens of upstream callers. Traditional monitoring alerts fire across every impacted service simultaneously, leaving on-call engineers to manually stitch together topology, logs, blast radius, and safe remediation steps under time pressure.

**CausalLens** addresses this by turning simulated microservice incident telemetry into a structured, human-in-the-loop investigation workflow: pinpointing the initial failing component, separating factual evidence from hypotheses, quantifying direct vs. indirect blast radius, proposing advisory recovery actions with explicit side effects, and gating decisions behind an explicit human approval workflow.

## MVP Features & Pages

1. **Incident Overview Homepage (`app.py`)**
   - Displays the selected simulated incident, severity/status, root failure service, affected downstream service count, recovery option count, and live session approval summary.
   - Provides a 5-stage investigation workflow overview, direct navigation links to every analysis page, confidence-filtered RCA candidates, service health snapshot, and telemetry trend charts.
2. **Service Dependency Graph (`pages/1_Service_Dependency_Graph.py`)**
   - Uses NetworkX to model directed service dependencies (`Caller ➔ Dependency`), highlight the initial failing component, distinguish downstream affected vs. healthy services, and inspect per-service metrics.
3. **Root Cause Investigation (`pages/2_Root_Cause_Investigation.py`)**
   - Summarizes the first failing service, likely root cause, confidence score, and failure propagation paths, while clearly separating factual observed evidence (`EV-*`) from simulated hypotheses (`HYP-*`) and contradictory/missing evidence gaps (`GAP-*`).
4. **Blast Radius Analysis (`pages/3_Blast_Radius_Analysis.py`)**
   - Distinguishes root failure, directly affected services (1 hop), indirectly affected services (2+ hops), and unaffected services, with dependency paths explaining why each downstream service is impacted.
5. **Recovery Recommendations (`pages/4_Recovery_Recommendations.py`)**
   - Generates advisory-only recovery suggestions (`Dependency Recovery`, `Traffic Isolation`, `Rollback`, `Restart`, `Scaling`) grounded in the scenario's root cause, evidence, and blast radius, including expected benefits and side effects.
6. **Human Approval Workflow (`pages/5_Human_Approval_Workflow.py`)**
   - Allows reviewers to enter a reviewer identifier and optional comments to record simulated **Approve**, **Reject**, or deliberate **Reset for Re-review** decisions while preventing duplicate or contradictory decisions.

Scenario selection stays synchronized across all pages via `st.session_state["selected_scenario_id"]` with page-scoped widget keys.

## Architecture & Project Structure

CausalLens follows a strict 3-layer separation so backend APIs, causal engines, or LLMs can replace the mock layer without modifying UI code:

- **Models (`causallens/models/`)**: Pure, JSON-serializable frozen dataclasses shared across all layers.
- **Services (`causallens/services/`)**: UI-independent business logic and protocol interfaces (`CausalLensDataProvider`, `InvestigationProvider`, `BlastRadiusProvider`, `RecoveryRecommendationProvider`, `ApprovalWorkflowProvider`) with zero Streamlit imports.
- **UI & Pages (`causallens/ui/`, `app.py`, `pages/`)**: Modular Streamlit presentation components and multipage views.

```text
CausalLens/
├── app.py                              # Incident overview dashboard homepage
├── pages/
│   ├── 1_Service_Dependency_Graph.py   # NetworkX-powered Service Dependency Graph page
│   ├── 2_Root_Cause_Investigation.py   # Root Cause Investigation page
│   ├── 3_Blast_Radius_Analysis.py      # Direct & indirect Blast Radius Analysis page
│   ├── 4_Recovery_Recommendations.py   # Advisory Recovery Recommendations page
│   └── 5_Human_Approval_Workflow.py    # Simulated Human Approval Workflow page
├── causallens/
│   ├── __init__.py
│   ├── models/
│   │   ├── __init__.py
│   │   └── schemas.py                  # JSON-serializable dataclasses across all features
│   ├── services/
│   │   ├── __init__.py
│   │   ├── approval_service.py         # Decoupled simulated human approval workflow service
│   │   ├── blast_radius_service.py     # Direct & indirect downstream blast radius logic
│   │   ├── data_provider.py            # Protocol interface for backend adapters
│   │   ├── dependency_graph.py         # NetworkX graph construction & impact classification
│   │   ├── investigation_service.py      # Decoupled RCA investigation & evidence service
│   │   ├── mock_provider.py            # Deterministic mock microservice failure scenarios
│   │   └── recovery_service.py         # Decoupled advisory recovery recommendation service
│   └── ui/
│       ├── __init__.py
│       ├── approval_view.py            # Human approval summary, cards, and review controls
│       ├── blast_radius_view.py        # Blast radius tiers, graph, & dependency paths UI
│       ├── components.py               # Homepage overview, workflow, navigation, & chart widgets
│       ├── graph_view.py               # Dependency graph figure, legend, and service details UI
│       ├── investigation_view.py       # Investigation summary, evidence, & hypothesis UI
│       ├── recovery_view.py            # Advisory recovery recommendations UI
│       └── sidebar.py                  # Synchronized scenario selector and confidence filter
├── tests/
│   ├── __init__.py
│   ├── test_approval_workflow.py       # Approval service & page UI tests
│   ├── test_blast_radius.py            # Blast radius calculation & page UI tests
│   ├── test_end_to_end_scenarios.py    # Full 6-page scenario & approval isolation tests
│   ├── test_homepage_dashboard.py      # Homepage KPIs, workflow, & cross-page sync tests
│   ├── test_investigation.py           # Investigation service & page UI tests
│   ├── test_recovery.py                # Recovery recommendation & page UI tests
│   └── test_scenario_state.py          # Cross-page scenario state sync tests
├── requirements.txt                    # Python dependencies
├── README.md                           # Project documentation & local setup
└── .gitignore                          # Git ignore rules
```

## Local Setup, Run & Test Commands

1. **Navigate into the project directory:**

   ```bash
   cd CausalLens
   ```

2. **Create and activate a virtual environment** (recommended):

   - **Windows (PowerShell):**
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```
   - **macOS / Linux:**
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```

3. **Install dependencies** (ensure your active environment has all packages from `requirements.txt`):

   ```bash
   pip install -r requirements.txt
   ```

4. **Run the Streamlit dashboard:**

   ```bash
   streamlit run app.py
   ```

5. Open the local URL shown in your terminal (typically `http://localhost:8501`).

6. **Run the automated test suite:**

   ```bash
   python -m unittest discover -s tests -v
   ```

## Backend Simulation & Sample JSON Export (Member 1)

CausalLens includes an executable local microservice simulator (`causallens/services/simulated_services.py` and `causallens/services/simulation_provider.py`) modeling five interacting services (`Order Service`, `Payment Service`, `Payment DB`, `Notification Service`, and `Inventory Service`):

- **Generate sample JSON artifacts (`data/samples/`):**

  ```bash
  python -m causallens.services.simulation_provider --mode all
  ```

  This writes:
  - `data/samples/payment_db_normal.json` (`FaultInjectionConfig(enabled=False)` — all 5 services healthy, `INFO` logs only)
  - `data/samples/payment_db_failure_cascade.json` (`FaultInjectionConfig(enabled=True)` — Payment DB lock contention & connection-pool saturation cascading through `Payment Service`, `Notification Service`, and `Order Service`, while `Inventory Service` remains healthy)

- **Programmatic consumption for Member 2 & Member 3:**
  - Instantiate `SimulatedCausalLensProvider()` (implements `CausalLensDataProvider`) to fetch `ScenarioBundle`, structured `ServiceLogEntry` logs (`get_logs()`), `SimulatedRequestTrace` traces (`get_traces()`), or JSON dicts (`to_json_dict()`).
  - Or load exported JSON via `load_simulation_json(...)` and `scenario_bundle_from_dict(...)`.
  - Toggle normal vs. fault-injected mode using `FaultInjectionConfig(enabled=False)` or `FaultInjectionConfig(enabled=True, ...)` passed to `PaymentDBSimulationRunner.run(config)`.

## 2–3 Minute Hackathon Demo Sequence

1. **Homepage Overview (`app.py`, ~30s):**
   - Select **Payment DB Lock Cascade (Order Flow)** in the sidebar.
   - Highlight the KPI row (`Critical` severity, `Payment DB` root failure, `3` affected downstream services, `3` recovery options, `0/3 Approved`), the 5-stage workflow overview, and telemetry latency/error spikes.
2. **Service Dependency Graph (`1_Service_Dependency_Graph.py`, ~30s):**
   - Point out `Order Service`, `Notification Service`, `Payment Service`, `Payment DB`, and `Inventory Service` rendered via NetworkX.
   - Show `Payment DB` highlighted as `INITIAL FAILURE`, impacted red dependency paths, and `Inventory Service` remaining `HEALTHY`.
3. **Root Cause Investigation (`2_Root_Cause_Investigation.py`, ~30s):**
   - Walk through the propagation chains (`Payment DB ➔ Payment Service ➔ Order Service`) and show how factual observed evidence (`EV-101`, `EV-102`) is strictly separated from simulated hypotheses (`HYP-101`) and evidence gaps (`GAP-101`, `GAP-102`).
4. **Blast Radius Analysis (`3_Blast_Radius_Analysis.py`, ~25s):**
   - Contrast **Direct Impact** (`Payment Service`, 1 hop) vs. **Indirect Impact** (`Notification Service`, `Order Service`, 2 hops) vs. **Unaffected** (`Inventory Service`).
5. **Recovery Recommendations & Human Approval (`4_Recovery_Recommendations.py` → `5_Human_Approval_Workflow.py`, ~35s):**
   - Review the advisory options (`REC-101` Dependency Recovery, `REC-102` Traffic Isolation, `REC-103` Rollback) with benefits and side effects.
   - Enter a reviewer identifier on the **Human Approval Workflow** page, approve `REC-101` with a comment, reject `REC-102`, and return to the Homepage to show the live `1/3 Approved` (`1 Pending, 1 Rejected`) status update—and switch to **Auth Service Memory Pressure** to demonstrate clean scenario isolation.

## Simulation Limitations

- **Mock Telemetry & Topology:** All incidents (`order-payment-db-cascade`, `checkout-latency-cascade`, `auth-memory-leak`), metrics, and service graphs come from `MockCausalLensProvider` rather than live APM, Prometheus, or OpenTelemetry feeds.
- **No External LLM Calls:** Investigation hypotheses and recovery recommendations are generated deterministically (`simulated_deterministic_no_llm`) without calling any external LLM API.
- **Advisory & Session-Only Approval:** Recovery recommendations are suggestions only, and human approvals are stored in `st.session_state` for the active browser session without a persistent database.
- **No Automated Remediation:** Approving a recommendation never triggers infrastructure changes, rollbacks, restarts, or external API calls.

## Planned Future Integration Points

- **Live Telemetry & Topology Ingestion:** Implement `CausalLensDataProvider` in `causallens/services/data_provider.py` backed by OpenTelemetry traces, Prometheus metrics, or a microservice chaos simulator.
- **Causal Inference & LLM Reasoning Backend:** Replace `MockInvestigationService` and `MockRecoveryService` with FastAPI client adapters (or real causal-discovery + LLM synthesis) returning the existing JSON-serializable dataclasses in `causallens/models/schemas.py`.
- **Persistent Approval Audit Store:** Back `ApprovalWorkflowProvider` with a database (e.g., PostgreSQL/SQLite) and RBAC authentication instead of session memory.
- **Gated Remediation Runner (Future Phase):** Connect approved records to an audited, rollback-capable execution engine outside the dashboard UI.
