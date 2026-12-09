"""Typed data contracts for CausalLens scenarios, root causes, and telemetry."""

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass(frozen=True)
class RootCauseCandidate:
    """Ranked root cause hypothesis with explainability metadata."""

    rank: int
    service: str
    fault_type: str
    confidence: float
    explanation: str
    evidence_signals: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class ServiceHealth:
    """Snapshot of a microservice's health during an incident."""

    service: str
    status: str  # e.g., "Healthy", "Degraded", "Critical"
    latency_p95_ms: float
    error_rate_pct: float
    cpu_pct: float
    upstream_dependencies: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class TelemetryPoint:
    """Single time-series observation for a service."""

    timestamp: str
    service: str
    latency_ms: float
    error_rate_pct: float


@dataclass(frozen=True)
class IncidentSummary:
    """High-level summary of a simulated microservice failure incident."""

    scenario_id: str
    title: str
    severity: str
    affected_endpoint: str
    impacted_services_count: int
    mean_detection_time_sec: int
    top_root_cause: str
    top_confidence: float
    description: str


@dataclass(frozen=True)
class ScenarioBundle:
    """Complete data payload required by the dashboard for one scenario."""

    incident: IncidentSummary
    root_causes: List[RootCauseCandidate]
    services: List[ServiceHealth]
    telemetry: List[TelemetryPoint]


@dataclass(frozen=True)
class ObservedEvidence:
    """Factual telemetry, log, or topology observation collected during an incident."""

    evidence_id: str
    service: str
    signal_type: str  # e.g., "Metric", "Log", "Trace", "Topology"
    timestamp: str
    observation: str
    value_summary: str


@dataclass(frozen=True)
class EvidenceGap:
    """Contradictory observation or missing signal affecting certainty."""

    gap_id: str
    kind: str  # "Contradictory" or "Missing"
    service: str
    description: str
    impact_on_confidence: str


@dataclass(frozen=True)
class PropagationPath:
    """Ordered failure propagation chain starting from the first failing service."""

    path: List[str]
    mechanism: str


@dataclass(frozen=True)
class InvestigationHypothesis:
    """AI-style causal hypothesis separated from observed evidence."""

    hypothesis_id: str
    rank: int
    suspected_service: str
    fault_type: str
    confidence: float
    hypothesis_statement: str
    supporting_evidence_ids: List[str] = field(default_factory=list)
    contradictory_evidence_ids: List[str] = field(default_factory=list)
    is_simulated: bool = True


@dataclass(frozen=True)
class InvestigationReport:
    """Complete, JSON-serializable root cause investigation payload."""

    scenario_id: str
    incident: IncidentSummary
    first_failing_service: str
    likely_root_cause: str
    confidence_score: float
    investigation_summary: str
    propagation_paths: List[PropagationPath]
    observed_evidence: List[ObservedEvidence]
    hypotheses: List[InvestigationHypothesis]
    evidence_gaps: List[EvidenceGap]
    is_simulated_data: bool = True
    generation_mode: str = "simulated_deterministic_no_llm"
    recovery_recommendations: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class BlastRadiusImpactItem:
    """Explanation of why a downstream service is affected by an incident."""

    service: str
    impact_type: str  # "Direct Impact" or "Indirect Impact"
    hop_distance: int
    health_status: str
    latency_p95_ms: float
    error_rate_pct: float
    dependency_paths: List[List[str]] = field(default_factory=list)
    reason: str = ""


@dataclass(frozen=True)
class BlastRadiusReport:
    """Complete, JSON-serializable blast radius analysis payload."""

    scenario_id: str
    incident: IncidentSummary
    initial_failing_service: str | None
    direct_affected_services: List[str]
    indirect_affected_services: List[str]
    total_affected_count: int
    unaffected_services: List[str]
    impact_items: List[BlastRadiusImpactItem]
    has_downstream_impact: bool
    is_simulated_data: bool = True


@dataclass(frozen=True)
class DependencyGraphNode:
    """JSON-serializable microservice node in the dependency graph."""

    service: str
    status: str
    health_color: str
    latency_p95_ms: float
    error_rate_pct: float
    cpu_pct: float
    role: str
    impact_tier: str
    hop_distance: int | None
    is_initial_failure: bool
    is_downstream_affected: bool
    in_degree: int
    out_degree: int
    depends_on: List[str] = field(default_factory=list)
    called_by: List[str] = field(default_factory=list)
    root_cause_rank: int | None = None
    root_cause_confidence: float | None = None
    fault_type: str | None = None


