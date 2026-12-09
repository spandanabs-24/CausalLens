"""Tests for the Root Cause Investigation service and Streamlit page."""

from dataclasses import asdict, replace
import json
from pathlib import Path
import unittest

from streamlit.testing.v1 import AppTest

from causallens.models.schemas import (
    IncidentSummary,
    RootCauseCandidate,
    ScenarioBundle,
    ServiceHealth,
    ServiceLogEntry,
    SimulatedRequestTrace,
)
from causallens.services.blast_radius_service import BlastRadiusService
from causallens.services.investigation_service import (
    EvidenceValidationError,
    LLMInvestigationService,
    LLMUnavailableError,
    MockInvestigationService,
    build_evidence_from_logs_and_traces,
    validate_evidence_references,
)
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.ui.sidebar import SCENARIO_STATE_KEY

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOME_PAGE = str(PROJECT_ROOT / "app.py")
GRAPH_PAGE = str(PROJECT_ROOT / "pages" / "1_Service_Dependency_Graph.py")
INVESTIGATION_PAGE = str(
    PROJECT_ROOT / "pages" / "2_Root_Cause_Investigation.py"
)


class _EvidenceProvider:
    """Minimal provider exposing a bundle, logs, and traces."""

    def __init__(
        self,
        bundle: ScenarioBundle,
        logs: list[ServiceLogEntry],
        traces: list[SimulatedRequestTrace],
    ) -> None:
        self.bundle = bundle
        self.logs = logs
        self.traces = traces

    def list_scenarios(self) -> list[IncidentSummary]:
        return [self.bundle.incident]

    def get_scenario_bundle(self, scenario_id: str) -> ScenarioBundle:
        if scenario_id != self.bundle.incident.scenario_id:
            raise KeyError(scenario_id)
        return self.bundle

    def get_logs(self, scenario_id: str) -> list[ServiceLogEntry]:
        if scenario_id != self.bundle.incident.scenario_id:
            raise KeyError(scenario_id)
        return list(self.logs)

    def get_traces(self, scenario_id: str) -> list[SimulatedRequestTrace]:
        if scenario_id != self.bundle.incident.scenario_id:
            raise KeyError(scenario_id)
        return list(self.traces)


class _FakeLLMClient:
    def __init__(self, response: str | None = None, error: Exception | None = None):
        self.response = response
        self.error = error
        self.prompt = ""

    def generate(self, prompt: str) -> str:
        self.prompt = prompt
        if self.error:
            raise self.error
        if self.response is None:
            raise AssertionError("A fake LLM response was not configured.")
        return self.response


def _evidence_bundle() -> tuple[
    ScenarioBundle,
    list[ServiceLogEntry],
    list[SimulatedRequestTrace],
]:
    bundle = ScenarioBundle(
        incident=IncidentSummary(
            scenario_id="evidence-integration",
            title="Database Failure",
            severity="Critical",
            affected_endpoint="POST /orders",
            impacted_services_count=2,
            mean_detection_time_sec=10,
            top_root_cause="Payment DB (Lock Contention)",
            top_confidence=0.90,
            description="A database failure propagated to an API.",
        ),
        root_causes=[
            RootCauseCandidate(
                rank=1,
                service="Payment DB",
                fault_type="Lock Contention",
                confidence=0.90,
                explanation="Database lock contention caused the failure.",
            )
        ],
        services=[
            ServiceHealth(
                service="Order API",
                status="Degraded",
                latency_p95_ms=900.0,
                error_rate_pct=8.0,
                cpu_pct=55.0,
                upstream_dependencies=["Payment DB"],
            ),
            ServiceHealth(
                service="Payment DB",
                status="Critical",
                latency_p95_ms=1200.0,
                error_rate_pct=15.0,
                cpu_pct=92.0,
                upstream_dependencies=[],
            ),
        ],
        telemetry=[],
    )
    logs = [
        ServiceLogEntry(
            timestamp="2026-12-09T09:00:01Z",
            level="ERROR",
            service="Payment DB",
            event="db.lock_timeout",
            message="Database lock timeout exceeded.",
            request_id="req-001-db",
            trace_id="trace-001",
            scenario_id=bundle.incident.scenario_id,
            status="ERROR",
            latency_ms=1200.0,
            error_details={"root_origin": "Payment DB"},
        ),
        ServiceLogEntry(
            timestamp="2026-12-09T09:00:02Z",
            level="ERROR",
            service="Order API",
            event="db.call_timeout",
            message="Payment DB call timed out.",
            request_id="req-001-api",
            trace_id="trace-001",
            scenario_id=bundle.incident.scenario_id,
            status="TIMEOUT",
            latency_ms=900.0,
            error_details={"failed_dependency": "Payment DB"},
        ),
    ]
    traces = [
        SimulatedRequestTrace(
            trace_id="trace-001",
            window="09:00",
            entry_service="Order API",
            overall_status="ERROR",
            total_latency_ms=1200.0,
            service_request_ids={
                "Order API": "req-001-api",
                "Payment DB": "req-001-db",
            },
            failed_services=["Order API", "Payment DB"],
        )
    ]
    return bundle, logs, traces


