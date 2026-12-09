"""Integration tests for the integrated CausalLens homepage dashboard."""

from pathlib import Path
import unittest

from streamlit.testing.v1 import AppTest

from causallens.ui.sidebar import SCENARIO_STATE_KEY

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOME_PAGE = str(PROJECT_ROOT / "app.py")
GRAPH_PAGE = str(PROJECT_ROOT / "pages" / "1_Service_Dependency_Graph.py")
INVESTIGATION_PAGE = str(
    PROJECT_ROOT / "pages" / "2_Root_Cause_Investigation.py"
)
BLAST_RADIUS_PAGE = str(PROJECT_ROOT / "pages" / "3_Blast_Radius_Analysis.py")
RECOVERY_PAGE = str(PROJECT_ROOT / "pages" / "4_Recovery_Recommendations.py")
APPROVAL_PAGE = str(PROJECT_ROOT / "pages" / "5_Human_Approval_Workflow.py")


class TestHomepageDashboardIntegration(unittest.TestCase):
    """Verify homepage KPIs, workflow overview, navigation, and cross-page sync."""

    def test_homepage_metrics_and_sections_for_all_scenarios(self) -> None:
        expected_by_title = {
            "Payment DB Lock Cascade (Order Flow)": {
                "scenario_id": "order-payment-db-cascade",
                "severity": "Critical",
                "root_service": "Payment DB",
                "downstream": "3",
                "rec_count": "3",
                "approval": "0/3 Approved",
            },
            "Checkout Latency Cascade": {
                "scenario_id": "checkout-latency-cascade",
                "severity": "Critical",
                "root_service": "payment-db",
                "downstream": "3",
                "rec_count": "3",
                "approval": "0/3 Approved",
            },
            "Auth Service Memory Pressure": {
                "scenario_id": "auth-memory-leak",
                "severity": "High",
                "root_service": "auth-service",
                "downstream": "2",
                "rec_count": "3",
                "approval": "0/3 Approved",
            },
        }

        at = AppTest.from_file(HOME_PAGE).run(timeout=20)
        self.assertFalse(at.exception)
        self.assertEqual(len(at.error), 0)
        self.assertGreaterEqual(len(at.info), 1)

        subheaders = [s.value for s in at.subheader]
        self.assertIn("Investigation Workflow Overview", subheaders)
        self.assertIn("Explore Investigation Workspace", subheaders)
        self.assertIn("Explainable Root Cause Analysis", subheaders)

        for title, exp in expected_by_title.items():
            with self.subTest(scenario=title):
                at.sidebar.selectbox(key="home_scenario_selector").select(
                    title
                ).run(timeout=20)
                self.assertFalse(at.exception)
                self.assertEqual(
                    at.session_state[SCENARIO_STATE_KEY], exp["scenario_id"]
                )
                self.assertEqual(at.subheader[0].value, f"Incident: {title}")
                self.assertEqual(at.metric[0].value, exp["severity"])
                self.assertEqual(at.metric[1].value, exp["root_service"])
                self.assertEqual(at.metric[2].value, exp["downstream"])
                self.assertEqual(at.metric[3].value, exp["rec_count"])
                self.assertEqual(at.metric[4].value, exp["approval"])

    def test_homepage_reflects_approval_decisions_made_on_approval_page(self) -> None:
        at_home = AppTest.from_file(HOME_PAGE).run(timeout=20)
        self.assertEqual(at_home.metric[4].value, "0/3 Approved")

        at_app = at_home.switch_page(APPROVAL_PAGE).run(timeout=20)
        at_app.button(
            key="approve_btn_order-payment-db-cascade_REC-101"
        ).click().run(timeout=20)
        at_app.button(
            key="reject_btn_order-payment-db-cascade_REC-102"
        ).click().run(timeout=20)

        at_home_back = at_app.switch_page(HOME_PAGE).run(timeout=20)
        self.assertFalse(at_home_back.exception)
        self.assertEqual(at_home_back.metric[4].value, "1/3 Approved")
        self.assertEqual(at_home_back.metric[4].delta, "1 Pending, 1 Rejected")

    def test_scenario_selection_syncs_across_all_six_pages(self) -> None:
        at = AppTest.from_file(HOME_PAGE).run(timeout=20)
        at.sidebar.selectbox(key="home_scenario_selector").select(
            "Checkout Latency Cascade"
        ).run(timeout=20)
        self.assertEqual(
            at.session_state[SCENARIO_STATE_KEY], "checkout-latency-cascade"
        )

        page_checks = [
            (GRAPH_PAGE, "dependency_graph_scenario_selector"),
            (INVESTIGATION_PAGE, "root_cause_investigation_scenario_selector"),
            (BLAST_RADIUS_PAGE, "blast_radius_scenario_selector"),
            (RECOVERY_PAGE, "recovery_recommendations_scenario_selector"),
            (APPROVAL_PAGE, "human_approval_scenario_selector"),
        ]

        current = at
        for page_path, widget_key in page_checks:
            current = current.switch_page(page_path).run(timeout=20)
            self.assertFalse(current.exception)
            self.assertEqual(
                current.session_state[SCENARIO_STATE_KEY],
                "checkout-latency-cascade",
            )
            self.assertEqual(
                current.sidebar.selectbox(key=widget_key).value,
                "Checkout Latency Cascade",
            )

        # Switch scenario on final page and verify homepage updates on return.
        current.sidebar.selectbox(key="human_approval_scenario_selector").select(
            "Auth Service Memory Pressure"
        ).run(timeout=20)
        at_home_final = current.switch_page(HOME_PAGE).run(timeout=20)
        self.assertFalse(at_home_final.exception)
        self.assertEqual(
            at_home_final.session_state[SCENARIO_STATE_KEY], "auth-memory-leak"
        )
        self.assertEqual(
            at_home_final.sidebar.selectbox(key="home_scenario_selector").value,
            "Auth Service Memory Pressure",
        )
        self.assertEqual(
            at_home_final.subheader[0].value,
            "Incident: Auth Service Memory Pressure",
        )


if __name__ == "__main__":
    unittest.main()