@dataclass(frozen=True)
class DependencyGraphEdge:
    """JSON-serializable directed edge (caller -> dependency)."""

    source: str
    target: str
    relationship: str = "depends_on"
    is_impact_path: bool = False
    observed_calls: int | None = None
    failed_calls: int | None = None


@dataclass(frozen=True)
class DependencyGraphReport:
    """Complete JSON-serializable NetworkX dependency graph and impact payload."""

    scenario_id: str
    incident: IncidentSummary
    total_services: int
    total_dependencies: int
    initial_failing_service: str | None
    direct_affected_services: List[str]
    indirect_affected_services: List[str]
    unaffected_services: List[str]
    blast_radius_pct: float
    nodes: List[DependencyGraphNode]
    edges: List[DependencyGraphEdge]
    schema_version: str = "1.0"
    is_simulated_data: bool = True


@dataclass(frozen=True)
class RecoveryRecommendation:
    """Advisory, simulated recovery suggestion grounded in RCA and blast radius."""

    recommendation_id: str
    title: str
    action_type: str  # e.g., "Dependency Recovery", "Traffic Isolation", "Rollback", "Restart", "Scaling"
    priority: str  # e.g., "High", "Medium", "Low"
    confidence: float
    explanation: str
    suggested_action: str
    expected_benefit: str
    risk_and_side_effects: str
    affected_services: List[str] = field(default_factory=list)
    evidence_references: List[str] = field(default_factory=list)
    is_simulated: bool = True


@dataclass(frozen=True)
class RecoveryRecommendationReport:
    """Complete, JSON-serializable advisory recovery recommendations payload."""

    scenario_id: str
    incident: IncidentSummary
    likely_root_cause: str
    initial_failing_service: str | None
    total_affected_services: int
    summary: str
    recommendations: List[RecoveryRecommendation]
    is_simulated_data: bool = True
    advisory_only: bool = True
    generation_mode: str = "simulated_deterministic_no_llm"


@dataclass(frozen=True)
class ApprovalRecord:
    """Simulated human approval decision record for one recovery recommendation."""

    approval_id: str
    scenario_id: str
    recommendation_id: str
    recommendation_title: str
    action_type: str
    suggested_action: str
    priority: str
    status: str  # "Pending", "Approved", or "Rejected"
    reviewer: str | None = None
    reviewed_at: str | None = None
    comments: str = ""
    is_simulated: bool = True
    advisory_only: bool = True


@dataclass(frozen=True)
class ApprovalWorkflowReport:
    """Complete, JSON-serializable approval workflow state for a scenario."""

    scenario_id: str
    incident: IncidentSummary
    records: List[ApprovalRecord]
    pending_count: int
    approved_count: int
    rejected_count: int
    is_simulated_data: bool = True
    advisory_only: bool = True


@dataclass(frozen=True)
class FaultInjectionConfig:
    """Configuration controlling local Payment DB fault injection and load."""

    enabled: bool = False
    scenario_id: str = "order-payment-db-cascade"
    target_service: str = "Payment DB"
    fault_type: str = "row_lock_contention"
    db_lock_wait_ms: float = 520.0
    db_timeout_ms: float = 650.0
    pool_capacity: int = 10
    concurrent_load: int = 12
    max_retries: int = 2
    requests_per_window: int = 20
    fault_start_window: int = 1
    seed: int = 42


@dataclass(frozen=True)
class ServiceLogEntry:
    """Machine-readable structured log line emitted by a simulated service."""

    timestamp: str
    level: str  # "INFO", "WARN", "ERROR"
    service: str
    event: str
    message: str
    request_id: str
    trace_id: str
    scenario_id: str
    status: str  # "OK", "DEGRADED", "TIMEOUT", "ERROR"
    latency_ms: float
    error_details: Dict[str, Any] | None = None


@dataclass(frozen=True)
class SimulatedRequestTrace:
    """Correlated end-to-end request summary spanning multiple simulated services."""

    trace_id: str
    window: str
    entry_service: str
    overall_status: str
    total_latency_ms: float
    service_request_ids: Dict[str, str] = field(default_factory=dict)
    failed_services: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class SimulationRunResult:
    """Complete output of a local microservice simulation run."""

    scenario_id: str
    fault_config: FaultInjectionConfig
    bundle: ScenarioBundle
    logs: List[ServiceLogEntry]
    traces: List[SimulatedRequestTrace]
    generated_at: str
    is_simulated_data: bool = True

