"""Reusable Streamlit components for visualizing the NetworkX dependency graph."""

from typing import Dict, List

import matplotlib.patches as mpatches
import networkx as nx
import pandas as pd
import streamlit as st
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

from causallens.services.dependency_graph import (
    HEALTH_COLORS,
    ROLE_DOWNSTREAM_AFFECTED,
    ROLE_INITIAL_FAILURE,
    ROLE_UNAFFECTED,
    TIER_DIRECT_IMPACT,
    TIER_INDIRECT_IMPACT,
    TIER_ROOT_FAILURE,
    GraphSummary,
    compute_hierarchical_layout,
)


def build_dependency_figure(
    graph: nx.DiGraph,
    scenario_title: str,
    distinguish_indirect: bool = False,
) -> Figure:
    """Render a NetworkX dependency graph onto a Matplotlib Figure."""
    fig = Figure(figsize=(11.5, 5.6), dpi=150, facecolor="#FAFAFB")
    ax = fig.add_subplot(111)
    ax.set_facecolor("#FAFAFB")

    if graph.number_of_nodes() == 0:
        ax.text(0.5, 0.5, "No services to display", ha="center", va="center")
        ax.axis("off")
        return fig

    pos: Dict[str, tuple[float, float]] = compute_hierarchical_layout(graph)

    impact_edges = [
        (u, v) for u, v, d in graph.edges(data=True) if d.get("is_impact_path")
    ]
    normal_edges = [
        (u, v) for u, v, d in graph.edges(data=True) if not d.get("is_impact_path")
    ]

    if normal_edges:
        nx.draw_networkx_edges(
            graph,
            pos,
            edgelist=normal_edges,
            ax=ax,
            edge_color="#9AA0A6",
            width=1.8,
            arrows=True,
            arrowstyle="-|>",
            arrowsize=18,
            min_source_margin=26,
            min_target_margin=26,
        )

    if impact_edges:
        nx.draw_networkx_edges(
            graph,
            pos,
            edgelist=impact_edges,
            ax=ax,
            edge_color="#D93025",
            width=2.8,
            arrows=True,
            arrowstyle="-|>",
            arrowsize=22,
            min_source_margin=28,
            min_target_margin=28,
        )

    for node, attrs in graph.nodes(data=True):
        x, y = pos[node]
        color = attrs.get("health_color", HEALTH_COLORS["Unknown"])
        is_initial = attrs.get("is_initial_failure", False)
        is_affected = attrs.get("is_downstream_affected", False)
        impact_tier = attrs.get("impact_tier", "")

        if is_initial or (distinguish_indirect and impact_tier == TIER_ROOT_FAILURE):
            ax.scatter(
                [x],
                [y],
                s=3400,
                facecolors="none",
                edgecolors="#7F1D1D",
                linewidths=3.2,
                zorder=3,
            )
            badge_text = "ROOT FAILURE" if distinguish_indirect else "INITIAL FAILURE"
            badge_bg = "#7F1D1D"
        elif distinguish_indirect and impact_tier == TIER_DIRECT_IMPACT:
            ax.scatter(
                [x],
                [y],
                s=3000,
                facecolors="none",
                edgecolors="#EA580C",
                linewidths=2.4,
                linestyles="--",
                zorder=3,
            )
            badge_text = "DIRECT IMPACT"
            badge_bg = "#EA580C"
        elif distinguish_indirect and impact_tier == TIER_INDIRECT_IMPACT:
            ax.scatter(
                [x],
                [y],
                s=3000,
                facecolors="none",
                edgecolors="#7C3AED",
                linewidths=2.4,
                linestyles=":",
                zorder=3,
            )
            badge_text = "INDIRECT IMPACT"
            badge_bg = "#7C3AED"
        elif is_affected:
            ax.scatter(
                [x],
                [y],
                s=3000,
                facecolors="none",
                edgecolors="#EA580C",
                linewidths=2.2,
                linestyles="--",
                zorder=3,
            )
            badge_text = "AFFECTED"
            badge_bg = "#EA580C"
        else:
            badge_text = "UNAFFECTED" if distinguish_indirect else "HEALTHY"
            badge_bg = "#1E8E3E"

        ax.scatter(
            [x],
            [y],
            s=2100,
            facecolors=color,
            edgecolors="#FFFFFF",
            linewidths=2.2,
            zorder=4,
        )

        ax.text(
            x,
            y + 0.24,
            badge_text,
            ha="center",
            va="bottom",
            fontsize=7.5,
            fontweight="bold",
            color="#FFFFFF",
            bbox=dict(
                boxstyle="round,pad=0.25",
                facecolor=badge_bg,
                edgecolor="none",
            ),
            zorder=5,
        )

        latency = attrs.get("latency_p95_ms", 0.0)
        err_rate = attrs.get("error_rate_pct", 0.0)
        ax.text(
            x,
            y - 0.23,
            f"{node}\n{latency:.0f} ms | {err_rate:.1f}% err",
            ha="center",
            va="top",
            fontsize=8.5,
            fontweight="bold",
            color="#1F2937",
            bbox=dict(
                boxstyle="round,pad=0.3",
                facecolor="#FFFFFF",
                edgecolor="#D1D5DB",
                alpha=0.95,
            ),
            zorder=5,
        )

    xs = [coords[0] for coords in pos.values()]
    ys = [coords[1] for coords in pos.values()]
    ax.set_xlim(min(xs) - 0.65, max(xs) + 0.65)
    ax.set_ylim(min(ys) - 0.65, max(ys) + 0.65)
    ax.set_title(
        f"{scenario_title} — Directed Service Dependencies (Caller ➔ Dependency)",
        fontsize=11.5,
        fontweight="bold",
        color="#111827",
        pad=14,
    )

    legend_handles = [
        mpatches.Patch(color=HEALTH_COLORS["Critical"], label="Critical Health"),
        mpatches.Patch(color=HEALTH_COLORS["Degraded"], label="Degraded Health"),
        mpatches.Patch(color=HEALTH_COLORS["Healthy"], label="Healthy"),
        Line2D(
            [0],
            [0],
            marker="o",
            color="w",
            label="Root Failure" if distinguish_indirect else "Initial Failing Component",
            markerfacecolor="#D93025",
            markeredgecolor="#7F1D1D",
            markeredgewidth=2.5,
            markersize=10,
        ),
    ]
    if distinguish_indirect:
        legend_handles.extend(
            [
                Line2D(
                    [0],
                    [0],
                    marker="o",
                    color="w",
                    label="Direct Impact (1 hop)",
                    markerfacecolor="#F9AB00",
                    markeredgecolor="#EA580C",
                    markeredgewidth=2.2,
                    markersize=10,
                ),
                Line2D(
                    [0],
                    [0],
                    marker="o",
                    color="w",
                    label="Indirect Impact (2+ hops)",
                    markerfacecolor="#F9AB00",
                    markeredgecolor="#7C3AED",
                    markeredgewidth=2.2,
                    markersize=10,
                ),
            ]
        )
    legend_handles.extend(
        [
            Line2D(
                [0],
                [0],
                color="#D93025",
                lw=2.5,
                label="Impacted Dependency Path",
            ),
            Line2D(
                [0],
                [0],
                color="#9AA0A6",
                lw=1.8,
                label="Normal Dependency",
            ),
        ]
    )
    ax.legend(
        handles=legend_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.02),
        ncol=3,
        frameon=True,
        facecolor="#FFFFFF",
        edgecolor="#E5E7EB",
        fontsize=8.0,
    )
    ax.axis("off")
    fig.tight_layout()
    return fig


