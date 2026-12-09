"""Human Approval Workflow page for CausalLens."""

import streamlit as st

from causallens.services.approval_service import (
    ApprovalWorkflowProvider,
    MockApprovalService,
)
from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.services.recovery_service import MockRecoveryService
from causallens.ui.approval_view import (
    render_approval_cards,
    render_approval_simulation_notice,
    render_approval_summary,
    render_reviewer_control,
)
from causallens.ui.sidebar import render_sidebar

APPROVAL_STORE_KEY = "approval_workflow_store"


def get_data_provider() -> CausalLensDataProvider:
    """Instantiate the active data provider (swap mock for real backend here)."""
    return MockCausalLensProvider()


def get_approval_service(
    data_provider: CausalLensDataProvider,
) -> ApprovalWorkflowProvider:
    """Instantiate the approval service backed by Streamlit session state."""
    if APPROVAL_STORE_KEY not in st.session_state:
        st.session_state[APPROVAL_STORE_KEY] = {}

    recovery_service = MockRecoveryService(data_provider=data_provider)
    return MockApprovalService(
        recovery_service=recovery_service,
        store=st.session_state[APPROVAL_STORE_KEY],
    )


def main() -> None:
    """Render the Human Approval Workflow page."""
    st.set_page_config(
        page_title="Human Approval Workflow | CausalLens",
        page_icon="✅",
        layout="wide",
    )

    st.title("Human Approval Workflow")
    st.caption(
        "Simulated human-in-the-loop review of advisory recovery recommendations"
    )

    data_provider = get_data_provider()
    approval_service = get_approval_service(data_provider)
    scenarios = approval_service.list_scenarios()

    selected_scenario_id, _ = render_sidebar(
        scenarios,
        show_confidence_filter=False,
        page_key="human_approval",
    )

    render_approval_simulation_notice()
    render_reviewer_control()

    report = approval_service.get_workflow_report(selected_scenario_id)

    st.divider()
    render_approval_summary(report)
    st.divider()
    render_approval_cards(report, approval_service)


if __name__ == "__main__":
    main()

