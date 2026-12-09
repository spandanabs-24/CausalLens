"""Recovery Recommendations page for CausalLens."""

import streamlit as st

from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.services.recovery_service import (
    MockRecoveryService,
    RecoveryRecommendationProvider,
)
from causallens.ui.recovery_view import (
    render_recommendation_details,
    render_recommendations_overview_table,
    render_recovery_advisory_banner,
    render_recovery_header,
)
from causallens.ui.sidebar import render_sidebar


def get_data_provider() -> CausalLensDataProvider:
    """Instantiate the active data provider (swap mock for real backend here)."""
    return MockCausalLensProvider()


def get_recovery_service(
    data_provider: CausalLensDataProvider,
) -> RecoveryRecommendationProvider:
    """Instantiate the recovery recommendation service (swap for LLM/API later)."""
    return MockRecoveryService(data_provider=data_provider)


def main() -> None:
    """Render the Recovery Recommendations page."""
    st.set_page_config(
        page_title="Recovery Recommendations | CausalLens",
        page_icon="🛠️",
        layout="wide",
    )

    st.title("Recovery Recommendations")
    st.caption(
        "Advisory recovery options grounded in simulated root cause and blast radius analysis"
    )

    data_provider = get_data_provider()
    recovery_service = get_recovery_service(data_provider)
    scenarios = recovery_service.list_scenarios()

    selected_scenario_id, _ = render_sidebar(
        scenarios,
        show_confidence_filter=False,
        page_key="recovery_recommendations",
    )
    report = recovery_service.recommend(selected_scenario_id)

    render_recovery_advisory_banner(report)
    render_recovery_header(report)
    st.divider()
    render_recommendations_overview_table(report)
    st.divider()
    render_recommendation_details(report)


if __name__ == "__main__":
    main()

