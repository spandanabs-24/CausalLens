"""Unit and Streamlit AppTest integration tests for Blast Radius Analysis."""

from dataclasses import asdict
import io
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
from causallens.services.blast_radius_service import BlastRadiusService
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.ui.graph_view import build_dependency_figure
from causallens.ui.sidebar import SCENARIO_STATE_KEY

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOME_PAGE = str(PROJECT_ROOT / "app.py")
BLAST_RADIUS_PAGE = str(PROJECT_ROOT / "pages" / "3_Blast_Radius_Analysis.py")
INVESTIGATION_PAGE = str(
    PROJECT_ROOT / "pages" / "2_Root_Cause_Investigation.py"
)


class TestBlastRadiusService(unittest.TestCase):
    """Unit tests for direct/indirect impact and edge-case handling."""

    def setUp(self) -> None:
        self.provider = MockCausalLensProvider()
        self.service = BlastRadiusService(data_provider=self.provider)

    def test_order_payment_cascade_direct_and_indirect_impact(self) -> None:
        report, graph = self.service.analyze_with_graph(
            "order-payment-db-cascade"
        )

        self.assertEqual(report.initial_failing_service, "Payment DB")
        self.assertEqual(report.direct_affected_services, ["Payment Service"])
        self.assertEqual(
            report.indirect_affected_services,
            ["Notification Service", "Order Service"],
        )
        self.assertEqual(report.total_affected_count, 3)
        self.assertEqual(report.unaffected_services, ["Inventory Service"])
        self.assertTrue(report.has_downstream_impact)
        self.assertTrue(report.is_simulated_data)

        items_by_svc = {item.service: item for item in report.impact_items}
        self.assertEqual(items_by_svc["Payment Service"].impact_type, "Direct Impact")
        self.assertEqual(items_by_svc["Payment Service"].hop_distance, 1)
        self.assertEqual(
            items_by_svc["Payment Service"].dependency_paths,
            [["Payment Service", "Payment DB"]],
        )

        self.assertEqual(
            items_by_svc["Notification Service"].impact_type, "Indirect Impact"
        )
        self.assertEqual(items_by_svc["Notification Service"].hop_distance, 2)
        self.assertEqual(
            items_by_svc["Notification Service"].dependency_paths,
            [["Notification Service", "Payment Service", "Payment DB"]],
        )

        self.assertEqual(items_by_svc["Order Service"].impact_type, "Indirect Impact")
        self.assertEqual(items_by_svc["Order Service"].hop_distance, 2)
        self.assertIn(
            ["Order Service", "Payment Service", "Payment DB"],
            items_by_svc["Order Service"].dependency_paths,
        )

        # Graph rendering with direct vs indirect distinction succeeds cleanly.
        fig = build_dependency_figure(
            graph, report.incident.title, distinguish_indirect=True
        )
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        self.assertGreater(buf.tell(), 1000)

        # FastAPI JSON serialization compatibility check.
        serialized = json.dumps(asdict(report))
        self.assertIn("order-payment-db-cascade", serialized)

    def test_checkout_and_auth_scenarios(self) -> None:
        checkout = self.service.analyze("checkout-latency-cascade")
        self.assertEqual(checkout.initial_failing_service, "payment-db")
        self.assertEqual(checkout.direct_affected_services, ["payment-service"])
        self.assertEqual(
            checkout.indirect_affected_services,
            ["api-gateway", "checkout-service"],
        )
        self.assertEqual(checkout.unaffected_services, ["inventory-service"])

        auth = self.service.analyze("auth-memory-leak")
        self.assertEqual(auth.initial_failing_service, "auth-service")
        self.assertEqual(
            auth.direct_affected_services,
            ["api-gateway", "user-profile-service"],
        )
        self.assertEqual(auth.indirect_affected_services, [])
        self.assertEqual(auth.unaffected_services, [])

    def test_no_downstream_impact_handled_gracefully(self) -> None:
        isolated_bundle = ScenarioBundle(
            incident=IncidentSummary(
                scenario_id="isolated-edge-worker",
                title="Isolated Worker Failure",
                severity="Low",
                affected_endpoint="INTERNAL /worker/sync",
                impacted_services_count=1,
                mean_detection_time_sec=9,
                top_root_cause="edge-worker (CrashLoop)",
                top_confidence=0.95,
                description="Standalone batch worker failed with no callers.",
            ),
            root_causes=[
                RootCauseCandidate(
                    rank=1,
                    service="edge-worker",
                    fault_type="CrashLoop",
                    confidence=0.95,
                    explanation="Worker exited with code 137.",
                )
            ],
            services=[
                ServiceHealth(
                    service="edge-worker",
                    status="Critical",
                    latency_p95_ms=0.0,
                    error_rate_pct=100.0,
                    cpu_pct=99.0,
                    upstream_dependencies=["catalog-db"],
                ),
                ServiceHealth(
                    service="catalog-db",
                    status="Healthy",
                    latency_p95_ms=15.0,
                    error_rate_pct=0.0,
                    cpu_pct=20.0,
                    upstream_dependencies=[],
                ),
            ],
            telemetry=[],
        )

        report, graph = BlastRadiusService.analyze_bundle(isolated_bundle)
        self.assertEqual(report.initial_failing_service, "edge-worker")
        self.assertEqual(report.direct_affected_services, [])
        self.assertEqual(report.indirect_affected_services, [])
        self.assertEqual(report.total_affected_count, 0)
        self.assertEqual(report.unaffected_services, ["catalog-db"])
        self.assertFalse(report.has_downstream_impact)
        self.assertEqual(report.impact_items, [])

        fig = build_dependency_figure(
            graph, report.incident.title, distinguish_indirect=True
        )
        buf = io.BytesIO()
        fig.savefig(buf, format="png")
        self.assertGreater(buf.tell(), 1000)