def render_graph_summary(summary: GraphSummary) -> None:
    """Display top-level graph topology and impact metrics."""
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Services in Graph", str(summary.total_services))
    col2.metric("Dependency Edges", str(summary.total_dependencies))
    col3.metric(
        "Initial Failing Component",
        summary.initial_failing_service or "None",
    )
    col4.metric(
        "Downstream Affected",
        str(len(summary.downstream_affected_services)),
        delta=", ".join(summary.downstream_affected_services) or "None",
        delta_color="off",
    )


def render_dependency_graph(
    graph: nx.DiGraph,
    scenario_title: str,
    distinguish_indirect: bool = False,
) -> None:
    """Render the NetworkX dependency graph figure in Streamlit."""
    st.subheader("Service Dependency & Failure Propagation Graph")
    st.caption(
        "Arrows point from caller to dependency (`A ➔ B` means A depends on B). "
        "Red edges highlight propagation paths connected to the initial failing component."
    )
    fig = build_dependency_figure(
        graph, scenario_title, distinguish_indirect=distinguish_indirect
    )
    st.pyplot(fig, clear_figure=True, width="stretch")


def render_graph_legend() -> None:
    """Render an explicit legend explaining health colors and impact roles."""
    with st.expander("Graph Legend & Interpretation Guide", expanded=True):
        col_health, col_roles = st.columns(2)
        with col_health:
            st.markdown("**Service Health Colors**")
            st.markdown(
                "- 🔴 **Critical** (`#D93025`): Severe latency/error breach or fault origin\n"
                "- 🟠 **Degraded** (`#F9AB00`): Elevated latency or partial errors\n"
                "- 🟢 **Healthy** (`#1E8E3E`): Operating within normal SLA bounds"
            )
        with col_roles:
            st.markdown("**Failure Propagation Roles & Edges**")
            st.markdown(
                f"- **Solid Crimson Ring (`INITIAL FAILURE`)**: {ROLE_INITIAL_FAILURE}\n"
                f"- **Dashed Orange Ring (`AFFECTED`)**: {ROLE_DOWNSTREAM_AFFECTED}\n"
                f"- **Green Badge (`HEALTHY`)**: {ROLE_UNAFFECTED}\n"
                "- **Red Bold Arrow / Gray Arrow**: Impacted dependency path vs. healthy dependency"
            )


