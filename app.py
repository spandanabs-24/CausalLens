"""CausalLens Streamlit dashboard entrypoint."""

import streamlit as st

from causallens.services.approval_service import MockApprovalService
from causallens.services.blast_radius_service import BlastRadiusService
from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.investigation_service import MockInvestigationService
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.services.recovery_service import MockRecoveryService
from causallens.ui.components import (
    render_incident_overview,
    render_navigation_hub,
    render_root_cause_panel,
    render_service_health_table,
    render_telemetry_charts,
    render_workflow_progress,
)
from causallens.ui.sidebar import render_sidebar

APPROVAL_STORE_KEY = "approval_workflow_store"


def get_data_provider() -> CausalLensDataProvider:
    """Instantiate the active data provider (swap mock for real backend here)."""
    return MockCausalLensProvider()


def main() -> None:
    """Render the CausalLens incident overview dashboard homepage."""
    st.set_page_config(
        page_title="CausalLens | Explainable Root Cause Analysis",
        page_icon="🔍",
        layout="wide",
    )

    st.title("CausalLens")
    st.caption(
        "Explainable Root Cause Analysis for Simulated Microservice Failures"
    )
    st.info(
        "**Simulated Incident Environment:** All incidents, telemetry signals, "
        "root cause hypotheses, recovery suggestions, and approval statuses shown in "
        "this MVP are simulated locally. No external LLMs or live infrastructure are called."
    )

    provider = get_data_provider()
    scenarios = provider.list_scenarios()
    selected_scenario_id, min_confidence = render_sidebar(
        scenarios, page_key="home"
    )
    bundle = provider.get_scenario_bundle(selected_scenario_id)

    investigation_service = MockInvestigationService(data_provider=provider)
    blast_service = BlastRadiusService(data_provider=provider)
    recovery_service = MockRecoveryService(
        data_provider=provider,
        investigation_service=investigation_service,
        blast_radius_service=blast_service,
    )
    if APPROVAL_STORE_KEY not in st.session_state:
        st.session_state[APPROVAL_STORE_KEY] = {}
    approval_service = MockApprovalService(
        recovery_service=recovery_service,
        store=st.session_state[APPROVAL_STORE_KEY],
    )

    investigation = investigation_service.investigate(selected_scenario_id)
    blast_radius = blast_service.analyze(selected_scenario_id)
    recovery_report = recovery_service.recommend(selected_scenario_id)
    approval_report = approval_service.get_workflow_report(selected_scenario_id)

    render_incident_overview(
        bundle.incident,
        blast_radius=blast_radius,
        recovery_report=recovery_report,
        approval_report=approval_report,
    )
    st.divider()
    render_workflow_progress(
        incident=bundle.incident,
        investigation=investigation,
        blast_radius=blast_radius,
        recovery_report=recovery_report,
        approval_report=approval_report,
    )
    st.divider()
    render_navigation_hub()
    st.divider()
    render_root_cause_panel(bundle.root_causes, min_confidence=min_confidence)
    st.divider()

    left_col, right_col = st.columns([1.1, 1.0])
    with left_col:
        render_service_health_table(bundle.services)
    with right_col:
        render_telemetry_charts(bundle.telemetry)


if __name__ == "__main__":
    main()
