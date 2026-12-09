"""Root Cause Investigation page for CausalLens."""

import streamlit as st

from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.investigation_service import (
    InvestigationProvider,
    MockInvestigationService,
)
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.ui.investigation_view import (
    render_ai_hypotheses,
    render_contradictory_and_missing_evidence,
    render_investigation_header,
    render_investigation_summary,
    render_observed_evidence,
    render_propagation_explanation,
)
from causallens.ui.sidebar import render_sidebar


def get_data_provider() -> CausalLensDataProvider:
    """Instantiate the active data provider (swap mock for real backend here)."""
    return MockCausalLensProvider()


def get_investigation_service(
    data_provider: CausalLensDataProvider,
) -> InvestigationProvider:
    """Instantiate the investigation service (swap for FastAPI client later)."""
    return MockInvestigationService(data_provider=data_provider)


def main() -> None:
    """Render the Root Cause Investigation page."""
    st.set_page_config(
        page_title="Root Cause Investigation | CausalLens",
        page_icon="🔎",
        layout="wide",
    )

    st.title("Root Cause Investigation")
    st.caption(
        "Explainable causal evidence, propagation tracing, and simulated hypotheses"
    )
    st.info(
        "**Simulated Data Notice:** Incident telemetry, observed evidence IDs, and "
        "investigation hypotheses on this page are simulated locally with no external LLM API calls."
    )

    data_provider = get_data_provider()
    investigation_service = get_investigation_service(data_provider)
    scenarios = investigation_service.list_scenarios()

    selected_scenario_id, _ = render_sidebar(
        scenarios,
        show_confidence_filter=False,
        page_key="root_cause_investigation",
    )
    report = investigation_service.investigate(selected_scenario_id)

    render_investigation_header(report)
    st.divider()
    render_investigation_summary(report)
    st.divider()
    render_propagation_explanation(report)
    st.divider()

    left_col, right_col = st.columns([1.05, 1.0])
    with left_col:
        render_observed_evidence(report)
    with right_col:
        render_ai_hypotheses(report)

    st.divider()
    render_contradictory_and_missing_evidence(report)


if __name__ == "__main__":
    main()