class TestInvestigationService(unittest.TestCase):
    """Unit tests for MockInvestigationService across all mock scenarios."""

    def setUp(self) -> None:
        self.provider = MockCausalLensProvider()
        self.service = MockInvestigationService(data_provider=self.provider)

    def test_all_mock_scenarios_produce_valid_investigation_reports(self) -> None:
        scenarios = self.service.list_scenarios()
        self.assertGreaterEqual(len(scenarios), 3)

        expected_first_failures = {
            "order-payment-db-cascade": "Payment DB",
            "checkout-latency-cascade": "payment-db",
            "auth-memory-leak": "auth-service",
        }

        for incident in scenarios:
            with self.subTest(scenario_id=incident.scenario_id):
                report = self.service.investigate(incident.scenario_id)

                self.assertEqual(report.scenario_id, incident.scenario_id)
                self.assertEqual(report.incident.severity, incident.severity)
                self.assertEqual(
                    report.first_failing_service,
                    expected_first_failures[incident.scenario_id],
                )
                self.assertTrue(report.likely_root_cause)
                self.assertGreater(report.confidence_score, 0.0)
                self.assertLessEqual(report.confidence_score, 1.0)
                self.assertTrue(report.investigation_summary)
                self.assertTrue(report.is_simulated_data)
                self.assertEqual(
                    report.generation_mode, "simulated_deterministic_no_llm"
                )

                # Propagation paths must start from the first failing service.
                self.assertGreater(len(report.propagation_paths), 0)
                for prop in report.propagation_paths:
                    self.assertEqual(prop.path[0], report.first_failing_service)
                    self.assertTrue(prop.mechanism)

                # Evidence IDs must be present, unique, and valid across hypotheses.
                self.assertGreater(len(report.observed_evidence), 0)
                ev_ids = [ev.evidence_id for ev in report.observed_evidence]
                self.assertEqual(len(ev_ids), len(set(ev_ids)))
                ev_id_set = set(ev_ids)

                # Contradictory/missing evidence items must be present with unique IDs.
                self.assertGreater(len(report.evidence_gaps), 0)
                gap_ids = [gap.gap_id for gap in report.evidence_gaps]
                self.assertEqual(len(gap_ids), len(set(gap_ids)))
                contradictory_ids = {
                    gap.gap_id
                    for gap in report.evidence_gaps
                    if gap.kind == "Contradictory"
                }

                self.assertGreater(len(report.hypotheses), 0)
                for hyp in report.hypotheses:
                    self.assertTrue(hyp.is_simulated)
                    self.assertGreater(len(hyp.supporting_evidence_ids), 0)
                    for eid in hyp.supporting_evidence_ids:
                        self.assertIn(eid, ev_id_set)
                    for gid in hyp.contradictory_evidence_ids:
                        self.assertIn(gid, contradictory_ids)

                # FastAPI JSON serialization compatibility check.
                serialized = json.dumps(asdict(report))
                self.assertIn(incident.scenario_id, serialized)

    def test_generic_bundle_fallback_synthesizes_valid_evidence_ids(self) -> None:
        custom_bundle = ScenarioBundle(
            incident=IncidentSummary(
                scenario_id="custom-cache-miss",
                title="Custom Cache Stampede",
                severity="High",
                affected_endpoint="GET /catalog",
                impacted_services_count=2,
                mean_detection_time_sec=12,
                top_root_cause="redis-cache (Eviction Storm)",
                top_confidence=0.82,
                description="Simulated cache eviction spike.",
            ),
            root_causes=[
                RootCauseCandidate(
                    rank=1,
                    service="redis-cache",
                    fault_type="Eviction Storm",
                    confidence=0.82,
                    explanation="Cache hit ratio dropped sharply.",
                    evidence_signals=["hit_ratio=12%"],
                )
            ],
            services=[
                ServiceHealth(
                    service="catalog-api",
                    status="Degraded",
                    latency_p95_ms=420.0,
                    error_rate_pct=4.5,
                    cpu_pct=40.0,
                    upstream_dependencies=["redis-cache"],
                ),
                ServiceHealth(
                    service="redis-cache",
                    status="Critical",
                    latency_p95_ms=260.0,
                    error_rate_pct=9.0,
                    cpu_pct=88.0,
                    upstream_dependencies=[],
                ),
            ],
            telemetry=[],
        )

        report = self.service.investigate_bundle(custom_bundle)
        self.assertEqual(report.first_failing_service, "redis-cache")
        self.assertEqual(
            report.propagation_paths[0].path,
            ["redis-cache", "catalog-api"],
        )
        ev_ids = {ev.evidence_id for ev in report.observed_evidence}
        self.assertTrue(
            all(
                eid in ev_ids
                for hyp in report.hypotheses
                for eid in hyp.supporting_evidence_ids
            )
        )

    def test_logs_and_traces_are_used_for_graph_and_evidence(self) -> None:
        bundle, logs, traces = _evidence_bundle()
        provider = _EvidenceProvider(bundle, logs, traces)

        report = MockInvestigationService(provider).investigate(
            bundle.incident.scenario_id
        )

        self.assertEqual(report.first_failing_service, "Payment DB")
        source_ids = {
            item.evidence_id
            for item in build_evidence_from_logs_and_traces(logs, traces)
        }
        report_ids = {item.evidence_id for item in report.observed_evidence}
        self.assertTrue(source_ids.issubset(report_ids))
        self.assertEqual(
            {"Log", "Trace"},
            {
                item.signal_type
                for item in report.observed_evidence
                if item.evidence_id in source_ids
            },
        )

    def test_evidence_validator_rejects_unknown_references(self) -> None:
        bundle, logs, traces = _evidence_bundle()
        provider = _EvidenceProvider(bundle, logs, traces)
        report = MockInvestigationService(provider).investigate(
            bundle.incident.scenario_id
        )
        invalid_report = replace(
            report,
            hypotheses=[
                replace(
                    report.hypotheses[0],
                    supporting_evidence_ids=["EV-FABRICATED"],
                )
            ],
        )

        with self.assertRaises(EvidenceValidationError):
            validate_evidence_references(invalid_report)

    def test_llm_response_parsing_and_blast_radius_context(self) -> None:
        bundle, logs, traces = _evidence_bundle()
        provider = _EvidenceProvider(bundle, logs, traces)
        source_evidence = build_evidence_from_logs_and_traces(logs, traces)
        response = json.dumps(
            {
                "root_cause": {
                    "service": "Payment DB",
                    "fault_type": "Lock Contention",
                    "explanation": "The database lock timeout preceded API failures.",
                    "confidence": 0.92,
                    "supporting_evidence_ids": [
                        source_evidence[0].evidence_id
                    ],
                    "contradictory_evidence_ids": [],
                },
                "investigation_summary": "The database was the first failing component.",
                "evidence_gaps": [
                    {
                        "gap_id": "GAP-LLM-001",
                        "kind": "Missing",
                        "service": "Payment DB",
                        "description": "The blocking SQL statement is unavailable.",
                        "impact_on_confidence": "Exact statement remains unconfirmed.",
                    }
                ],
                "recovery_recommendations": [
                    "Release blocked database transactions."
                ],
            }
        )
        client = _FakeLLMClient(response=response)
        service = LLMInvestigationService(
            provider,
            llm_client=client,
            blast_radius_service=BlastRadiusService(provider),
        )

        report = service.investigate(bundle.incident.scenario_id)

        self.assertEqual(report.generation_mode, "llm")
        self.assertEqual(report.confidence_score, 0.92)
        self.assertEqual(
            report.recovery_recommendations,
            ["Release blocked database transactions."],
        )
        self.assertIn('"direct_affected_services": [', client.prompt)
        self.assertIn('"dependency_paths":', client.prompt)
        json.dumps(asdict(report))

    def test_llm_unavailable_falls_back_without_fabricated_evidence(self) -> None:
        bundle, logs, traces = _evidence_bundle()
        provider = _EvidenceProvider(bundle, logs, traces)
        client = _FakeLLMClient(
            error=LLMUnavailableError("LLM endpoint unavailable")
        )
        service = LLMInvestigationService(
            provider,
            llm_client=client,
            blast_radius_service=BlastRadiusService(provider),
        )

        report = service.investigate(bundle.incident.scenario_id)

        self.assertEqual(
            report.generation_mode, "simulated_deterministic_no_llm"
        )
        self.assertEqual(report.first_failing_service, "Payment DB")
        self.assertIn("LLM endpoint unavailable", service.last_fallback_reason)
        self.assertNotIn(
            "EV-FABRICATED",
            [item.evidence_id for item in report.observed_evidence],
        )

    def test_malformed_llm_response_falls_back(self) -> None:
        bundle, logs, traces = _evidence_bundle()
        provider = _EvidenceProvider(bundle, logs, traces)
        service = LLMInvestigationService(
            provider,
            llm_client=_FakeLLMClient(response="not valid JSON"),
            blast_radius_service=BlastRadiusService(provider),
        )

        report = service.investigate(bundle.incident.scenario_id)

        self.assertEqual(
            report.generation_mode, "simulated_deterministic_no_llm"
        )
        self.assertIn("not valid JSON", service.last_fallback_reason)

    def test_invalid_llm_evidence_is_rejected_and_falls_back(self) -> None:
        bundle, logs, traces = _evidence_bundle()
        provider = _EvidenceProvider(bundle, logs, traces)
        response = json.dumps(
            {
                "root_cause": {
                    "service": "Payment DB",
                    "fault_type": "Lock Contention",
                    "explanation": "Fabricated evidence was cited.",
                    "confidence": 0.90,
                    "supporting_evidence_ids": ["EV-FABRICATED"],
                    "contradictory_evidence_ids": [],
                },
                "investigation_summary": "Invalid response.",
                "evidence_gaps": [
                    {
                        "gap_id": "GAP-LLM-001",
                        "kind": "Missing",
                        "service": "Payment DB",
                        "description": "Missing SQL details.",
                        "impact_on_confidence": "Exact statement is unknown.",
                    }
                ],
                "recovery_recommendations": ["Investigate database locks."],
            }
        )
        service = LLMInvestigationService(
            provider,
            llm_client=_FakeLLMClient(response=response),
            blast_radius_service=BlastRadiusService(provider),
        )

        report = service.investigate(bundle.incident.scenario_id)

        self.assertEqual(
            report.generation_mode, "simulated_deterministic_no_llm"
        )
        self.assertNotIn(
            "EV-FABRICATED",
            [item.evidence_id for item in report.observed_evidence],
        )


