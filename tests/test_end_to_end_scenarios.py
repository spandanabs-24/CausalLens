"""End-to-end validation across all scenarios and approval isolation."""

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


class TestEndToEndScenariosAndIsolation(unittest.TestCase):
    """Verify full workflow per scenario and zero approval state leakage."""

    def test_end_to_end_flow_and_no_stale_approval_leakage(self) -> None:
        scenarios = [
            (
                "Payment DB Lock Cascade (Order Flow)",
                "order-payment-db-cascade",
                "Payment DB",
                "3",
                "REC-101",
                "approve",
                "1/3 Approved",
                "2 Pending, 0 Rejected",
            ),
            (
                "Checkout Latency Cascade",
                "checkout-latency-cascade",
                "payment-db",
                "3",
                "REC-201",
                "reject",
                "0/3 Approved",
                "2 Pending, 1 Rejected",
            ),
            (
                "Auth Service Memory Pressure",
                "auth-memory-leak",
                "auth-service",
                "2",
                "REC-301",
                "approve",
                "1/3 Approved",
                "2 Pending, 0 Rejected",
            ),
        ]

        at = AppTest.from_file(HOME_PAGE).run(timeout=20)
        self.assertFalse(at.exception)

        for (
            title,
            scenario_id,
            expected_root,
            expected_downstream,
            rec_id,
            action,
            expected_approval_val,
            expected_approval_delta,
        ) in scenarios:
            with self.subTest(scenario_id=scenario_id):
                # 1. Select scenario on homepage.
                at = at.sidebar.selectbox(key="home_scenario_selector").select(
                    title
                ).run(timeout=20)
                self.assertEqual(at.session_state[SCENARIO_STATE_KEY], scenario_id)

                # 2. Verify Dependency Graph page.
                at_graph = at.switch_page(GRAPH_PAGE).run(timeout=20)
                self.assertFalse(at_graph.exception)
                self.assertEqual(at_graph.metric[2].value, expected_root)

                # 3. Verify Root Cause Investigation page.
                at_inv = at_graph.switch_page(INVESTIGATION_PAGE).run(timeout=20)
                self.assertFalse(at_inv.exception)
                self.assertEqual(at_inv.metric[1].value, expected_root)
                self.assertGreater(len(at_inv.dataframe[0].value), 0)

                # 4. Verify Blast Radius Analysis page.
                at_blast = at_inv.switch_page(BLAST_RADIUS_PAGE).run(timeout=20)
                self.assertFalse(at_blast.exception)
                self.assertEqual(at_blast.metric[0].value, expected_root)
                self.assertEqual(at_blast.metric[3].value, expected_downstream)

                # 5. Verify Recovery Recommendations page.
                at_rec = at_blast.switch_page(RECOVERY_PAGE).run(timeout=20)
                self.assertFalse(at_rec.exception)
                self.assertEqual(len(at_rec.button), 0)
                self.assertEqual(len(at_rec.dataframe[0].value), 3)

                # 6. Verify Approval Workflow starts clean (3 Pending) for this scenario.
                at_app = at_rec.switch_page(APPROVAL_PAGE).run(timeout=20)
                self.assertFalse(at_app.exception)
                self.assertEqual(at_app.metric[1].value, "3")
                self.assertEqual(at_app.metric[2].value, "0")
                self.assertEqual(at_app.metric[3].value, "0")

                btn_prefix = "approve_btn" if action == "approve" else "reject_btn"
                at_app.button(
                    key=f"{btn_prefix}_{scenario_id}_{rec_id}"
                ).click().run(timeout=20)
                self.assertFalse(at_app.exception)

                # 7. Verify Homepage reflects updated approval status for this scenario.
                at = at_app.switch_page(HOME_PAGE).run(timeout=20)
                self.assertFalse(at.exception)
                self.assertEqual(at.metric[4].value, expected_approval_val)
                self.assertEqual(at.metric[4].delta, expected_approval_delta)

        # 8. Switch back to first scenario and verify its prior decision remained isolated.
        at = at.sidebar.selectbox(key="home_scenario_selector").select(
            "Payment DB Lock Cascade (Order Flow)"
        ).run(timeout=20)
        self.assertEqual(at.metric[4].value, "1/3 Approved")
        self.assertEqual(at.metric[4].delta, "2 Pending, 0 Rejected")


if __name__ == "__main__":
    unittest.main()

