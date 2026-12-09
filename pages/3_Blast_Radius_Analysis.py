"""Blast Radius Analysis page for CausalLens."""

import streamlit as st

from causallens.services.blast_radius_service import BlastRadiusService
from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.ui.blast_radius_view import (
    render_blast_radius_header,
    render_blast_radius_visualization,
    render_downstream_impact_paths,
    render_impact_tiers,
)
from causallens.ui.sidebar import render_sidebar


def get_data_provider() -> CausalLensDataProvider:
    """Instantiate the active data provider (swap mock for real backend here)."""
    return MockCausalLensProvider()


def get_blast_radius_service(
    data_provider: CausalLensDataProvider,
) -> BlastRadiusService:
    """Instantiate the blast radius analysis service."""
    return BlastRadiusService(data_provider=data_provider)


def main() -> None:
    """Render the Blast Radius Analysis page."""
    st.set_page_config(
        page_title="Blast Radius Analysis | CausalLens",
        page_icon="💥",
        layout="wide",
    )

    st.title("Blast Radius Analysis")
    st.caption(
        "Direct and indirect downstream impact scope derived from the service dependency graph"
    )
    st.info(
        "**Simulated Data Notice:** Service topology, health metrics, and "
        "downstream blast radius calculations on this page use simulated mock data."
    )

    data_provider = get_data_provider()
    blast_service = get_blast_radius_service(data_provider)
    scenarios = blast_service.list_scenarios()

    selected_scenario_id, _ = render_sidebar(
        scenarios,
        show_confidence_filter=False,
        page_key="blast_radius",
    )
    report, graph = blast_service.analyze_with_graph(selected_scenario_id)

    render_blast_radius_header(report)
    st.divider()
    render_impact_tiers(report)
    st.divider()
    render_blast_radius_visualization(graph, report.incident.title)
    st.divider()
    render_downstream_impact_paths(report)


if __name__ == "__main__":
    main()

