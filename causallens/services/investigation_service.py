"""Reusable Root Cause Investigation service decoupled from Streamlit UI."""

from typing import Dict, List, Protocol

import networkx as nx

from causallens.models.schemas import (
    EvidenceGap,
    IncidentSummary,
    InvestigationHypothesis,
    InvestigationReport,
    ObservedEvidence,
    PropagationPath,
    RootCauseCandidate,
    ScenarioBundle,
    ServiceHealth,
)
from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.dependency_graph import (
    build_dependency_graph,
    identify_initial_failing_service,
    summarize_graph,
)


class InvestigationProvider(Protocol):
    """Contract for investigation engines (compatible with FastAPI or UI callers)."""

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available incident scenarios."""
        ...

    def investigate(self, scenario_id: str) -> InvestigationReport:
        """Produce a structured investigation report for a scenario."""
        ...


class MockInvestigationService:
    """Deterministic simulated investigation engine backed by CausalLensDataProvider."""

    def __init__(self, data_provider: CausalLensDataProvider) -> None:
        self._data_provider = data_provider

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available scenarios from the underlying data provider."""
        return self._data_provider.list_scenarios()

    def investigate(self, scenario_id: str) -> InvestigationReport:
        """Run simulated root cause investigation for the given scenario_id."""
        bundle = self._data_provider.get_scenario_bundle(scenario_id)
        return self.investigate_bundle(bundle)

    def investigate_bundle(self, bundle: ScenarioBundle) -> InvestigationReport:
        """Build an InvestigationReport from a ScenarioBundle and dependency graph."""
        graph = build_dependency_graph(bundle)
        summary = summarize_graph(graph)
        first_failing = (
            summary.initial_failing_service
            or identify_initial_failing_service(bundle)
            or "Unknown"
        )

        ranked_causes = sorted(bundle.root_causes, key=lambda c: c.rank)
        top_cause: RootCauseCandidate | None = ranked_causes[0] if ranked_causes else None
        likely_root_cause = (
            f"{top_cause.service} — {top_cause.fault_type}"
            if top_cause
            else bundle.incident.top_root_cause
        )
        confidence_score = (
            top_cause.confidence if top_cause else bundle.incident.top_confidence
        )

        propagation_paths = self._build_propagation_paths(
            graph=graph,
            first_failing=first_failing,
            services=bundle.services,
        )

        observed_evidence, evidence_gaps, hypotheses = self._build_scenario_findings(
            bundle=bundle,
            first_failing=first_failing,
            ranked_causes=ranked_causes,
        )

        top_ev_ids = (
            ", ".join(hypotheses[0].supporting_evidence_ids)
            if hypotheses and hypotheses[0].supporting_evidence_ids
            else "none"
        )
        affected_list = (
            ", ".join(summary.downstream_affected_services)
            if summary.downstream_affected_services
            else "no downstream callers"
        )
        investigation_summary = (
            f"Simulated investigation for '{bundle.incident.title}' ({bundle.incident.severity} severity) "
            f"identifies {first_failing} as the first failing service and '{likely_root_cause}' as the "
            f"likely root cause ({confidence_score * 100:.0f}% confidence), supported by {top_ev_ids}. "
            f"Failure effects propagated to {affected_list}, while "
            f"{len(evidence_gaps)} contradictory or missing evidence item(s) bound overall certainty."
        )

        return InvestigationReport(
            scenario_id=bundle.incident.scenario_id,
            incident=bundle.incident,
            first_failing_service=first_failing,
            likely_root_cause=likely_root_cause,
            confidence_score=confidence_score,
            investigation_summary=investigation_summary,
            propagation_paths=propagation_paths,
            observed_evidence=observed_evidence,
            hypotheses=hypotheses,
            evidence_gaps=evidence_gaps,
            is_simulated_data=True,
            generation_mode="simulated_deterministic_no_llm",
        )

    @staticmethod
    def _build_propagation_paths(
        graph: nx.DiGraph,
        first_failing: str,
        services: List[ServiceHealth],
    ) -> List[PropagationPath]:
        """Compute ordered failure propagation paths from first failing node."""
        if first_failing not in graph:
            return []

        service_map = {svc.service: svc for svc in services}
        impact_graph = graph.reverse(copy=True)

        # Terminal impacted callers are nodes in impact_graph reachable from
        # first_failing that have no further dependents (out_degree == 0).
        reachable = nx.descendants(impact_graph, first_failing)
        if not reachable:
            return [
                PropagationPath(
                    path=[first_failing],
                    mechanism=(
                        f"{first_failing} experienced a localized fault with no "
                        "affected downstream callers in the dependency graph."
                    ),
                )
            ]

        terminals = sorted(
            node for node in reachable if impact_graph.out_degree(node) == 0
        )
        if not terminals:
            terminals = sorted(reachable)

        paths: List[PropagationPath] = []
        for target in terminals:
            for simple_path in nx.all_simple_paths(
                impact_graph, source=first_failing, target=target
            ):
                hop_descriptions = []
                for svc_name in simple_path:
                    svc = service_map.get(svc_name)
                    if svc:
                        hop_descriptions.append(
                            f"{svc_name} ({svc.status}, {svc.latency_p95_ms:.0f}ms p95, {svc.error_rate_pct:.1f}% err)"
                        )
                    else:
                        hop_descriptions.append(svc_name)
                paths.append(
                    PropagationPath(
                        path=list(simple_path),
                        mechanism=(
                            "Failure propagated along caller dependencies: "
                            + " -> ".join(hop_descriptions)
                        ),
                    )
                )
        return paths

    def _build_scenario_findings(
        self,
        bundle: ScenarioBundle,
        first_failing: str,
        ranked_causes: List[RootCauseCandidate],
    ) -> tuple[
        List[ObservedEvidence],
        List[EvidenceGap],
        List[InvestigationHypothesis],
    ]:
        """Return scenario-specific simulated evidence, gaps, and hypotheses."""
        scenario_id = bundle.incident.scenario_id

        if scenario_id == "order-payment-db-cascade":
            observed = [
                ObservedEvidence(
                    evidence_id="EV-101",
                    service="Payment DB",
                    signal_type="Metric",
                    timestamp="09:05",
                    observation="Database row-lock wait time surged 15x and connection pool reached saturation.",
                    value_summary="db_lock_wait_ms > 900ms; pool_used = 98%",
                ),
                ObservedEvidence(
                    evidence_id="EV-102",
                    service="Payment DB",
                    signal_type="Telemetry",
                    timestamp="09:10",
                    observation="Payment DB p95 latency peaked at 960ms with 92% CPU utilization.",
                    value_summary="latency_p95=960ms; cpu=92%",
                ),
                ObservedEvidence(
                    evidence_id="EV-103",
                    service="Payment Service",
                    signal_type="Metric",
                    timestamp="09:10",
                    observation="Worker thread pool saturated due to blocked DB calls and automated client retries.",
                    value_summary="http_retries_total +290%; error_rate=18.4%",
                ),
                ObservedEvidence(
                    evidence_id="EV-104",
                    service="Notification Service",
                    signal_type="Trace",
                    timestamp="09:10",
                    observation="Payment verification lookups timed out waiting on Payment Service.",
                    value_summary="payment_lookup_timeout_pct=7.5%; latency_p95=710ms",
                ),
                ObservedEvidence(
                    evidence_id="EV-105",
                    service="Order Service",
                    signal_type="Telemetry",
                    timestamp="09:10",
                    observation="Order endpoint breached SLA 11s after initial Payment DB lock spike.",
                    value_summary="latency_p95=1380ms; error_rate=10.9%",
                ),
                ObservedEvidence(
                    evidence_id="EV-106",
                    service="Inventory Service",
                    signal_type="Metric",
                    timestamp="09:10",
                    observation="Inventory Service remained healthy throughout the incident window.",
                    value_summary="latency_p95=38ms; error_rate=0.1%",
                ),
            ]
            gaps = [
                EvidenceGap(
                    gap_id="GAP-101",
                    kind="Contradictory",
                    service="Inventory Service",
                    description=(
                        "Inventory Service stayed completely healthy (38ms p95, 0.1% error), "
                        "contradicting any hypothesis of a cluster-wide network or Order Service outage."
                    ),
                    impact_on_confidence="Rules out shared infrastructure failure; supports Payment DB isolation.",
                ),
                EvidenceGap(
                    gap_id="GAP-102",
                    kind="Missing",
                    service="Payment DB",
                    description=(
                        "Full SQL statement text for the blocking transaction is unavailable due to "
                        "simulated query sampling limits."
                    ),
                    impact_on_confidence="Caps root-cause confidence at 93% instead of 99%.",
                ),
            ]
            hypotheses = [
                InvestigationHypothesis(
                    hypothesis_id="HYP-101",
                    rank=1,
                    suspected_service="Payment DB",
                    fault_type="Row Lock Contention & Pool Exhaustion",
                    confidence=0.93,
                    hypothesis_statement=(
                        "[Simulated AI Hypothesis] Unbounded write-lock contention inside Payment DB "
                        "exhausted connection pools first, stalling Payment Service and cascading to "
                        "Notification Service and Order Service."
                    ),
                    supporting_evidence_ids=["EV-101", "EV-102", "EV-105"],
                    contradictory_evidence_ids=[],
                ),
                InvestigationHypothesis(
                    hypothesis_id="HYP-102",
                    rank=2,
                    suspected_service="Payment Service",
                    fault_type="Downstream Pool Starvation & Retries",
                    confidence=0.67,
                    hypothesis_statement=(
                        "[Simulated AI Hypothesis] Retry amplification in Payment Service worsened DB "
                        "contention, though initial DB lock wait growth preceded the retry spike."
                    ),
                    supporting_evidence_ids=["EV-103", "EV-104"],
                    contradictory_evidence_ids=["GAP-101"],
                ),
                InvestigationHypothesis(
                    hypothesis_id="HYP-103",
                    rank=3,
                    suspected_service="Notification Service",
                    fault_type="Payment Verification Timeout",
                    confidence=0.35,
                    hypothesis_statement=(
                        "[Simulated AI Hypothesis] Notification Service degradation is a downstream symptom "
                        "of Payment Service timeouts rather than an independent origin."
                    ),
                    supporting_evidence_ids=["EV-104", "EV-106"],
                    contradictory_evidence_ids=["GAP-101"],
                ),
            ]
            return observed, gaps, hypotheses

        if scenario_id == "checkout-latency-cascade":
            observed = [
                ObservedEvidence(
                    evidence_id="EV-201",
                    service="payment-db",
                    signal_type="Metric",
                    timestamp="10:05",
                    observation="Write-lock wait time jumped 14x on payment-db before gateway SLA breaches.",
                    value_summary="db_lock_wait_ms > 850ms; cpu=89%",
                ),
                ObservedEvidence(
                    evidence_id="EV-202",
                    service="payment-service",
                    signal_type="Metric",
                    timestamp="10:15",
                    observation="Retry storm and active thread pool exhaustion observed in payment-service.",
                    value_summary="retry_rate +320%; error_rate=19.5%",
                ),
                ObservedEvidence(
                    evidence_id="EV-203",
                    service="checkout-service",
                    signal_type="Telemetry",
                    timestamp="10:15",
                    observation="Downstream timeout errors rose while local CPU remained nominal.",
                    value_summary="downstream_timeout_errors=14.2%; cpu=44%",
                ),
                ObservedEvidence(
                    evidence_id="EV-204",
                    service="api-gateway",
                    signal_type="Trace",
                    timestamp="10:15",
                    observation="Gateway latency breach lagged payment-db anomaly by 12 seconds.",
                    value_summary="latency_p95=1420ms; lead_lag=12s",
                ),
            ]
            gaps = [
                EvidenceGap(
                    gap_id="GAP-201",
                    kind="Contradictory",
                    service="checkout-service",
                    description=(
                        "checkout-service CPU stayed nominal at 44% despite 1310ms p95 latency, "
                        "contradicting a local compute saturation hypothesis."
                    ),
                    impact_on_confidence="Lowers checkout-service root-cause confidence to 38%.",
                ),
                EvidenceGap(
                    gap_id="GAP-202",
                    kind="Missing",
                    service="payment-db",
                    description="Deadlock graph dump was not captured during the 10:10-10:15 peak.",
                    impact_on_confidence="Leaves exact contending table index unconfirmed.",
                ),
            ]
            hypotheses = [
                InvestigationHypothesis(
                    hypothesis_id="HYP-201",
                    rank=1,
                    suspected_service="payment-db",
                    fault_type="Row Lock Contention",
                    confidence=0.91,
                    hypothesis_statement=(
                        "[Simulated AI Hypothesis] Lock contention in payment-db initiated the latency "
                        "cascade 12s before api-gateway alerted."
                    ),
                    supporting_evidence_ids=["EV-201", "EV-204"],
                    contradictory_evidence_ids=[],
                ),
                InvestigationHypothesis(
                    hypothesis_id="HYP-202",
                    rank=2,
                    suspected_service="payment-service",
                    fault_type="Retry Storm Amplification",
                    confidence=0.64,
                    hypothesis_statement=(
                        "[Simulated AI Hypothesis] Uncapped retries in payment-service magnified load "
                        "on payment-db once queries slowed."
                    ),
                    supporting_evidence_ids=["EV-202"],
                    contradictory_evidence_ids=[],
                ),
                InvestigationHypothesis(
                    hypothesis_id="HYP-203",
                    rank=3,
                    suspected_service="checkout-service",
                    fault_type="Downstream Timeout Saturation",
                    confidence=0.38,
                    hypothesis_statement=(
                        "[Simulated AI Hypothesis] checkout-service blocked on downstream calls rather "
                        "than experiencing a local CPU/memory fault."
                    ),
                    supporting_evidence_ids=["EV-203"],
                    contradictory_evidence_ids=["GAP-201"],
                ),
            ]
            return observed, gaps, hypotheses

        if scenario_id == "auth-memory-leak":
            observed = [
                ObservedEvidence(
                    evidence_id="EV-301",
                    service="auth-service",
                    signal_type="Metric",
                    timestamp="14:10",
                    observation="JVM heap utilization climbed monotonically to 97.4% with severe GC pauses.",
                    value_summary="heap_usage_pct=97.4%; gc_pause_ms_p99=1820ms",
                ),
                ObservedEvidence(
                    evidence_id="EV-302",
                    service="auth-service",
                    signal_type="Log",
                    timestamp="14:10",
                    observation="HTTP 503 responses localized to token verification calls.",
                    value_summary="error_rate=15.8%; latency_p95=1120ms",
                ),
                ObservedEvidence(
                    evidence_id="EV-303",
                    service="user-profile-service",
                    signal_type="Metric",
                    timestamp="14:10",
                    observation="Request queue backed up waiting on auth-service token checks.",
                    value_summary="request_queue_depth=148; auth_timeouts +190%",
                ),
                ObservedEvidence(
                    evidence_id="EV-304",
                    service="api-gateway",
                    signal_type="Telemetry",
                    timestamp="14:10",
                    observation="Gateway error rate rose to 6.2% following auth-service GC stalls.",
                    value_summary="latency_p95=780ms; error_rate=6.2%",
                ),
            ]
            gaps = [
                EvidenceGap(
                    gap_id="GAP-301",
                    kind="Contradictory",
                    service="user-profile-service",
                    description=(
                        "user-profile-service CPU remained low (37%), contradicting hypotheses "
                        "that profile computation caused the auth verification backlog."
                    ),
                    impact_on_confidence="Confirms backlog is downstream waiting on auth-service.",
                ),
                EvidenceGap(
                    gap_id="GAP-302",
                    kind="Missing",
                    service="auth-service",
                    description="Heap dump artifact was skipped to avoid extending production GC stalls.",
                    impact_on_confidence="Prevents pinpointing the exact leaking object class.",
                ),
            ]
            hypotheses = [
                InvestigationHypothesis(
                    hypothesis_id="HYP-301",
                    rank=1,
                    suspected_service="auth-service",
                    fault_type="Heap Memory Leak / GC Pause",
                    confidence=0.87,
                    hypothesis_statement=(
                        "[Simulated AI Hypothesis] A token-cache eviction leak in auth-service exhausted "
                        "heap memory and triggered 1.8s stop-the-world GC pauses."
                    ),
                    supporting_evidence_ids=["EV-301", "EV-302", "EV-304"],
                    contradictory_evidence_ids=[],
                ),
                InvestigationHypothesis(
                    hypothesis_id="HYP-302",
                    rank=2,
                    suspected_service="user-profile-service",
                    fault_type="Auth Verification Backlog",
                    confidence=0.41,
                    hypothesis_statement=(
                        "[Simulated AI Hypothesis] Queue growth in user-profile-service is a secondary "
                        "effect of auth-service latency."
                    ),
                    supporting_evidence_ids=["EV-303"],
                    contradictory_evidence_ids=["GAP-301"],
                ),
            ]
            return observed, gaps, hypotheses

        # Generic deterministic fallback for custom/future ScenarioBundles.
        return self._synthesize_fallback_findings(bundle, first_failing, ranked_causes)

    @staticmethod
    def _synthesize_fallback_findings(
        bundle: ScenarioBundle,
        first_failing: str,
        ranked_causes: List[RootCauseCandidate],
    ) -> tuple[
        List[ObservedEvidence],
        List[EvidenceGap],
        List[InvestigationHypothesis],
    ]:
        """Synthesize valid evidence IDs and hypotheses from any generic ScenarioBundle."""
        observed: List[ObservedEvidence] = []
        service_to_ev_ids: Dict[str, List[str]] = {}

        for idx, svc in enumerate(bundle.services, start=1):
            ev_id = f"EV-{idx:03d}"
            observed.append(
                ObservedEvidence(
                    evidence_id=ev_id,
                    service=svc.service,
                    signal_type="Telemetry",
                    timestamp="incident",
                    observation=f"{svc.service} observed in {svc.status} state.",
                    value_summary=(
                        f"latency_p95={svc.latency_p95_ms:.0f}ms; "
                        f"error_rate={svc.error_rate_pct:.1f}%; cpu={svc.cpu_pct:.0f}%"
                    ),
                )
            )
            service_to_ev_ids.setdefault(svc.service, []).append(ev_id)

        gaps = [
            EvidenceGap(
                gap_id="GAP-001",
                kind="Missing",
                service=first_failing,
                description="Detailed trace spans are not yet attached in generic fallback mode.",
                impact_on_confidence="Limits sub-service fault localization.",
            )
        ]

        hypotheses: List[InvestigationHypothesis] = []
        for idx, rc in enumerate(ranked_causes, start=1):
            supporting = service_to_ev_ids.get(rc.service, [])
            if not supporting and observed:
                supporting = [observed[0].evidence_id]
            hypotheses.append(
                InvestigationHypothesis(
                    hypothesis_id=f"HYP-{idx:03d}",
                    rank=rc.rank,
                    suspected_service=rc.service,
                    fault_type=rc.fault_type,
                    confidence=rc.confidence,
                    hypothesis_statement=f"[Simulated AI Hypothesis] {rc.explanation}",
                    supporting_evidence_ids=supporting,
                    contradictory_evidence_ids=[],
                )
            )

        return observed, gaps, hypotheses