class TestBlastRadiusPageUI(unittest.TestCase):
    """Streamlit AppTest integration tests for Blast Radius Analysis page."""

    def test_blast_radius_page_renders_all_scenarios(self) -> None:
        at = AppTest.from_file(BLAST_RADIUS_PAGE).run(timeout=20)
        self.assertFalse(at.exception)
        self.assertEqual(len(at.error), 0)
        self.assertEqual(at.title[0].value, "Blast Radius Analysis")
        self.assertEqual(
            at.session_state[SCENARIO_STATE_KEY], "order-payment-db-cascade"
        )
        self.assertEqual(len(at.dataframe), 1)

        for title, expected_id in [
            ("Checkout Latency Cascade", "checkout-latency-cascade"),
            ("Auth Service Memory Pressure", "auth-memory-leak"),
        ]:
            at.sidebar.selectbox(
                key="blast_radius_scenario_selector"
            ).select(title).run(timeout=20)
            self.assertFalse(at.exception)
            self.assertEqual(len(at.error), 0)
            self.assertEqual(at.session_state[SCENARIO_STATE_KEY], expected_id)

    def test_blast_radius_syncs_scenario_state_with_other_pages(self) -> None:
        at_home = AppTest.from_file(HOME_PAGE).run(timeout=20)
        at_home.sidebar.selectbox(key="home_scenario_selector").select(
            "Checkout Latency Cascade"
        ).run(timeout=20)

        at_blast = at_home.switch_page(BLAST_RADIUS_PAGE).run(timeout=20)
        self.assertFalse(at_blast.exception)
        self.assertEqual(
            at_blast.sidebar.selectbox(
                key="blast_radius_scenario_selector"
            ).value,
            "Checkout Latency Cascade",
        )
        self.assertEqual(
            at_blast.subheader[0].value, "Incident: Checkout Latency Cascade"
        )

        at_blast.sidebar.selectbox(key="blast_radius_scenario_selector").select(
            "Auth Service Memory Pressure"
        ).run(timeout=20)
        at_inv = at_blast.switch_page(INVESTIGATION_PAGE).run(timeout=20)
        self.assertFalse(at_inv.exception)
        self.assertEqual(
            at_inv.sidebar.selectbox(
                key="root_cause_investigation_scenario_selector"
            ).value,
            "Auth Service Memory Pressure",
        )


if __name__ == "__main__":
    unittest.main()

