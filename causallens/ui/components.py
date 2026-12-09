"""Reusable dashboard UI sections for the CausalLens homepage."""

from typing import List

import pandas as pd
import streamlit as st

from causallens.models.schemas import (
    ApprovalWorkflowReport,
    BlastRadiusReport,
    IncidentSummary,
    InvestigationReport,
    RecoveryRecommendationReport,
    RootCauseCandidate,
    ServiceHealth,
    TelemetryPoint,
)


def render_incident_overview(
    incident: IncidentSummary,
    blast_radius: BlastRadiusReport | None = None,
    recovery_report: RecoveryRecommendationReport | None = None,
    approval_report: ApprovalWorkflowReport | None = None,
) -> None:
    """Render top-level KPI metrics and incident summary banner."""
    st.subheader(f"Incident: {incident.title}")
    st.caption(
        f"Scenario ID: `{incident.scenario_id}` | Affected Endpoint: `{incident.affected_endpoint}` "
        "| Status: **Simulated Incident**"
    )
    st.write(incident.description)

    root_service = (
        (blast_radius.initial_failing_service if blast_radius else None)
        or incident.top_root_cause
    )
    downstream_count = (
        blast_radius.total_affected_count
        if blast_radius is not None
        else max(0, incident.impacted_services_count - 1)
    )
    rec_count = (
        len(recovery_report.recommendations)
        if recovery_report is not None
        else 0
    )

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Severity (Simulated)", incident.severity)
    col2.metric("Root Failure Service", root_service)
    col3.metric(
        "Affected Downstream",
        str(downstream_count),
        delta=f"{incident.impacted_services_count} total impacted",
        delta_color="off",
    )
    col4.metric("Recovery Options", str(rec_count))

    if approval_report is not None:
        total_recs = len(approval_report.records)
        col5.metric(
            "Approval Status",
            f"{approval_report.approved_count}/{total_recs} Approved",
            delta=(
                f"{approval_report.pending_count} Pending, "
                f"{approval_report.rejected_count} Rejected"
            ),
            delta_color="off",
        )
    else:
        col5.metric(
            "Top Root Cause Confidence",
            f"{incident.top_confidence * 100:.0f}%",
        )


def render_workflow_progress(
    incident: IncidentSummary,
    investigation: InvestigationReport,
    blast_radius: BlastRadiusReport,
    recovery_report: RecoveryRecommendationReport,
    approval_report: ApprovalWorkflowReport,
) -> None:
    """Render a concise overview of available incident investigation stages."""
    st.subheader("Investigation Workflow Overview")
    st.caption(
        "Stages below reflect available simulated analysis and human review state; "
        "no automated remediation is executed."
    )

    if approval_report.pending_count == len(approval_report.records):
        review_status = f"Pending ({approval_report.pending_count} awaiting review)"
    elif approval_report.pending_count == 0:
        review_status = (
            f"Reviewed ({approval_report.approved_count} approved, "
            f"{approval_report.rejected_count} rejected)"
        )
    else:
        review_status = (
            f"In Review ({approval_report.approved_count} approved, "
            f"{approval_report.rejected_count} rejected, "
            f"{approval_report.pending_count} pending)"
        )

    stages = [
        ("1. Incident Selected", "Active", f"{incident.title} ({incident.severity})"),
        (
            "2. Investigation",
            "Available",
            f"{len(investigation.observed_evidence)} evidence signals, {len(investigation.hypotheses)} hypotheses",
        ),
        (
            "3. Blast Radius",
            "Available",
            f"{blast_radius.total_affected_count} downstream service(s) affected",
        ),
        (
            "4. Recovery Options",
            "Available",
            f"{len(recovery_report.recommendations)} simulated suggestion(s)",
        ),
        ("5. Human Review", review_status, "Simulated approval only (no execution)"),
    ]

    cols = st.columns(len(stages))
    for col, (title, status, detail) in zip(cols, stages):
        with col:
            with st.container(border=True):
                st.markdown(f"**{title}**")
                st.caption(f"Status: **{status}**")
                st.caption(detail)