class TestInvestigationPageUI(unittest.TestCase):
    """Streamlit AppTest integration tests for Root Cause Investigation page."""

    def test_investigation_page_renders_all_scenarios(self) -> None:
        at = AppTest.from_file(INVESTIGATION_PAGE).run(timeout=20)
        self.assertFalse(at.exception)
        self.assertEqual(len(at.error), 0)
        self.assertEqual(at.title[0].value, "Root Cause Investigation")
        self.assertEqual(
            at.session_state[SCENARIO_STATE_KEY], "order-payment-db-cascade"
        )
        self.assertEqual(len(at.dataframe), 2)

        for title, expected_id in [
            ("Checkout Latency Cascade", "checkout-latency-cascade"),
            ("Auth Service Memory Pressure", "auth-memory-leak"),
        ]:
            at.sidebar.selectbox(
                key="root_cause_investigation_scenario_selector"
            ).select(title).run(timeout=20)
            self.assertFalse(at.exception)
            self.assertEqual(len(at.error), 0)
            self.assertEqual(at.session_state[SCENARIO_STATE_KEY], expected_id)

    def test_investigation_page_syncs_with_home_and_graph_pages(self) -> None:
        at_home = AppTest.from_file(HOME_PAGE).run(timeout=20)
        self.assertFalse(at_home.exception)

        at_home.sidebar.selectbox(key="home_scenario_selector").select(
            "Auth Service Memory Pressure"
        ).run(timeout=20)
        self.assertEqual(
            at_home.session_state[SCENARIO_STATE_KEY], "auth-memory-leak"
        )

        at_inv = at_home.switch_page(INVESTIGATION_PAGE).run(timeout=20)
        self.assertFalse(at_inv.exception)
        self.assertEqual(
            at_inv.sidebar.selectbox(
                key="root_cause_investigation_scenario_selector"
            ).value,
            "Auth Service Memory Pressure",
        )
        self.assertEqual(
            at_inv.subheader[0].value, "Incident: Auth Service Memory Pressure"
        )

        at_inv.sidebar.selectbox(
            key="root_cause_investigation_scenario_selector"
        ).select("Checkout Latency Cascade").run(timeout=20)
        at_graph = at_inv.switch_page(GRAPH_PAGE).run(timeout=20)
        self.assertFalse(at_graph.exception)
        self.assertEqual(
            at_graph.sidebar.selectbox(
                key="dependency_graph_scenario_selector"
            ).value,
            "Checkout Latency Cascade",
        )


if __name__ == "__main__":
    unittest.main()

