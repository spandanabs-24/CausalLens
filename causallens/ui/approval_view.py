"""Reusable Streamlit UI components for the Human Approval Workflow page."""

import pandas as pd
import streamlit as st

from causallens.models.schemas import ApprovalWorkflowReport
from causallens.services.approval_service import (
    STATUS_APPROVED,
    STATUS_PENDING,
    STATUS_REJECTED,
    ApprovalWorkflowProvider,
)

REVIEWER_STATE_KEY = "approval_reviewer_name"
APPROVAL_FEEDBACK_KEY = "approval_feedback_message"
APPROVAL_ERROR_KEY = "approval_error_message"

STATUS_BADGES = {
    STATUS_PENDING: "🟡 Pending",
    STATUS_APPROVED: "🟢 Approved (Simulated)",
    STATUS_REJECTED: "🔴 Rejected (Simulated)",
}


def render_approval_simulation_notice() -> None:
    """Display an explicit banner that approvals are simulated only."""
    st.warning(
        "**Simulated Approval Workflow Only:** Recording an **Approve** or **Reject** "
        "decision updates simulated review state in this Streamlit session only. "
        "**No real APIs are called and no infrastructure actions are executed.**"
    )


def _on_reviewer_change(widget_key: str) -> None:
    """Persist reviewer identifier into shared session state before script rerun."""
    st.session_state[REVIEWER_STATE_KEY] = str(
        st.session_state.get(widget_key, "")
    )


def render_reviewer_control() -> str:
    """Render reviewer identifier input persisted across page reruns."""
    if REVIEWER_STATE_KEY not in st.session_state:
        st.session_state[REVIEWER_STATE_KEY] = "oncall-engineer"

    widget_key = "human_approval_reviewer_input"
    if widget_key in st.session_state:
        st.session_state[widget_key] = st.session_state[REVIEWER_STATE_KEY]
        reviewer = st.text_input(
            "Reviewer Identifier",
            key=widget_key,
            on_change=_on_reviewer_change,
            args=(widget_key,),
            help="Name or handle recorded alongside your simulated approval decision.",
        )
    else:
        reviewer = st.text_input(
            "Reviewer Identifier",
            value=st.session_state[REVIEWER_STATE_KEY],
            key=widget_key,
            on_change=_on_reviewer_change,
            args=(widget_key,),
            help="Name or handle recorded alongside your simulated approval decision.",
        )

    st.session_state[REVIEWER_STATE_KEY] = reviewer
    return reviewer


def render_approval_summary(report: ApprovalWorkflowReport) -> None:
    """Render incident context, approval count KPIs, and summary table."""
    st.subheader(f"Incident: {report.incident.title}")
    st.caption(
        f"Scenario ID: `{report.scenario_id}` | Severity: **{report.incident.severity}** "
        f"| Mode: **Simulated Advisory Review**"
    )

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Recommendations", str(len(report.records)))
    c2.metric("Pending Review", str(report.pending_count))
    c3.metric("Approved (Simulated)", str(report.approved_count))
    c4.metric("Rejected (Simulated)", str(report.rejected_count))

    if not report.records:
        st.info("No recovery recommendations require review for this scenario.")
        return

    rows = [
        {
            "Approval ID": rec.approval_id,
            "Recommendation ID": rec.recommendation_id,
            "Title": rec.recommendation_title,
            "Action Type": rec.action_type,
            "Status": STATUS_BADGES.get(rec.status, rec.status),
            "Reviewer": rec.reviewer or "—",
            "Reviewed At": rec.reviewed_at or "—",
            "Comments": rec.comments or "—",
        }
        for rec in report.records
    ]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)


def _handle_decision(
    approval_service: ApprovalWorkflowProvider,
    scenario_id: str,
    recommendation_id: str,
    decision: str,
    comment_key: str,
) -> None:
    """Button callback to record Approve/Reject safely before rerun."""
    reviewer = str(st.session_state.get(REVIEWER_STATE_KEY, ""))
    comments = str(st.session_state.get(comment_key, ""))
    try:
        updated = approval_service.decide(
            scenario_id=scenario_id,
            recommendation_id=recommendation_id,
            decision=decision,
            reviewer=reviewer,
            comments=comments,
        )
        st.session_state[APPROVAL_ERROR_KEY] = ""
        st.session_state[APPROVAL_FEEDBACK_KEY] = (
            f"Simulated {updated.status} decision recorded for "
            f"{updated.recommendation_id} ({updated.approval_id}) by {updated.reviewer}. "
            "No infrastructure action was executed."
        )
    except (ValueError, KeyError) as exc:
        st.session_state[APPROVAL_FEEDBACK_KEY] = ""
        st.session_state[APPROVAL_ERROR_KEY] = str(exc)


