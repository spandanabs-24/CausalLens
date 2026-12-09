"""Service Dependency Graph page for CausalLens."""

import streamlit as st

from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.dependency_graph import (
    build_dependency_graph,
    summarize_graph,
)
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.ui.graph_view import (
    render_dependency_graph,
    render_graph_legend,
    render_graph_summary,
    render_service_details,
)
from causallens.ui.sidebar import render_sidebar


def get_data_provider() -> CausalLensDataProvider:
    """Instantiate the active data provider (swap mock for real backend here)."""
    return MockCausalLensProvider()


def main() -> None:
    """Render the Service Dependency Graph page."""
    st.set_page_config(
        page_title="Service Dependency Graph | CausalLens",
        page_icon="🕸️",
        layout="wide",
    )

    st.title("Service Dependency Graph")
    st.caption(
        "Directed microservice dependency topology and failure propagation analysis"
    )
    st.info(
        "**Simulated Data Notice:** The service dependencies, health metrics, and "
        "root-cause propagation displayed on this page use simulated mock data from "
        "`MockCausalLensProvider`."
    )

    provider = get_data_provider()
    scenarios = provider.list_scenarios()
    selected_scenario_id, _ = render_sidebar(
        scenarios, show_confidence_filter=False, page_key="dependency_graph"
    )
    bundle = provider.get_scenario_bundle(selected_scenario_id)

    graph = build_dependency_graph(bundle)
    summary = summarize_graph(graph)

    render_graph_summary(summary)
    st.divider()
    render_dependency_graph(graph, bundle.incident.title)
    render_graph_legend()
    st.divider()
    render_service_details(graph)


if __name__ == "__main__":
    main()

