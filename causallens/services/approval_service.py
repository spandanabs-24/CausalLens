"""Decoupled Human Approval Workflow service for simulated recovery reviews."""

from datetime import datetime, timezone
from typing import Dict, List, Optional, Protocol

from causallens.models.schemas import (
    ApprovalRecord,
    ApprovalWorkflowReport,
    IncidentSummary,
)
from causallens.services.recovery_service import RecoveryRecommendationProvider

STATUS_PENDING = "Pending"
STATUS_APPROVED = "Approved"
STATUS_REJECTED = "Rejected"
VALID_DECISIONS = {STATUS_APPROVED, STATUS_REJECTED}


class ApprovalWorkflowProvider(Protocol):
    """Contract for human approval workflow backends (UI or FastAPI)."""

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available incident scenarios."""
        ...

    def get_workflow_report(self, scenario_id: str) -> ApprovalWorkflowReport:
        """Return current approval records for the requested scenario."""
        ...

    def decide(
        self,
        scenario_id: str,
        recommendation_id: str,
        decision: str,
        reviewer: str,
        comments: str = "",
    ) -> ApprovalRecord:
        """Record an explicit Approve or Reject decision for a pending item."""
        ...

    def reset_decision(
        self, scenario_id: str, recommendation_id: str
    ) -> ApprovalRecord:
        """Explicitly reset an existing decision back to Pending for re-review."""
        ...


class MockApprovalService:
    """Simulated human approval service with duplicate/contradiction protection."""

    def __init__(
        self,
        recovery_service: RecoveryRecommendationProvider,
        store: Optional[Dict[str, ApprovalRecord]] = None,
    ) -> None:
        self._recovery_service = recovery_service
        self._store: Dict[str, ApprovalRecord] = (
            store if store is not None else {}
        )

    @staticmethod
    def _record_key(scenario_id: str, recommendation_id: str) -> str:
        """Build a stable unique lookup key for (scenario_id, recommendation_id)."""
        return f"{scenario_id}::{recommendation_id}"

    @staticmethod
    def _build_approval_id(scenario_id: str, recommendation_id: str) -> str:
        """Build a unique approval request identifier."""
        return f"APR-{scenario_id}-{recommendation_id}"

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available scenarios from the underlying recovery service."""
        return self._recovery_service.list_scenarios()

    def get_workflow_report(self, scenario_id: str) -> ApprovalWorkflowReport:
        """Ensure approval records exist for scenario recommendations and summarize."""
        rec_report = self._recovery_service.recommend(scenario_id)
        records: List[ApprovalRecord] = []

        for rec in rec_report.recommendations:
            key = self._record_key(scenario_id, rec.recommendation_id)
            if key not in self._store:
                self._store[key] = ApprovalRecord(
                    approval_id=self._build_approval_id(
                        scenario_id, rec.recommendation_id
                    ),
                    scenario_id=scenario_id,
                    recommendation_id=rec.recommendation_id,
                    recommendation_title=rec.title,
                    action_type=rec.action_type,
                    suggested_action=rec.suggested_action,
                    priority=rec.priority,
                    status=STATUS_PENDING,
                    reviewer=None,
                    reviewed_at=None,
                    comments="",
                    is_simulated=True,
                    advisory_only=True,
                )
            records.append(self._store[key])

        pending_count = sum(1 for r in records if r.status == STATUS_PENDING)
        approved_count = sum(1 for r in records if r.status == STATUS_APPROVED)
        rejected_count = sum(1 for r in records if r.status == STATUS_REJECTED)

        return ApprovalWorkflowReport(
            scenario_id=scenario_id,
            incident=rec_report.incident,
            records=records,
            pending_count=pending_count,
            approved_count=approved_count,
            rejected_count=rejected_count,
            is_simulated_data=True,
            advisory_only=True,
        )

    def decide(
        self,
        scenario_id: str,
        recommendation_id: str,
        decision: str,
        reviewer: str,
        comments: str = "",
    ) -> ApprovalRecord:
        """Record an Approve or Reject decision for a Pending recommendation."""
        if decision not in VALID_DECISIONS:
            raise ValueError(
                f"Invalid decision '{decision}'. Must be one of: {sorted(VALID_DECISIONS)}"
            )

        cleaned_reviewer = reviewer.strip()
        if not cleaned_reviewer:
            raise ValueError("Reviewer identifier is required to record a decision.")

        self.get_workflow_report(scenario_id)
        key = self._record_key(scenario_id, recommendation_id)
        if key not in self._store:
            raise KeyError(
                f"Unknown recommendation '{recommendation_id}' for scenario '{scenario_id}'."
            )

        existing = self._store[key]
        if existing.status != STATUS_PENDING:
            raise ValueError(
                f"Recommendation '{recommendation_id}' is already '{existing.status}'. "
                "Use reset_decision() before recording a new decision."
            )

        updated = ApprovalRecord(
            approval_id=existing.approval_id,
            scenario_id=existing.scenario_id,
            recommendation_id=existing.recommendation_id,
            recommendation_title=existing.recommendation_title,
            action_type=existing.action_type,
            suggested_action=existing.suggested_action,
            priority=existing.priority,
            status=decision,
            reviewer=cleaned_reviewer,
            reviewed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            comments=comments.strip(),
            is_simulated=True,
            advisory_only=True,
        )
        self._store[key] = updated
        return updated

    def reset_decision(
        self, scenario_id: str, recommendation_id: str
    ) -> ApprovalRecord:
        """Reset an Approved or Rejected record back to Pending for re-review."""
        self.get_workflow_report(scenario_id)
        key = self._record_key(scenario_id, recommendation_id)
        if key not in self._store:
            raise KeyError(
                f"Unknown recommendation '{recommendation_id}' for scenario '{scenario_id}'."
            )

        existing = self._store[key]
        reset_record = ApprovalRecord(
            approval_id=existing.approval_id,
            scenario_id=existing.scenario_id,
            recommendation_id=existing.recommendation_id,
            recommendation_title=existing.recommendation_title,
            action_type=existing.action_type,
            suggested_action=existing.suggested_action,
            priority=existing.priority,
            status=STATUS_PENDING,
            reviewer=None,
            reviewed_at=None,
            comments="",
            is_simulated=True,
            advisory_only=True,
        )
        self._store[key] = reset_record
        return reset_record