def render_service_details(graph: nx.DiGraph) -> None:
    """Render interactive service inspector and full dependency table."""
    st.subheader("Service Details & Dependency Inspector")
    if graph.number_of_nodes() == 0:
        st.info("No services found in the selected scenario.")
        return

    nodes: List[str] = list(graph.nodes)
    default_index = 0
    for idx, node in enumerate(nodes):
        if graph.nodes[node].get("is_initial_failure"):
            default_index = idx
            break

    selected_service = st.selectbox(
        "Inspect Service",
        options=nodes,
        index=default_index,
    )
    attrs = graph.nodes[selected_service]
    depends_on = sorted(list(graph.successors(selected_service)))
    called_by = sorted(list(graph.predecessors(selected_service)))

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Impact Role", attrs.get("role", "Unknown"))
    c2.metric("Health Status", attrs.get("status", "Unknown"))
    c3.metric("p95 Latency", f"{attrs.get('latency_p95_ms', 0.0):.0f} ms")
    c4.metric(
        "Error Rate / CPU",
        f"{attrs.get('error_rate_pct', 0.0):.1f}%",
        delta=f"CPU {attrs.get('cpu_pct', 0.0):.0f}%",
        delta_color="off",
    )

    dep_col, caller_col = st.columns(2)
    with dep_col:
        st.markdown("**Depends On (Outgoing Edges):**")
        st.write(", ".join(depends_on) if depends_on else "None (leaf dependency)")
    with caller_col:
        st.markdown("**Called By / Downstream Dependents (Incoming Edges):**")
        st.write(", ".join(called_by) if called_by else "None (top-level entry)")

    if attrs.get("fault_type"):
        st.warning(
            f"**RCA Candidate #{attrs.get('root_cause_rank')} — {attrs.get('fault_type')}** "
            f"({attrs.get('root_cause_confidence', 0.0) * 100:.0f}% confidence): "
            f"{attrs.get('explanation', '')}"
        )

    rows = [
        {
            "Service": node,
            "Impact Role": data.get("role", "Unknown"),
            "Health": data.get("status", "Unknown"),
            "p95 Latency (ms)": data.get("latency_p95_ms", 0.0),
            "Error Rate (%)": data.get("error_rate_pct", 0.0),
            "CPU (%)": data.get("cpu_pct", 0.0),
            "Depends On": ", ".join(sorted(graph.successors(node))) or "None",
            "Called By": ", ".join(sorted(graph.predecessors(node))) or "None",
        }
        for node, data in graph.nodes(data=True)
    ]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

