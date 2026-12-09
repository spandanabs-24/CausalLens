"""Reusable Streamlit UI components for the Blast Radius Analysis page."""

import networkx as nx
import pandas as pd
import streamlit as st

from causallens.models.schemas import BlastRadiusReport
from causallens.ui.graph_view import render_dependency_graph


def render_blast_radius_header(report: BlastRadiusReport) -> None:
    """Render incident metadata and blast radius summary metrics."""
    st.subheader(f"Incident: {report.incident.title}")
    st.caption(
        f"Scenario ID: `{report.scenario_id}` | Severity: **{report.incident.severity}** "
        f"| Endpoint: `{report.incident.affected_endpoint}`"
    )
    st.write(report.incident.description)

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Initial Failing Service", report.initial_failing_service or "None")
    c2.metric("Directly Affected", str(len(report.direct_affected_services)))
    c3.metric("Indirectly Affected", str(len(report.indirect_affected_services)))
    c4.metric("Total Affected", str(report.total_affected_count))
    c5.metric("Unaffected Services", str(len(report.unaffected_services)))


def render_impact_tiers(report: BlastRadiusReport) -> None:
    """Clearly distinguish root failure, direct, indirect, and unaffected services."""
    st.subheader("Impact Tier Breakdown")

    col_root, col_direct, col_indirect, col_safe = st.columns(4)
    with col_root:
        st.markdown("**🔴 Root Failure**")
        st.write(report.initial_failing_service or "None identified")

    with col_direct:
        st.markdown("**🟠 Direct Impact (1 hop)**")
        if report.direct_affected_services:
            for svc in report.direct_affected_services:
                st.markdown(f"- `{svc}`")
        else:
            st.caption("None")

    with col_indirect:
        st.markdown("**🟣 Indirect Impact (2+ hops)**")
        if report.indirect_affected_services:
            for svc in report.indirect_affected_services:
                st.markdown(f"- `{svc}`")
        else:
            st.caption("None")

    with col_safe:
        st.markdown("**🟢 Unaffected Services**")
        if report.unaffected_services:
            for svc in report.unaffected_services:
                st.markdown(f"- `{svc}`")
        else:
            st.caption("None")


def render_blast_radius_visualization(
    graph: nx.DiGraph, scenario_title: str
) -> None:
    """Render the dependency graph highlighting direct vs indirect impact tiers."""
    render_dependency_graph(
        graph, scenario_title, distinguish_indirect=True
    )
    with st.expander("Blast Radius Tier Legend", expanded=True):
        st.markdown(
            "- **Solid Crimson Ring (`ROOT FAILURE`)**: Initial failing service where the fault originates.\n"
            "- **Dashed Orange Ring (`DIRECT IMPACT`)**: Services that directly call the failing service (1 hop).\n"
            "- **Dotted Purple Ring (`INDIRECT IMPACT`)**: Upstream callers impacted transitively through intermediate services (2+ hops).\n"
            "- **Green Badge (`UNAFFECTED`)**: Services with no dependency path to the failing component."
        )


def render_downstream_impact_paths(report: BlastRadiusReport) -> None:
    """Render dependency paths explaining why each downstream service is affected."""
    st.subheader("Downstream Dependency Paths & Impact Rationale")

    if not report.has_downstream_impact:
        st.info(
            "No downstream services are affected in this scenario — the failure "
            "is isolated with zero dependent callers."
        )
        return

    rows = [
        {
            "Affected Service": item.service,
            "Impact Tier": item.impact_type,
            "Hop Distance": item.hop_distance,
            "Health": item.health_status,
            "p95 Latency (ms)": item.latency_p95_ms,
            "Error Rate (%)": item.error_rate_pct,
            "Why Affected": item.reason,
        }
        for item in report.impact_items
    ]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

    for item in report.impact_items:
        label = (
            f"{item.service} — {item.impact_type} ({item.hop_distance} "
            f"{'hop' if item.hop_distance == 1 else 'hops'})"
        )
        with st.expander(label, expanded=(item.hop_distance == 1)):
            st.write(item.reason)
            if item.dependency_paths:
                st.markdown("**Dependency Paths to Root Failure (`Caller ➔ Dependency`):**")
                for path in item.dependency_paths:
                    st.markdown(f"- `{' ➔ '.join(path)}`")

