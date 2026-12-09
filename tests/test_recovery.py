"""Unit and Streamlit AppTest tests for Recovery Recommendations."""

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
from causallens.services.recovery_service import MockRecoveryService
from causallens.ui.sidebar import SCENARIO_STATE_KEY

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOME_PAGE = str(PROJECT_ROOT / "app.py")
BLAST_RADIUS_PAGE = str(PROJECT_ROOT / "pages" / "3_Blast_Radius_Analysis.py")
RECOVERY_PAGE = str(PROJECT_ROOT / "pages" / "4_Recovery_Recommendations.py")


class TestRecoveryService(unittest.TestCase):
    """Unit tests for MockRecoveryService across all scenarios."""

    def setUp(self) -> None:
        self.provider = MockCausalLensProvider()
        self.investigation_service = MockInvestigationService(self.provider)
        self.recovery_service = MockRecoveryService(
            data_provider=self.provider,
            investigation_service=self.investigation_service,
        )

    def test_all_mock_scenarios_generate_valid_advisory_recommendations(self) -> None:
        scenarios = self.recovery_service.list_scenarios()
        self.assertGreaterEqual(len(scenarios), 3)

        for incident in scenarios:
            with self.subTest(scenario_id=incident.scenario_id):
                bundle = self.provider.get_scenario_bundle(incident.scenario_id)
                inv = self.investigation_service.investigate(incident.scenario_id)
                report = self.recovery_service.recommend(incident.scenario_id)

                self.assertEqual(report.scenario_id, incident.scenario_id)
                self.assertTrue(report.is_simulated_data)
                self.assertTrue(report.advisory_only)
                self.assertEqual(
                    report.generation_mode, "simulated_deterministic_no_llm"
                )
                self.assertTrue(report.summary)

                # Multiple relevant recommendation types per scenario.
                self.assertGreaterEqual(len(report.recommendations), 2)
                action_types = {r.action_type for r in report.recommendations}
                self.assertGreaterEqual(len(action_types), 2)

                # Unique recommendation IDs.
                rec_ids = [r.recommendation_id for r in report.recommendations]
                self.assertEqual(len(rec_ids), len(set(rec_ids)))

                valid_services = {svc.service for svc in bundle.services}
                valid_evidence_refs = {
                    ev.evidence_id for ev in inv.observed_evidence
                } | {hyp.hypothesis_id for hyp in inv.hypotheses}

                for rec in report.recommendations:
                    self.assertTrue(rec.title)
                    self.assertTrue(rec.explanation)
                    self.assertTrue(rec.suggested_action)
                    self.assertTrue(rec.expected_benefit)
                    self.assertTrue(rec.risk_and_side_effects)
                    self.assertGreater(rec.confidence, 0.0)
                    self.assertLessEqual(rec.confidence, 1.0)
                    self.assertTrue(rec.is_simulated)

                    self.assertGreater(len(rec.affected_services), 0)
                    for svc in rec.affected_services:
                        self.assertIn(svc, valid_services)

                    self.assertGreater(len(rec.evidence_references), 0)
                    for ref in rec.evidence_references:
                        self.assertIn(ref, valid_evidence_refs)

                # JSON serialization compatibility check (FastAPI / LLM ready).
                serialized = json.dumps(asdict(report))
                self.assertIn(incident.scenario_id, serialized)

    def test_isolated_fallback_scenario_avoids_unsupported_traffic_isolation(self) -> None:
        isolated_bundle = ScenarioBundle(
            incident=IncidentSummary(
                scenario_id="isolated-batch-job",
                title="Isolated Batch Failure",
                severity="Low",
                affected_endpoint="INTERNAL /batch/run",
                impacted_services_count=1,
                mean_detection_time_sec=10,
                top_root_cause="batch-worker (OOMKilled)",
                top_confidence=0.90,
                description="Batch worker exited with OOM; no downstream callers.",
            ),
            root_causes=[
                RootCauseCandidate(
                    rank=1,
                    service="batch-worker",
                    fault_type="OOMKilled",
                    confidence=0.90,
                    explanation="Process exceeded memory limit.",
                )
            ],
            services=[
                ServiceHealth(
                    service="batch-worker",
                    status="Critical",
                    latency_p95_ms=0.0,
                    error_rate_pct=100.0,
                    cpu_pct=95.0,
                    upstream_dependencies=[],
                )
            ],
            telemetry=[],
        )

        report = self.recovery_service.recommend_bundle(isolated_bundle)
        self.assertEqual(report.total_affected_services, 0)
        action_types = {r.action_type for r in report.recommendations}
        self.assertNotIn("Traffic Isolation", action_types)
        self.assertTrue({"Restart", "Rollback"}.issubset(action_types))


class TestRecoveryPageUI(unittest.TestCase):
    """Streamlit AppTest tests for Recovery Recommendations page."""

    def test_recovery_page_renders_all_scenarios_and_no_execution_buttons(self) -> None:
        at = AppTest.from_file(RECOVERY_PAGE).run(timeout=20)
        self.assertFalse(at.exception)
        self.assertEqual(len(at.error), 0)
        self.assertEqual(at.title[0].value, "Recovery Recommendations")
        self.assertEqual(
            at.session_state[SCENARIO_STATE_KEY], "order-payment-db-cascade"
        )
        # Advisory banner + overview table + no execution/approval buttons.
        self.assertGreaterEqual(len(at.warning), 1)
        self.assertEqual(len(at.dataframe), 1)
        self.assertEqual(len(at.button), 0)

        for title, expected_id in [
            ("Checkout Latency Cascade", "checkout-latency-cascade"),
            ("Auth Service Memory Pressure", "auth-memory-leak"),
        ]:
            at.sidebar.selectbox(
                key="recovery_recommendations_scenario_selector"
            ).select(title).run(timeout=20)
            self.assertFalse(at.exception)
            self.assertEqual(len(at.error), 0)
            self.assertEqual(at.session_state[SCENARIO_STATE_KEY], expected_id)

    def test_recovery_page_syncs_with_home_and_blast_radius(self) -> None:
        at_home = AppTest.from_file(HOME_PAGE).run(timeout=20)
        at_home.sidebar.selectbox(key="home_scenario_selector").select(
            "Auth Service Memory Pressure"
        ).run(timeout=20)

        at_rec = at_home.switch_page(RECOVERY_PAGE).run(timeout=20)
        self.assertFalse(at_rec.exception)
        self.assertEqual(
            at_rec.sidebar.selectbox(
                key="recovery_recommendations_scenario_selector"
            ).value,
            "Auth Service Memory Pressure",
        )
        self.assertEqual(
            at_rec.subheader[0].value, "Incident: Auth Service Memory Pressure"
        )

        at_rec.sidebar.selectbox(
            key="recovery_recommendations_scenario_selector"
        ).select("Checkout Latency Cascade").run(timeout=20)
        at_blast = at_rec.switch_page(BLAST_RADIUS_PAGE).run(timeout=20)
        self.assertFalse(at_blast.exception)
        self.assertEqual(
            at_blast.sidebar.selectbox(
                key="blast_radius_scenario_selector"
            ).value,
            "Checkout Latency Cascade",
        )


if __name__ == "__main__":
    unittest.main()

