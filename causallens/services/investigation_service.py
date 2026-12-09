"""Reusable Root Cause Investigation services decoupled from Streamlit UI."""

from dataclasses import asdict
import hashlib
import json
import os
from typing import Any, Dict, List, Protocol, Sequence
from urllib import error, request

import networkx as nx

from causallens.models.schemas import (
    BlastRadiusReport,
    EvidenceGap,
    IncidentSummary,
    InvestigationHypothesis,
    InvestigationReport,
    ObservedEvidence,
    PropagationPath,
    RootCauseCandidate,
    ScenarioBundle,
    ServiceHealth,
    ServiceLogEntry,
    SimulatedRequestTrace,
)
from causallens.services.blast_radius_service import BlastRadiusService
from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.dependency_graph import (
    build_dependency_graph,
    identify_initial_failing_service,
    summarize_graph,
)


class EvidenceValidationError(ValueError):
    """Raised when investigation evidence references are inconsistent."""


class LLMUnavailableError(RuntimeError):
    """Raised when an LLM endpoint cannot be reached or is not configured."""


class LLMResponseError(ValueError):
    """Raised when an LLM response is not valid investigation JSON."""


class LLMClient(Protocol):
    """Minimal interface for an investigation language model."""

    def generate(self, prompt: str) -> str:
        """Return the model's text response."""
        ...


class OpenAICompatibleLLMClient:
    """Small standard-library client for OpenAI-compatible chat endpoints."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._api_key = api_key or os.getenv("CAUSALENS_LLM_API_KEY")
        self._base_url = (
            base_url
            or os.getenv("CAUSALENS_LLM_BASE_URL")
            or "https://api.openai.com/v1"
        ).rstrip("/")
        self._model = (
            model or os.getenv("CAUSALENS_LLM_MODEL") or "gpt-4o-mini"
        )
        self._timeout_seconds = timeout_seconds

    def generate(self, prompt: str) -> str:
        """Send a JSON investigation request and return its text response."""
        if not self._api_key:
            raise LLMUnavailableError(
                "CAUSALENS_LLM_API_KEY is not configured."
            )

        payload = json.dumps(
            {
                "model": self._model,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Return only valid JSON for a root-cause investigation."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.1,
            }
        ).encode("utf-8")
        http_request = request.Request(
            f"{self._base_url}/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with request.urlopen(
                http_request, timeout=self._timeout_seconds
            ) as response:
                response_payload = json.loads(response.read().decode("utf-8"))
        except (error.HTTPError, error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise LLMUnavailableError("The configured LLM endpoint is unavailable.") from exc

        try:
            content = response_payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMResponseError(
                "The LLM response did not contain message content."
            ) from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMResponseError("The LLM returned empty response content.")
        return content


class InvestigationProvider(Protocol):
    """Contract for investigation engines (compatible with FastAPI or UI callers)."""

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available incident scenarios."""
        ...

    def investigate(self, scenario_id: str) -> InvestigationReport:
        """Produce a structured investigation report for a scenario."""
        ...


def get_provider_logs_and_traces(
    data_provider: CausalLensDataProvider,
    scenario_id: str,
) -> tuple[List[ServiceLogEntry], List[SimulatedRequestTrace]]:
    """Retrieve optional Member 1 logs and traces through existing provider methods."""
    get_logs = getattr(data_provider, "get_logs", None)
    get_traces = getattr(data_provider, "get_traces", None)
    if callable(get_logs) and callable(get_traces):
        return list(get_logs(scenario_id)), list(get_traces(scenario_id))

    get_run = getattr(data_provider, "get_simulation_run", None)
    if callable(get_run):
        simulation_run = get_run(scenario_id)
        return list(simulation_run.logs), list(simulation_run.traces)
    return [], []


def _source_evidence_id(prefix: str, source: Any) -> str:
    """Create a stable evidence ID from an original log or trace record."""
    serialized = json.dumps(
        source, sort_keys=True, separators=(",", ":"), default=str
    )
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}"


def build_evidence_from_logs_and_traces(
    logs: Sequence[ServiceLogEntry],
    traces: Sequence[SimulatedRequestTrace],
) -> List[ObservedEvidence]:
    """Convert original logs and traces into evidence with traceable IDs."""
    evidence: List[ObservedEvidence] = []
    for index, entry in enumerate(logs, start=1):
        evidence.append(
            ObservedEvidence(
                evidence_id=f"{_source_evidence_id('LOG', asdict(entry))}-{index:04d}",
                service=entry.service,
                signal_type="Log",
                timestamp=entry.timestamp,
                observation=entry.message,
                value_summary=(
                    f"event={entry.event}; level={entry.level}; status={entry.status}; "
                    f"latency_ms={entry.latency_ms:.1f}; trace_id={entry.trace_id}"
                ),
            )
        )

    for index, trace in enumerate(traces, start=1):
        evidence.append(
            ObservedEvidence(
                evidence_id=(
                    f"{_source_evidence_id('TRACE', asdict(trace))}-{index:04d}"
                ),
                service=trace.entry_service,
                signal_type="Trace",
                timestamp=trace.window,
                observation=(
                    f"End-to-end trace {trace.trace_id} completed with "
                    f"{trace.overall_status} status."
                ),
                value_summary=(
                    f"latency_ms={trace.total_latency_ms:.1f}; "
                    f"failed_services={','.join(trace.failed_services) or 'none'}"
                ),
            )
        )
    return evidence