def render_navigation_hub() -> None:
    """Render direct page navigation links across all dashboard views."""
    st.subheader("Explore Investigation Workspace")
    pages = [
        (
            "pages/1_Service_Dependency_Graph.py",
            "Service Dependency Graph",
            "🕸️",
            "Inspect NetworkX topology, health colors, and failure origin.",
        ),
        (
            "pages/2_Root_Cause_Investigation.py",
            "Root Cause Investigation",
            "🔎",
            "Review observed evidence IDs, hypotheses, and confidence gaps.",
        ),
        (
            "pages/3_Blast_Radius_Analysis.py",
            "Blast Radius Analysis",
            "💥",
            "Trace direct (1-hop) vs. indirect (2+ hop) downstream impact.",
        ),
        (
            "pages/4_Recovery_Recommendations.py",
            "Recovery Recommendations",
            "🛠️",
            "Review simulated advisory actions, benefits, and risks.",
        ),
        (
            "pages/5_Human_Approval_Workflow.py",
            "Human Approval Workflow",
            "✅",
            "Record simulated Approve/Reject review decisions.",
        ),
    ]

    cols = st.columns(len(pages))
    for col, (page_path, label, icon, desc) in zip(cols, pages):
        with col:
            with st.container(border=True):
                st.page_link(page_path, label=label, icon=icon, width="stretch")
                st.caption(desc)


def render_root_cause_panel(
    candidates: List[RootCauseCandidate], min_confidence: float
) -> None:
    """Render ranked explainable root cause candidates and supporting signals."""
    st.subheader("Explainable Root Cause Analysis")

    filtered = [c for c in candidates if c.confidence >= min_confidence]
    if not filtered:
        st.warning("No root cause candidates match the selected confidence threshold.")
        return

    for candidate in filtered:
        label = (
            f"#{candidate.rank} — {candidate.service} | "
            f"{candidate.fault_type} ({candidate.confidence * 100:.0f}% confidence)"
        )
        with st.expander(label, expanded=(candidate.rank == 1)):
            st.write(candidate.explanation)
            if candidate.evidence_signals:
                st.markdown("**Supporting Evidence Signals:**")
                for signal in candidate.evidence_signals:
                    st.markdown(f"- `{signal}`")


def render_service_health_table(services: List[ServiceHealth]) -> None:
    """Render a tabular snapshot of microservice health metrics."""
    st.subheader("Microservice Health Snapshot")
    if not services:
        st.info("No service health metrics available for this scenario.")
        return

    rows = [
        {
            "Service": s.service,
            "Status": s.status,
            "p95 Latency (ms)": s.latency_p95_ms,
            "Error Rate (%)": s.error_rate_pct,
            "CPU (%)": s.cpu_pct,
            "Dependencies": ", ".join(s.upstream_dependencies) or "None",
        }
        for s in services
    ]
    df = pd.DataFrame(rows)
    st.dataframe(df, width="stretch", hide_index=True)


def render_telemetry_charts(telemetry: List[TelemetryPoint]) -> None:
    """Render service latency and error-rate time-series charts."""
    st.subheader("Telemetry Trends")
    if not telemetry:
        st.info("No telemetry points available for this scenario.")
        return

    df = pd.DataFrame(
        [
            {
                "Timestamp": point.timestamp,
                "Service": point.service,
                "Latency (ms)": point.latency_ms,
                "Error Rate (%)": point.error_rate_pct,
            }
            for point in telemetry
        ]
    )

    tab_latency, tab_errors = st.tabs(["p95 Latency (ms)", "Error Rate (%)"])
    with tab_latency:
        latency_pivot = df.pivot(
            index="Timestamp", columns="Service", values="Latency (ms)"
        )
        st.line_chart(latency_pivot, width="stretch")

    with tab_errors:
        error_pivot = df.pivot(
            index="Timestamp", columns="Service", values="Error Rate (%)"
        )
        st.line_chart(error_pivot, width="stretch")
