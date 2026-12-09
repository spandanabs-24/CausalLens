"""Reusable Streamlit UI sections for the Root Cause Investigation page."""

import pandas as pd
import streamlit as st

from causallens.models.schemas import InvestigationReport


def render_investigation_header(report: InvestigationReport) -> None:
    """Render selected incident metadata, first failing service, root cause, and confidence."""
    st.subheader(f"Incident: {report.incident.title}")
    st.caption(
        f"Scenario ID: `{report.scenario_id}` | Endpoint: `{report.incident.affected_endpoint}`"
    )
    st.write(report.incident.description)

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Severity", report.incident.severity)
    col2.metric("First Failing Service", report.first_failing_service)
    col3.metric("Confidence Score", f"{report.confidence_score * 100:.0f}%")
    col4.metric("Evidence Signals", str(len(report.observed_evidence)))

    st.success(f"**Likely Root Cause:** {report.likely_root_cause}")


def render_investigation_summary(report: InvestigationReport) -> None:
    """Render the synthesized investigation summary."""
    st.subheader("Investigation Summary")
    st.info(report.investigation_summary)


def render_propagation_explanation(report: InvestigationReport) -> None:
    """Render ordered failure propagation paths across dependent services."""
    st.subheader("Failure Propagation Analysis")
    if not report.propagation_paths:
        st.info("No propagation paths were identified for this scenario.")
        return

    for idx, prop in enumerate(report.propagation_paths, start=1):
        chain_str = " ➔ ".join(prop.path)
        st.markdown(f"**Path {idx}:** `{chain_str}`")
        st.caption(prop.mechanism)


def render_observed_evidence(report: InvestigationReport) -> None:
    """Render factual observed evidence separately from AI hypotheses."""
    st.subheader("Observed Evidence (Factual Telemetry & Logs)")
    st.caption(
        "Simulated factual signals collected from service metrics, logs, traces, "
        "and topology. Referenced by Evidence ID in the hypotheses below."
    )

    if not report.observed_evidence:
        st.info("No observed evidence signals recorded for this scenario.")
        return

    rows = [
        {
            "Evidence ID": ev.evidence_id,
            "Service": ev.service,
            "Signal Type": ev.signal_type,
            "Timestamp": ev.timestamp,
            "Observation": ev.observation,
            "Measured Value": ev.value_summary,
        }
        for ev in report.observed_evidence
    ]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)


def render_ai_hypotheses(report: InvestigationReport) -> None:
    """Render simulated AI-generated hypotheses clearly separated from facts."""
    st.subheader("AI-Generated Hypotheses (Simulated)")
    st.warning(
        "**Simulated Inference Notice:** These hypotheses are generated deterministically "
        f"from mock scenario data (`{report.generation_mode}`). No external LLM API was called."
    )

    if not report.hypotheses:
        st.info("No hypotheses generated for this scenario.")
        return

    for hyp in report.hypotheses:
        header = (
            f"{hyp.hypothesis_id} | Rank #{hyp.rank}: {hyp.suspected_service} — "
            f"{hyp.fault_type} ({hyp.confidence * 100:.0f}% confidence)"
        )
        with st.expander(header, expanded=(hyp.rank == 1)):
            st.write(hyp.hypothesis_statement)
            supporting_str = (
                ", ".join(f"`{eid}`" for eid in hyp.supporting_evidence_ids)
                if hyp.supporting_evidence_ids
                else "None"
            )
            st.markdown(f"**Supporting Evidence IDs:** {supporting_str}")

            if hyp.contradictory_evidence_ids:
                contra_str = ", ".join(
                    f"`{gid}`" for gid in hyp.contradictory_evidence_ids
                )
                st.markdown(f"**Contradictory Evidence IDs:** {contra_str}")


def render_contradictory_and_missing_evidence(report: InvestigationReport) -> None:
    """Render contradictory observations and missing telemetry gaps."""
    st.subheader("Contradictory & Missing Evidence")
    if not report.evidence_gaps:
        st.info("No contradictory or missing evidence items identified.")
        return

    rows = [
        {
            "Gap ID": gap.gap_id,
            "Category": gap.kind,
            "Service": gap.service,
            "Details": gap.description,
            "Impact on Confidence": gap.impact_on_confidence,
        }
        for gap in report.evidence_gaps
    ]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