def validate_evidence_references(
    report: InvestigationReport,
    source_evidence_ids: set[str] | None = None,
) -> None:
    """Validate evidence, gap, and hypothesis references in a report."""
    evidence_ids = [item.evidence_id for item in report.observed_evidence]
    if any(not evidence_id for evidence_id in evidence_ids):
        raise EvidenceValidationError("Observed evidence IDs cannot be empty.")
    if len(evidence_ids) != len(set(evidence_ids)):
        raise EvidenceValidationError("Observed evidence IDs must be unique.")

    gap_ids = [item.gap_id for item in report.evidence_gaps]
    if any(not gap_id for gap_id in gap_ids):
        raise EvidenceValidationError("Evidence gap IDs cannot be empty.")
    if len(gap_ids) != len(set(gap_ids)):
        raise EvidenceValidationError("Evidence gap IDs must be unique.")

    evidence_id_set = set(evidence_ids)
    gap_id_set = set(gap_ids)
    contradictory_gap_ids = {
        item.gap_id
        for item in report.evidence_gaps
        if item.kind == "Contradictory"
    }
    hypothesis_ids: set[str] = set()

    for hypothesis in report.hypotheses:
        if not hypothesis.hypothesis_id:
            raise EvidenceValidationError("Hypothesis IDs cannot be empty.")
        if hypothesis.hypothesis_id in hypothesis_ids:
            raise EvidenceValidationError("Hypothesis IDs must be unique.")
        hypothesis_ids.add(hypothesis.hypothesis_id)

        if not hypothesis.supporting_evidence_ids:
            raise EvidenceValidationError(
                f"Hypothesis '{hypothesis.hypothesis_id}' has no supporting evidence."
            )
        unknown_evidence = set(hypothesis.supporting_evidence_ids) - evidence_id_set
        if unknown_evidence:
            raise EvidenceValidationError(
                f"Hypothesis '{hypothesis.hypothesis_id}' references unknown evidence: "
                f"{sorted(unknown_evidence)}"
            )
        unknown_gaps = (
            set(hypothesis.contradictory_evidence_ids) - contradictory_gap_ids
        )
        if unknown_gaps:
            raise EvidenceValidationError(
                f"Hypothesis '{hypothesis.hypothesis_id}' references unknown "
                f"contradictory gaps: {sorted(unknown_gaps)}"
            )
        if not 0.0 <= hypothesis.confidence <= 1.0:
            raise EvidenceValidationError(
                f"Hypothesis '{hypothesis.hypothesis_id}' has invalid confidence."
            )

    if source_evidence_ids is not None:
        missing_source_evidence = source_evidence_ids - evidence_id_set
        if missing_source_evidence:
            raise EvidenceValidationError(
                f"Original evidence is missing from the report: "
                f"{sorted(missing_source_evidence)}"
            )
        for hypothesis in report.hypotheses:
            fabricated = (
                set(hypothesis.supporting_evidence_ids) - source_evidence_ids
            )
            if fabricated:
                raise EvidenceValidationError(
                    f"Hypothesis '{hypothesis.hypothesis_id}' references fabricated "
                    f"evidence: {sorted(fabricated)}"
                )

    if not 0.0 <= report.confidence_score <= 1.0:
        raise EvidenceValidationError("Investigation confidence is invalid.")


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
        logs, traces = get_provider_logs_and_traces(
            self._data_provider, scenario_id
        )
        return self._investigate_bundle(bundle, logs, traces)

    def investigate_bundle(self, bundle: ScenarioBundle) -> InvestigationReport:
        """Build an InvestigationReport from a ScenarioBundle and dependency graph."""
        return self._investigate_bundle(bundle, [], [])

    def _investigate_bundle(
        self,
        bundle: ScenarioBundle,
        logs: Sequence[ServiceLogEntry],
        traces: Sequence[SimulatedRequestTrace],
    ) -> InvestigationReport:
        """Build a report using optional Member 1 logs and traces."""
        graph = build_dependency_graph(bundle, logs=logs, traces=traces)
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
        source_evidence = build_evidence_from_logs_and_traces(logs, traces)
        observed_evidence.extend(source_evidence)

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

        report = InvestigationReport(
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
        validate_evidence_references(report)
        return report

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

        return LLMInvestigationService._build_scenario_findings(
            bundle, first_failing, ranked_causes
        )


class LLMInvestigationService:
    """Optional LLM-backed investigation with deterministic fallback."""

    def __init__(
            self,
            data_provider: CausalLensDataProvider,
            llm_client: LLMClient | None = None,
            blast_radius_service: BlastRadiusService | None = None,
            fallback_service: MockInvestigationService | None = None,
    ) -> None:
            self._data_provider = data_provider
            self._llm_client = llm_client or OpenAICompatibleLLMClient()
            self._blast_radius_service = (
                blast_radius_service or BlastRadiusService(data_provider)
            )
            self._fallback_service = (
                fallback_service or MockInvestigationService(data_provider)
            )
            self.last_fallback_reason: str | None = None

    def list_scenarios(self) -> List[IncidentSummary]:
            """Return available scenarios from the underlying data provider."""
            return self._data_provider.list_scenarios()

    def investigate(self, scenario_id: str) -> InvestigationReport:
            """Generate an LLM investigation or fall back to deterministic analysis."""
            try:
                bundle = self._data_provider.get_scenario_bundle(scenario_id)
                logs, traces = get_provider_logs_and_traces(
                    self._data_provider, scenario_id
                )
                source_evidence = build_evidence_from_logs_and_traces(logs, traces)
                if not source_evidence:
                    raise EvidenceValidationError(
                        "No original logs or traces are available for evidence validation."
                    )

                blast_radius, graph = (
                    self._blast_radius_service.analyze_with_graph(scenario_id)
                )
                prompt = self._build_prompt(
                    bundle=bundle,
                    logs=logs,
                    traces=traces,
                    source_evidence=source_evidence,
                    blast_radius=blast_radius,
                )
                response = self._llm_client.generate(prompt)
                report = self._parse_response(
                    response=response,
                    bundle=bundle,
                    graph=graph,
                    source_evidence=source_evidence,
                    blast_radius=blast_radius,
                )
                validate_evidence_references(
                    report,
                    source_evidence_ids={
                        item.evidence_id for item in source_evidence
                    },
                )
                self.last_fallback_reason = None
                return report
            except (
                LLMUnavailableError,
                LLMResponseError,
                EvidenceValidationError,
                KeyError,
                TypeError,
                ValueError,
            ) as exc:
                self.last_fallback_reason = str(exc)
                return self._fallback_service.investigate(scenario_id)

    @staticmethod
    def _build_prompt(
            bundle: ScenarioBundle,
            logs: Sequence[ServiceLogEntry],
            traces: Sequence[SimulatedRequestTrace],
            source_evidence: Sequence[ObservedEvidence],
            blast_radius: BlastRadiusReport,
    ) -> str:
            """Build a strict, evidence-grounded prompt."""
            context = {
                "incident": asdict(bundle.incident),
                "root_causes": [asdict(item) for item in bundle.root_causes],
                "services": [asdict(item) for item in bundle.services],
                "telemetry": [asdict(item) for item in bundle.telemetry],
                "logs": [asdict(item) for item in logs],
                "traces": [asdict(item) for item in traces],
                "evidence": [asdict(item) for item in source_evidence],
                "blast_radius": asdict(blast_radius),
            }
            schema = {
                "root_cause": {
                    "service": "string",
                    "fault_type": "string",
                    "explanation": "string",
                    "confidence": "number from 0 to 1",
                    "supporting_evidence_ids": ["evidence ID from evidence only"],
                    "contradictory_evidence_ids": ["gap ID from evidence_gaps"],
                },
                "investigation_summary": "string",
                "evidence_gaps": [
                    {
                        "gap_id": "string",
                        "kind": "Contradictory or Missing",
                        "service": "string",
                        "description": "string",
                        "impact_on_confidence": "string",
                    }
                ],
                "recovery_recommendations": ["string"],
            }
            return (
                "Investigate the incident using only the supplied context. "
                "Never invent evidence IDs or observations. "
                "Use the Member 2 blast-radius report as provided; do not recalculate it. "
                "Return only JSON matching this schema:\n"
                f"{json.dumps(schema, indent=2)}\n\n"
                f"Context:\n{json.dumps(context, indent=2)}"
            )

    @staticmethod
    def _extract_json(response: str) -> Dict[str, Any]:
            """Extract a JSON object from a response that may contain code fences."""
            text = response.strip()
            if text.startswith("```"):
                lines = text.splitlines()
                if lines and lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                text = "\n".join(lines).strip()

            try:
                payload = json.loads(text)
            except json.JSONDecodeError as exc:
                raise LLMResponseError("The LLM response is not valid JSON.") from exc
            if not isinstance(payload, dict):
                raise LLMResponseError("The LLM response must be a JSON object.")
            return payload

    @classmethod
    def _parse_response(
            cls,
            response: str,
            bundle: ScenarioBundle,
            graph: nx.DiGraph,
            source_evidence: Sequence[ObservedEvidence],
            blast_radius: BlastRadiusReport,
    ) -> InvestigationReport:
            """Parse and validate an LLM response into the existing report schema."""
            payload = cls._extract_json(response)
            root_cause = payload.get("root_cause")
            if not isinstance(root_cause, dict):
                raise LLMResponseError("The LLM response is missing root_cause.")

            service = root_cause.get("service")
            fault_type = root_cause.get("fault_type")
            explanation = root_cause.get("explanation")
            confidence = root_cause.get("confidence")
            summary = payload.get("investigation_summary")
            supporting_ids = root_cause.get("supporting_evidence_ids")
            contradictory_ids = root_cause.get("contradictory_evidence_ids", [])
            gap_payloads = payload.get("evidence_gaps")
            recommendations = payload.get("recovery_recommendations")

            if not all(isinstance(value, str) and value.strip() for value in (
                service,
                fault_type,
                explanation,
                summary,
            )):
                raise LLMResponseError("The LLM returned incomplete root-cause text.")
            if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
                raise LLMResponseError("The LLM returned an invalid confidence score.")
            if not 0.0 <= float(confidence) <= 1.0:
                raise LLMResponseError("The LLM confidence score is outside 0 to 1.")
            if not isinstance(supporting_ids, list) or not supporting_ids:
                raise LLMResponseError("The LLM did not provide supporting evidence.")
            if not all(isinstance(item, str) and item for item in supporting_ids):
                raise LLMResponseError("Supporting evidence IDs must be strings.")
            if not isinstance(contradictory_ids, list) or not all(
                isinstance(item, str) and item for item in contradictory_ids
            ):
                raise LLMResponseError("Contradictory evidence IDs must be strings.")
            if not isinstance(gap_payloads, list) or not gap_payloads:
                raise LLMResponseError("The LLM did not provide evidence gaps.")
            if not isinstance(recommendations, list) or not recommendations:
                raise LLMResponseError("The LLM did not provide recovery recommendations.")
            if not all(isinstance(item, str) and item.strip() for item in recommendations):
                raise LLMResponseError("Recovery recommendations must be strings.")

            evidence_gaps: List[EvidenceGap] = []
            for item in gap_payloads:
                if not isinstance(item, dict):
                    raise LLMResponseError("Evidence gaps must be JSON objects.")
                gap = EvidenceGap(
                    gap_id=item.get("gap_id"),
                    kind=item.get("kind"),
                    service=item.get("service"),
                    description=item.get("description"),
                    impact_on_confidence=item.get("impact_on_confidence"),
                )
                if (
                    not gap.gap_id
                    or gap.kind not in {"Contradictory", "Missing"}
                    or not gap.service
                    or not gap.description
                    or not gap.impact_on_confidence
                ):
                    raise LLMResponseError("The LLM returned an incomplete evidence gap.")
                evidence_gaps.append(gap)

            first_failing = (
                blast_radius.initial_failing_service
                or identify_initial_failing_service(bundle, graph)
                or "Unknown"
            )
            propagation_paths = MockInvestigationService._build_propagation_paths(
                graph=graph,
                first_failing=first_failing,
                services=bundle.services,
            )
            hypothesis = InvestigationHypothesis(
                hypothesis_id="HYP-LLM-001",
                rank=1,
                suspected_service=service,
                fault_type=fault_type,
                confidence=float(confidence),
                hypothesis_statement=explanation,
                supporting_evidence_ids=list(supporting_ids),
                contradictory_evidence_ids=list(contradictory_ids),
                is_simulated=False,
            )
            return InvestigationReport(
                scenario_id=bundle.incident.scenario_id,
                incident=bundle.incident,
                first_failing_service=first_failing,
                likely_root_cause=f"{service} — {fault_type}",
                confidence_score=float(confidence),
                investigation_summary=summary,
                propagation_paths=propagation_paths,
                observed_evidence=list(source_evidence),
                hypotheses=[hypothesis],
                evidence_gaps=evidence_gaps,
                is_simulated_data=True,
                generation_mode="llm",
                recovery_recommendations=list(recommendations),
            )

    @staticmethod
    def _build_scenario_findings(
            bundle: ScenarioBundle,
            first_failing: str,
            ranked_causes: List[RootCauseCandidate],
    ) -> tuple[
            List[ObservedEvidence],
            List[EvidenceGap],
            List[InvestigationHypothesis],
    ]:
        """Build deterministic findings for scenarios not handled by the mock."""
        scenario_id = bundle.incident.scenario_id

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
        return LLMInvestigationService._synthesize_fallback_findings(
            bundle, first_failing, ranked_causes
        )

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

