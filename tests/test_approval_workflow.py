"""Unit and Streamlit AppTest tests for the Human Approval Workflow."""

from dataclasses import asdict
import json
from pathlib import Path
import unittest

from streamlit.testing.v1 import AppTest

from causallens.services.approval_service import (
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    MockApprovalService,
)
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.services.recovery_service import MockRecoveryService
from causallens.ui.sidebar import SCENARIO_STATE_KEY

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOME_PAGE = str(PROJECT_ROOT / "app.py")
RECOVERY_PAGE = str(PROJECT_ROOT / "pages" / "4_Recovery_Recommendations.py")
APPROVAL_PAGE = str(PROJECT_ROOT / "pages" / "5_Human_Approval_Workflow.py")


class TestApprovalService(unittest.TestCase):
    """Unit tests for MockApprovalService state transitions and guards."""

    def setUp(self) -> None:
        self.provider = MockCausalLensProvider()
        self.recovery_service = MockRecoveryService(self.provider)
        self.approval_service = MockApprovalService(self.recovery_service)

    def test_initial_records_are_pending_and_json_serializable(self) -> None:
        for incident in self.approval_service.list_scenarios():
            with self.subTest(scenario_id=incident.scenario_id):
                report = self.approval_service.get_workflow_report(
                    incident.scenario_id
                )
                self.assertTrue(report.is_simulated_data)
                self.assertTrue(report.advisory_only)
                self.assertGreater(len(report.records), 0)
                self.assertEqual(report.pending_count, len(report.records))
                self.assertEqual(report.approved_count, 0)
                self.assertEqual(report.rejected_count, 0)

                approval_ids = [r.approval_id for r in report.records]
                self.assertEqual(len(approval_ids), len(set(approval_ids)))

                for rec in report.records:
                    self.assertEqual(rec.status, STATUS_PENDING)
                    self.assertIsNone(rec.reviewer)
                    self.assertIsNone(rec.reviewed_at)
                    self.assertTrue(rec.is_simulated)
                    self.assertTrue(rec.advisory_only)

                serialized = json.dumps(asdict(report))
                self.assertIn(incident.scenario_id, serialized)

    def test_approve_reject_duplicate_guard_and_reset(self) -> None:
        scenario_id = "order-payment-db-cascade"
        approved = self.approval_service.decide(
            scenario_id=scenario_id,
            recommendation_id="REC-101",
            decision=STATUS_APPROVED,
            reviewer="alice.sre",
            comments="DB lock relief looks safest.",
        )
        self.assertEqual(approved.status, STATUS_APPROVED)
        self.assertEqual(approved.reviewer, "alice.sre")
        self.assertIsNotNone(approved.reviewed_at)
        self.assertEqual(approved.comments, "DB lock relief looks safest.")

        rejected = self.approval_service.decide(
            scenario_id=scenario_id,
            recommendation_id="REC-102",
            decision=STATUS_REJECTED,
            reviewer="alice.sre",
            comments="Wait for DB lock drop first.",
        )
        self.assertEqual(rejected.status, STATUS_REJECTED)

        # Duplicate or contradictory decisions must be blocked.
        with self.assertRaises(ValueError):
            self.approval_service.decide(
                scenario_id=scenario_id,
                recommendation_id="REC-101",
                decision=STATUS_REJECTED,
                reviewer="bob.sre",
            )

        with self.assertRaises(ValueError):
            self.approval_service.decide(
                scenario_id=scenario_id,
                recommendation_id="REC-102",
                decision=STATUS_REJECTED,
                reviewer="bob.sre",
            )

        report = self.approval_service.get_workflow_report(scenario_id)
        self.assertEqual(report.approved_count, 1)
        self.assertEqual(report.rejected_count, 1)
        self.assertEqual(report.pending_count, 1)

        # Deliberate reset allows re-review.
        reset_rec = self.approval_service.reset_decision(scenario_id, "REC-101")
        self.assertEqual(reset_rec.status, STATUS_PENDING)
        self.assertIsNone(reset_rec.reviewer)
        self.assertIsNone(reset_rec.reviewed_at)
        self.assertEqual(reset_rec.comments, "")

        re_reviewed = self.approval_service.decide(
            scenario_id=scenario_id,
            recommendation_id="REC-101",
            decision=STATUS_REJECTED,
            reviewer="bob.sre",
            comments="Deferred after reset.",
        )
        self.assertEqual(re_reviewed.status, STATUS_REJECTED)
        self.assertEqual(re_reviewed.reviewer, "bob.sre")

    def test_validation_rejects_empty_reviewer_or_invalid_decision(self) -> None:
        with self.assertRaises(ValueError):
            self.approval_service.decide(
                scenario_id="order-payment-db-cascade",
                recommendation_id="REC-101",
                decision=STATUS_APPROVED,
                reviewer="   ",
            )

        with self.assertRaises(ValueError):
            self.approval_service.decide(
                scenario_id="order-payment-db-cascade",
                recommendation_id="REC-101",
                decision="ExecuteNow",
                reviewer="alice.sre",
            )


