"""Tests for the Root Cause Investigation service and Streamlit page."""

from dataclasses import asdict
import json
from pathlib import Path
import unittest

from streamlit.testing.v1 import AppTest

from causallens.models.schemas import (
    IncidentSummary,
    RootCauseCandidate,
    ScenarioBundle,
    ServiceHealth,
)
from causallens.services.investigation_service import MockInvestigationService
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.ui.sidebar import SCENARIO_STATE_KEY

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOME_PAGE = str(PROJECT_ROOT / "app.py")
GRAPH_PAGE = str(PROJECT_ROOT / "pages" / "1_Service_Dependency_Graph.py")
INVESTIGATION_PAGE = str(
    PROJECT_ROOT / "pages" / "2_Root_Cause_Investigation.py"
)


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

