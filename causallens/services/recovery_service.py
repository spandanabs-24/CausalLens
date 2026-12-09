"""Reusable Recovery Recommendations service decoupled from Streamlit UI."""

from typing import List, Protocol

from causallens.models.schemas import (
    BlastRadiusReport,
    IncidentSummary,
    InvestigationReport,
    RecoveryRecommendation,
    RecoveryRecommendationReport,
    ScenarioBundle,
)
from causallens.services.blast_radius_service import (
    BlastRadiusProvider,
    BlastRadiusService,
)
from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.investigation_service import (
    InvestigationProvider,
    MockInvestigationService,
)


class RecoveryRecommendationProvider(Protocol):
    """Contract for recovery recommendation engines (UI, FastAPI, or future LLM)."""

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available incident scenarios."""
        ...

    def recommend(self, scenario_id: str) -> RecoveryRecommendationReport:
        """Return advisory recovery recommendations for a scenario."""
        ...


class MockRecoveryService:
    """Deterministic simulated recommendation generator using RCA and blast radius."""

    def __init__(
        self,
        data_provider: CausalLensDataProvider,
        investigation_service: InvestigationProvider | None = None,
        blast_radius_service: BlastRadiusProvider | None = None,
    ) -> None:
        self._data_provider = data_provider
        self._investigation_service: InvestigationProvider = (
            investigation_service or MockInvestigationService(data_provider)
        )
        self._blast_radius_service: BlastRadiusProvider = (
            blast_radius_service or BlastRadiusService(data_provider)
        )

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available scenarios from the underlying data provider."""
        return self._data_provider.list_scenarios()

    def recommend(self, scenario_id: str) -> RecoveryRecommendationReport:
        """Generate simulated advisory recovery recommendations for scenario_id."""
        bundle = self._data_provider.get_scenario_bundle(scenario_id)
        investigation = self._investigation_service.investigate(scenario_id)
        blast_radius = self._blast_radius_service.analyze(scenario_id)
        return self._build_report(bundle, investigation, blast_radius)

    def recommend_bundle(
        self, bundle: ScenarioBundle
    ) -> RecoveryRecommendationReport:
        """Generate recommendations directly from a custom ScenarioBundle."""
        inv_service = MockInvestigationService(self._data_provider)
        investigation = inv_service.investigate_bundle(bundle)
        blast_radius, _ = BlastRadiusService.analyze_bundle(bundle)
        return self._build_report(bundle, investigation, blast_radius)

    def _build_report(
        self,
        bundle: ScenarioBundle,
        investigation: InvestigationReport,
        blast_radius: BlastRadiusReport,
    ) -> RecoveryRecommendationReport:
        """Construct a RecoveryRecommendationReport from RCA and blast radius outputs."""
        recommendations = self._build_scenario_recommendations(
            bundle=bundle,
            investigation=investigation,
            blast_radius=blast_radius,
        )

        action_types = ", ".join(rec.action_type for rec in recommendations)
        summary = (
            f"Generated {len(recommendations)} simulated advisory recovery option(s) "
            f"({action_types}) for '{bundle.incident.title}', targeting root cause "
            f"'{investigation.likely_root_cause}' and {blast_radius.total_affected_count} "
            f"affected downstream service(s). All recommendations are suggestions only and "
            "require human review before any manual action."
        )

        return RecoveryRecommendationReport(
            scenario_id=bundle.incident.scenario_id,
            incident=bundle.incident,
            likely_root_cause=investigation.likely_root_cause,
            initial_failing_service=blast_radius.initial_failing_service,
            total_affected_services=blast_radius.total_affected_count,
            summary=summary,
            recommendations=recommendations,
            is_simulated_data=True,
            advisory_only=True,
            generation_mode="simulated_deterministic_no_llm",
        )

    def _build_scenario_recommendations(
        self,
        bundle: ScenarioBundle,
        investigation: InvestigationReport,
        blast_radius: BlastRadiusReport,
    ) -> List[RecoveryRecommendation]:
        """Select scenario-grounded recommendations backed by evidence and impact."""
        scenario_id = bundle.incident.scenario_id

        if scenario_id == "order-payment-db-cascade":
            return [
                RecoveryRecommendation(
                    recommendation_id="REC-101",
                    title="Resolve Payment DB Lock Contention & Recycle Saturated Pool",
                    action_type="Dependency Recovery",
                    priority="High",
                    confidence=0.91,
                    explanation=(
                        "Payment DB row-lock wait surged 15x (>900ms) with 98% connection "
                        "pool saturation prior to downstream latency breaches, making DB "
                        "lock relief the highest-leverage recovery step."
                    ),
                    suggested_action=(
                        "Identify and terminate long-running blocking write transactions on "
                        "Payment DB, then perform a controlled drain/recycle of stalled "
                        "connection pool sessions."
                    ),
                    expected_benefit=(
                        "Restores Payment DB query latency toward baseline (~22ms p95) and "
                        "clears downstream blocking across Payment Service, Notification Service, "
                        "and Order Service."
                    ),
                    risk_and_side_effects=(
                        "Aborts in-flight write transactions held by blocking sessions, "
                        "which may trigger idempotent payment retries from callers."
                    ),
                    affected_services=[
                        "Payment DB",
                        "Payment Service",
                        "Notification Service",
                        "Order Service",
                    ],
                    evidence_references=["EV-101", "EV-102", "HYP-101"],
                    is_simulated=True,
                ),
                RecoveryRecommendation(
                    recommendation_id="REC-102",
                    title="Enable Circuit Breaker & Retry Cap on Payment Service",
                    action_type="Traffic Isolation",
                    priority="High",
                    confidence=0.84,
                    explanation=(
                        "Payment Service retry amplification (+290%) is compounding DB "
                        "contention and holding Order Service and Notification Service threads "
                        "while Inventory Service remains healthy."
                    ),
                    suggested_action=(
                        "Apply a circuit breaker with bounded exponential backoff on "
                        "Payment Service calls to Payment DB, and fail-fast non-blocking "
                        "payment verification lookups in Notification Service."
                    ),
                    expected_benefit=(
                        "Prevents thread-pool exhaustion in Order Service and Notification "
                        "Service and reduces queued write pressure on Payment DB."
                    ),
                    risk_and_side_effects=(
                        "Temporarily returns fast-fail 503 responses for new payments and "
                        "delays receipt notifications until Payment DB recovers."
                    ),
                    affected_services=[
                        "Payment Service",
                        "Notification Service",
                        "Order Service",
                    ],
                    evidence_references=["EV-103", "EV-104", "EV-105", "HYP-102"],
                    is_simulated=True,
                ),
                RecoveryRecommendation(
                    recommendation_id="REC-103",
                    title="Review & Roll Back Recent Lock-Scope or Retry Config Change",
                    action_type="Rollback",
                    priority="Medium",
                    confidence=0.72,
                    explanation=(
                        "Although full blocking SQL text is missing from sampled traces, "
                        "sudden lock contention onset at 09:05 often correlates with a recent "
                        "transaction-scope or retry-policy change."
                    ),
                    suggested_action=(
                        "Compare deployments prior to 09:05 across Payment DB migrations "
                        "and Payment Service config, and roll back any unindexed batch "
                        "update or aggressive retry setting."
                    ),
                    expected_benefit=(
                        "Eliminates the underlying trigger so lock contention does not recur "
                        "after transient connections clear."
                    ),
                    risk_and_side_effects=(
                        "Reverts recently shipped payment configuration or query updates "
                        "until a fixed patch can be verified."
                    ),
                    affected_services=["Payment DB", "Payment Service"],
                    evidence_references=["EV-101", "EV-103", "HYP-101", "HYP-102"],
                    is_simulated=True,
                ),
            ]

        if scenario_id == "checkout-latency-cascade":
            return [
                RecoveryRecommendation(
                    recommendation_id="REC-201",
                    title="Clear Blocking Write Locks on payment-db",
                    action_type="Dependency Recovery",
                    priority="High",
                    confidence=0.90,
                    explanation=(
                        "payment-db lock wait time increased 14x (850ms+) 12s ahead of "
                        "api-gateway SLA breaches, driving the cascade across payment-service, "
                        "checkout-service, and api-gateway."
                    ),
                    suggested_action=(
                        "Inspect active lock holders in payment-db, terminate blocking "
                        "transactions, and temporarily throttle high-contention batch writes."
                    ),
                    expected_benefit=(
                        "Relieves the primary bottleneck at payment-db and restores upstream "
                        "checkout latency."
                    ),
                    risk_and_side_effects=(
                        "Rolled-back transactions require caller retry or reconciliation; "
                        "brief write-throughput reduction during throttling."
                    ),
                    affected_services=[
                        "payment-db",
                        "payment-service",
                        "checkout-service",
                        "api-gateway",
                    ],
                    evidence_references=["EV-201", "EV-204", "HYP-201"],
                    is_simulated=True,
                ),
                RecoveryRecommendation(
                    recommendation_id="REC-202",
                    title="Isolate Retry Storm in payment-service",
                    action_type="Traffic Isolation",
                    priority="High",
                    confidence=0.82,
                    explanation=(
                        "payment-service retry rate jumped +320% with 19.5% error rate, "
                        "saturating checkout-service workers while inventory-service remained healthy."
                    ),
                    suggested_action=(
                        "Activate circuit breaking and cap per-request retries in "
                        "payment-service with strict downstream timeouts."
                    ),
                    expected_benefit=(
                        "Stops retry amplification against payment-db and frees blocked "
                        "checkout-service threads."
                    ),
                    risk_and_side_effects=(
                        "Increases immediate checkout failure visibility until payment-db "
                        "stabilizes."
                    ),
                    affected_services=[
                        "payment-service",
                        "checkout-service",
                        "api-gateway",
                    ],
                    evidence_references=["EV-202", "EV-203", "HYP-202"],
                    is_simulated=True,
                ),
                RecoveryRecommendation(
                    recommendation_id="REC-203",
                    title="Scale payment-service Workers Post-DB Recovery",
                    action_type="Scaling",
                    priority="Medium",
                    confidence=0.65,
                    explanation=(
                        "Active thread pools reached 96% saturation in payment-service; "
                        "controlled scaling can drain backlog once payment-db locks clear."
                    ),
                    suggested_action=(
                        "Temporarily scale payment-service replicas only after payment-db "
                        "lock wait returns below 100ms."
                    ),
                    expected_benefit=(
                        "Accelerates queued checkout request drainage across checkout-service "
                        "and api-gateway."
                    ),
                    risk_and_side_effects=(
                        "Scaling before DB lock relief would open extra DB connections and "
                        "worsen contention."
                    ),
                    affected_services=["payment-service", "checkout-service"],
                    evidence_references=["EV-202", "EV-203", "HYP-203"],
                    is_simulated=True,
                ),
            ]

        if scenario_id == "auth-memory-leak":
            return [
                RecoveryRecommendation(
                    recommendation_id="REC-301",
                    title="Roll Back Recent auth-service Token Cache Release",
                    action_type="Rollback",
                    priority="High",
                    confidence=0.86,
                    explanation=(
                        "Monotonic JVM heap climb to 97.4% with 1.8s GC pauses indicates "
                        "a token-cache eviction regression in auth-service impacting both "
                        "user-profile-service and api-gateway."
                    ),
                    suggested_action=(
                        "Roll back auth-service to the last known stable image prior to the "
                        "token cache eviction change."
                    ),
                    expected_benefit=(
                        "Eliminates unbounded heap retention and prevents recurring GC "
                        "stop-the-world stalls."
                    ),
                    risk_and_side_effects=(
                        "Reverts recent auth-service changes and temporarily invalidates "
                        "in-memory token caches during rollout."
                    ),
                    affected_services=[
                        "auth-service",
                        "user-profile-service",
                        "api-gateway",
                    ],
                    evidence_references=["EV-301", "EV-302", "HYP-301"],
                    is_simulated=True,
                ),
                RecoveryRecommendation(
                    recommendation_id="REC-302",
                    title="Perform Staggered Rolling Restart of auth-service",
                    action_type="Restart",
                    priority="High",
                    confidence=0.83,
                    explanation=(
                        "auth-service instances at 97.4% heap and 93% CPU are experiencing "
                        "1.8s GC pauses and returning HTTP 503s on token verification."
                    ),
                    suggested_action=(
                        "Execute a rolling restart one pod/instance at a time behind health "
                        "probes to reset exhausted heaps without full downtime."
                    ),
                    expected_benefit=(
                        "Provides immediate short-term latency and 503 relief for "
                        "api-gateway and user-profile-service."
                    ),
                    risk_and_side_effects=(
                        "Briefly reduces auth-service capacity during each pod restart and "
                        "is temporary unless paired with a rollback or leak fix."
                    ),
                    affected_services=[
                        "auth-service",
                        "user-profile-service",
                        "api-gateway",
                    ],
                    evidence_references=["EV-301", "EV-302", "EV-304", "HYP-301"],
                    is_simulated=True,
                ),
                RecoveryRecommendation(
                    recommendation_id="REC-303",
                    title="Scale auth-service Replicas & Bound Verification Retries",
                    action_type="Scaling",
                    priority="Medium",
                    confidence=0.71,
                    explanation=(
                        "user-profile-service request queue reached 148 (+190% auth client "
                        "timeouts) while waiting on slow token checks."
                    ),
                    suggested_action=(
                        "Add temporary auth-service replicas to distribute verification "
                        "throughput and cap retry bursts from user-profile-service."
                    ),
                    expected_benefit=(
                        "Reduces per-instance heap pressure and drains the 148-request queue "
                        "backlog."
                    ),
                    risk_and_side_effects=(
                        "Increases compute cost temporarily and does not fix the underlying "
                        "heap leak on its own."
                    ),
                    affected_services=[
                        "auth-service",
                        "user-profile-service",
                        "api-gateway",
                    ],
                    evidence_references=["EV-303", "EV-304", "HYP-302"],
                    is_simulated=True,
                ),
            ]

        return self._synthesize_fallback_recommendations(
            bundle=bundle,
            investigation=investigation,
            blast_radius=blast_radius,
        )

    @staticmethod
    def _synthesize_fallback_recommendations(
        bundle: ScenarioBundle,
        investigation: InvestigationReport,
        blast_radius: BlastRadiusReport,
    ) -> List[RecoveryRecommendation]:
        """Synthesize grounded recommendations for custom ScenarioBundles."""
        first_service = blast_radius.initial_failing_service or (
            bundle.services[0].service if bundle.services else "unknown-service"
        )
        affected = [first_service] + [
            item.service
            for item in blast_radius.impact_items
            if item.service != first_service
        ]

        top_hyp = investigation.hypotheses[0] if investigation.hypotheses else None
        ev_refs: List[str] = []
        if top_hyp:
            ev_refs.extend(top_hyp.supporting_evidence_ids)
            ev_refs.append(top_hyp.hypothesis_id)
        elif investigation.observed_evidence:
            ev_refs.append(investigation.observed_evidence[0].evidence_id)

        recommendations: List[RecoveryRecommendation] = [
            RecoveryRecommendation(
                recommendation_id="REC-001",
                title=f"Restart or Recover Failing Instance ({first_service})",
                action_type="Restart",
                priority="High",
                confidence=round(min(0.95, max(0.50, investigation.confidence_score)), 2),
                explanation=(
                    f"Root cause analysis identifies {first_service} as the initial "
                    f"failing component ({investigation.likely_root_cause})."
                ),
                suggested_action=(
                    f"Perform a controlled restart or health-check replacement of "
                    f"{first_service} after capturing diagnostic logs."
                ),
                expected_benefit=(
                    f"Clears transient fault state on {first_service}."
                ),
                risk_and_side_effects=(
                    f"Brief unavailability on {first_service} during restart."
                ),
                affected_services=affected,
                evidence_references=ev_refs,
                is_simulated=True,
            ),
            RecoveryRecommendation(
                recommendation_id="REC-002",
                title=f"Evaluate Rollback of Recent {first_service} Changes",
                action_type="Rollback",
                priority="Medium",
                confidence=round(max(0.45, investigation.confidence_score - 0.15), 2),
                explanation=(
                    f"If {first_service} failure started following a recent deployment or "
                    "config change, reverting restores the last known good state."
                ),
                suggested_action=(
                    f"Inspect recent deployments/config updates for {first_service} and "
                    "roll back if correlated with incident onset."
                ),
                expected_benefit=(
                    "Addresses regression-induced faults rather than masking symptoms."
                ),
                risk_and_side_effects=(
                    "Reverts recent feature or configuration updates."
                ),
                affected_services=affected,
                evidence_references=ev_refs,
                is_simulated=True,
            ),
        ]

        if blast_radius.has_downstream_impact:
            downstream = (
                blast_radius.direct_affected_services
                + blast_radius.indirect_affected_services
            )
            recommendations.append(
                RecoveryRecommendation(
                    recommendation_id="REC-003",
                    title=f"Isolate Downstream Traffic to {first_service}",
                    action_type="Traffic Isolation",
                    priority="High",
                    confidence=round(
                        max(0.50, investigation.confidence_score - 0.10), 2
                    ),
                    explanation=(
                        f"{blast_radius.total_affected_count} downstream service(s) depend "
                        f"on {first_service} and are exposed to cascading timeouts."
                    ),
                    suggested_action=(
                        f"Enable circuit breakers and bounded timeouts on callers of "
                        f"{first_service} ({', '.join(downstream)})."
                    ),
                    expected_benefit=(
                        "Prevents cascading resource exhaustion across downstream callers."
                    ),
                    risk_and_side_effects=(
                        "Increases fast-fail responses on degraded dependency paths."
                    ),
                    affected_services=[first_service] + downstream,
                    evidence_references=ev_refs,
                    is_simulated=True,
                )
            )

        return recommendations