class TestApprovalPageUI(unittest.TestCase):
    """Streamlit AppTest tests for Human Approval Workflow page."""

    def test_approve_reject_reset_and_session_persistence(self) -> None:
        at = AppTest.from_file(APPROVAL_PAGE).run(timeout=20)
        self.assertFalse(at.exception)
        self.assertEqual(len(at.error), 0)
        self.assertEqual(at.title[0].value, "Human Approval Workflow")
        self.assertGreaterEqual(len(at.warning), 1)
        self.assertEqual(at.metric[1].value, "3")  # Pending Review

        # Set reviewer and approve REC-101 with comment.
        at.text_input(key="human_approval_reviewer_input").set_value(
            "spandana.oncall"
        ).run(timeout=20)
        at.text_input(
            key="approval_comment_order-payment-db-cascade_REC-101"
        ).set_value("Approved simulated DB lock cleanup").run(timeout=20)
        at.button(
            key="approve_btn_order-payment-db-cascade_REC-101"
        ).click().run(timeout=20)

        self.assertFalse(at.exception)
        self.assertEqual(at.metric[1].value, "2")  # Pending
        self.assertEqual(at.metric[2].value, "1")  # Approved
        self.assertEqual(len(at.success), 1)
        stored_rec = at.session_state["approval_workflow_store"][
            "order-payment-db-cascade::REC-101"
        ]
        self.assertEqual(stored_rec.reviewer, "spandana.oncall")
        self.assertEqual(stored_rec.comments, "Approved simulated DB lock cleanup")

        # Reject REC-102.
        at.button(
            key="reject_btn_order-payment-db-cascade_REC-102"
        ).click().run(timeout=20)
        self.assertFalse(at.exception)
        self.assertEqual(at.metric[1].value, "1")  # Pending
        self.assertEqual(at.metric[2].value, "1")  # Approved
        self.assertEqual(at.metric[3].value, "1")  # Rejected

        # Switch to another page and back; approval state + scenario must persist.
        at_rec = at.switch_page(RECOVERY_PAGE).run(timeout=20)
        self.assertFalse(at_rec.exception)
        at_back = at_rec.switch_page(APPROVAL_PAGE).run(timeout=20)
        self.assertFalse(at_back.exception)
        self.assertEqual(at_back.metric[1].value, "1")
        self.assertEqual(at_back.metric[2].value, "1")
        self.assertEqual(at_back.metric[3].value, "1")

        # Reset REC-101 back to Pending.
        at_back.button(
            key="reset_btn_order-payment-db-cascade_REC-101"
        ).click().run(timeout=20)
        self.assertFalse(at_back.exception)
        self.assertEqual(at_back.metric[1].value, "2")
        self.assertEqual(at_back.metric[2].value, "0")

    def test_empty_reviewer_validation_and_cross_page_scenario_sync(self) -> None:
        at_home = AppTest.from_file(HOME_PAGE).run(timeout=20)
        at_home.sidebar.selectbox(key="home_scenario_selector").select(
            "Auth Service Memory Pressure"
        ).run(timeout=20)

        at_app = at_home.switch_page(APPROVAL_PAGE).run(timeout=20)
        self.assertFalse(at_app.exception)
        self.assertEqual(
            at_app.session_state[SCENARIO_STATE_KEY], "auth-memory-leak"
        )
        self.assertEqual(
            at_app.sidebar.selectbox(
                key="human_approval_scenario_selector"
            ).value,
            "Auth Service Memory Pressure",
        )

        # Blank reviewer blocks decision with error message.
        at_app.text_input(key="human_approval_reviewer_input").set_value(
            "   "
        ).run(timeout=20)
        at_app.button(key="approve_btn_auth-memory-leak_REC-301").click().run(
            timeout=20
        )
        self.assertFalse(at_app.exception)
        self.assertEqual(len(at_app.error), 1)
        self.assertEqual(at_app.metric[2].value, "0")  # Approved remains 0


if __name__ == "__main__":
    unittest.main()