def _handle_reset(
    approval_service: ApprovalWorkflowProvider,
    scenario_id: str,
    recommendation_id: str,
) -> None:
    """Button callback to deliberately reset a decision back to Pending."""
    try:
        reset_rec = approval_service.reset_decision(
            scenario_id=scenario_id,
            recommendation_id=recommendation_id,
        )
        st.session_state[APPROVAL_ERROR_KEY] = ""
        st.session_state[APPROVAL_FEEDBACK_KEY] = (
            f"{reset_rec.recommendation_id} ({reset_rec.approval_id}) has been "
            "reset to Pending for re-review."
        )
    except (ValueError, KeyError) as exc:
        st.session_state[APPROVAL_FEEDBACK_KEY] = ""
        st.session_state[APPROVAL_ERROR_KEY] = str(exc)


def render_approval_cards(
    report: ApprovalWorkflowReport,
    approval_service: ApprovalWorkflowProvider,
) -> None:
    """Render interactive Approve/Reject/Reset review cards."""
    st.subheader("Recommendation Review Queue")

    feedback = st.session_state.pop(APPROVAL_FEEDBACK_KEY, "")
    if feedback:
        st.success(feedback)

    err_msg = st.session_state.pop(APPROVAL_ERROR_KEY, "")
    if err_msg:
        st.error(err_msg)

    if not report.records:
        return

    for record in report.records:
        badge = STATUS_BADGES.get(record.status, record.status)
        with st.container(border=True):
            top_left, top_right = st.columns([3, 1])
            with top_left:
                st.markdown(
                    f"**{record.recommendation_id} — {record.recommendation_title}**"
                )
                st.caption(
                    f"Approval ID: `{record.approval_id}` | Type: `{record.action_type}` "
                    f"| Priority: **{record.priority}** | Simulated Advisory Only"
                )
            with top_right:
                st.markdown(f"**Status:** {badge}")

            st.markdown(f"**Suggested Action:** {record.suggested_action}")

            if record.status == STATUS_PENDING:
                comment_key = (
                    f"approval_comment_{report.scenario_id}_{record.recommendation_id}"
                )
                st.text_input(
                    "Reviewer Comments (Optional)",
                    key=comment_key,
                    placeholder="Add rationale or conditions for this simulated decision...",
                )
                btn_approve, btn_reject, _ = st.columns([1, 1, 3])
                with btn_approve:
                    st.button(
                        "Approve",
                        key=f"approve_btn_{report.scenario_id}_{record.recommendation_id}",
                        type="primary",
                        on_click=_handle_decision,
                        args=(
                            approval_service,
                            report.scenario_id,
                            record.recommendation_id,
                            STATUS_APPROVED,
                            comment_key,
                        ),
                    )
                with btn_reject:
                    st.button(
                        "Reject",
                        key=f"reject_btn_{report.scenario_id}_{record.recommendation_id}",
                        on_click=_handle_decision,
                        args=(
                            approval_service,
                            report.scenario_id,
                            record.recommendation_id,
                            STATUS_REJECTED,
                            comment_key,
                        ),
                    )
            else:
                st.markdown(
                    f"**Reviewed By:** `{record.reviewer}` | "
                    f"**Reviewed At:** `{record.reviewed_at}`"
                )
                if record.comments:
                    st.markdown(f"**Reviewer Comments:** {record.comments}")
                st.button(
                    "Reset Decision for Re-review",
                    key=f"reset_btn_{report.scenario_id}_{record.recommendation_id}",
                    on_click=_handle_reset,
                    args=(
                        approval_service,
                        report.scenario_id,
                        record.recommendation_id,
                    ),
                )

