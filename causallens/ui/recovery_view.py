"""Reusable Streamlit UI components for the Recovery Recommendations page."""

import pandas as pd
import streamlit as st

from causallens.models.schemas import RecoveryRecommendationReport


def render_recovery_advisory_banner(report: RecoveryRecommendationReport) -> None:
    """Display simulated and advisory-only disclaimers clearly."""
    st.warning(
        "**Simulated & Advisory Only:** These recovery recommendations are generated "
        f"deterministically from simulated incident data (`{report.generation_mode}`). "
        "They are **suggestions only** — no automated remediation, infrastructure "
        "changes, or approval actions are executed from this page."
    )


def render_recovery_header(report: RecoveryRecommendationReport) -> None:
    """Render incident context and high-level recommendation metrics."""
    st.subheader(f"Incident: {report.incident.title}")
    st.caption(
        f"Scenario ID: `{report.scenario_id}` | Severity: **{report.incident.severity}** "
        f"| Endpoint: `{report.incident.affected_endpoint}`"
    )
    st.info(report.summary)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Initial Failing Service", report.initial_failing_service or "None")
    c2.metric("Affected Downstream", str(report.total_affected_services))
    c3.metric("Recovery Options", str(len(report.recommendations)))
    c4.metric(
        "Execution Mode",
        "Advisory Only" if report.advisory_only else "Active",
    )

    st.success(f"**Target Root Cause:** {report.likely_root_cause}")


def render_recommendations_overview_table(
    report: RecoveryRecommendationReport,
) -> None:
    """Render a summary comparison table of all suggested recovery actions."""
    st.subheader("Suggested Recovery Options Overview")
    if not report.recommendations:
        st.info("No recovery recommendations were generated for this scenario.")
        return

    rows = [
        {
            "ID": rec.recommendation_id,
            "Action Type": rec.action_type,
            "Title": rec.title,
            "Priority": rec.priority,
            "Confidence": f"{rec.confidence * 100:.0f}%",
            "Affected Services": ", ".join(rec.affected_services) or "None",
            "Evidence Refs": ", ".join(rec.evidence_references) or "None",
            "Status": "Simulated (Suggestion Only)" if rec.is_simulated else "Live",
        }
        for rec in report.recommendations
    ]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)


def render_recommendation_details(report: RecoveryRecommendationReport) -> None:
    """Render detailed advisory cards for each recovery recommendation."""
    st.subheader("Detailed Recovery Suggestions")
    if not report.recommendations:
        return

    for idx, rec in enumerate(report.recommendations):
        header = (
            f"{rec.recommendation_id} | [{rec.action_type}] {rec.title} "
            f"— {rec.priority} Priority ({rec.confidence * 100:.0f}% confidence)"
        )
        with st.expander(header, expanded=(idx == 0)):
            status_label = (
                "Simulated Suggestion Only" if rec.is_simulated else "Live Suggestion"
            )
            st.caption(f"Status: **{status_label}** | Priority: **{rec.priority}**")

            st.markdown(f"**Why This Applies:** {rec.explanation}")
            st.markdown(f"**Suggested Recovery Action:** {rec.suggested_action}")

            col_benefit, col_risk = st.columns(2)
            with col_benefit:
                st.markdown("**Expected Benefit**")
                st.write(rec.expected_benefit)
            with col_risk:
                st.markdown("**Risk & Possible Side Effects**")
                st.write(rec.risk_and_side_effects)

            services_str = (
                ", ".join(f"`{svc}`" for svc in rec.affected_services)
                if rec.affected_services
                else "None"
            )
            evidence_str = (
                ", ".join(f"`{ref}`" for ref in rec.evidence_references)
                if rec.evidence_references
                else "None"
            )
            st.markdown(f"**Relevant Affected Services:** {services_str}")
            st.markdown(f"**Evidence References:** {evidence_str}")

