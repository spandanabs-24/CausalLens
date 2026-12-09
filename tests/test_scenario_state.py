"""Tests for synchronized scenario selection and confidence filter state across pages."""

from pathlib import Path
import unittest

from streamlit.testing.v1 import AppTest

from causallens.services.mock_provider import MockCausalLensProvider
from causallens.ui.sidebar import CONFIDENCE_STATE_KEY, SCENARIO_STATE_KEY

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOME_PAGE = str(PROJECT_ROOT / "app.py")
GRAPH_PAGE = str(PROJECT_ROOT / "pages" / "1_Service_Dependency_Graph.py")


class TestScenarioStateSynchronization(unittest.TestCase):
    """Verify st.session_state scenario sync and widget keys across pages."""

    def test_homepage_initializes_default_scenario_state(self) -> None:
        at = AppTest.from_file(HOME_PAGE).run(timeout=20)
        self.assertFalse(at.exception)
        self.assertEqual(
            at.session_state[SCENARIO_STATE_KEY],
            "order-payment-db-cascade",
        )
        self.assertEqual(
            at.sidebar.selectbox(key="home_scenario_selector").value,
            "Payment DB Lock Cascade (Order Flow)",
        )
        self.assertAlmostEqual(
            at.sidebar.slider(key="home_confidence_slider").value,
            0.30,
        )

    def test_graph_page_initializes_default_scenario_state(self) -> None:
        at = AppTest.from_file(GRAPH_PAGE).run(timeout=20)
        self.assertFalse(at.exception)
        self.assertEqual(
            at.session_state[SCENARIO_STATE_KEY],
            "order-payment-db-cascade",
        )
        self.assertEqual(
            at.sidebar.selectbox(
                key="dependency_graph_scenario_selector"
            ).value,
            "Payment DB Lock Cascade (Order Flow)",
        )

    def test_scenario_and_confidence_sync_across_pages(self) -> None:
        at = AppTest.from_file(HOME_PAGE).run(timeout=20)
        self.assertFalse(at.exception)

        # Update scenario and confidence filter on homepage.
        at.sidebar.selectbox(key="home_scenario_selector").select(
            "Auth Service Memory Pressure"
        ).run(timeout=20)
        at.sidebar.slider(key="home_confidence_slider").set_value(0.65).run(
            timeout=20
        )
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state[SCENARIO_STATE_KEY], "auth-memory-leak")
        self.assertAlmostEqual(at.session_state[CONFIDENCE_STATE_KEY], 0.65)
        # Only rank #1 candidate (0.87) >= 0.65 remains shown.
        self.assertEqual(len(at.expander), 1)

        # Switch to Service Dependency Graph page; scenario must stay synchronized.
        at_graph = at.switch_page(GRAPH_PAGE).run(timeout=20)
        self.assertFalse(at_graph.exception)
        self.assertEqual(
            at_graph.session_state[SCENARIO_STATE_KEY], "auth-memory-leak"
        )
        self.assertEqual(
            at_graph.sidebar.selectbox(
                key="dependency_graph_scenario_selector"
            ).value,
            "Auth Service Memory Pressure",
        )

        # Switch scenario on the Graph page and navigate back to homepage.
        at_graph.sidebar.selectbox(
            key="dependency_graph_scenario_selector"
        ).select("Checkout Latency Cascade").run(timeout=20)
        self.assertFalse(at_graph.exception)
        self.assertEqual(
            at_graph.session_state[SCENARIO_STATE_KEY],
            "checkout-latency-cascade",
        )

        at_home_again = at_graph.switch_page(HOME_PAGE).run(timeout=20)
        self.assertFalse(at_home_again.exception)
        self.assertEqual(
            at_home_again.session_state[SCENARIO_STATE_KEY],
            "checkout-latency-cascade",
        )
        self.assertEqual(
            at_home_again.sidebar.selectbox(key="home_scenario_selector").value,
            "Checkout Latency Cascade",
        )
        self.assertEqual(
            at_home_again.subheader[0].value,
            "Incident: Checkout Latency Cascade",
        )
        self.assertAlmostEqual(
            at_home_again.sidebar.slider(key="home_confidence_slider").value,
            0.65,
        )

    def test_invalid_session_state_falls_back_to_first_scenario(self) -> None:
        provider = MockCausalLensProvider()
        first_id = provider.list_scenarios()[0].scenario_id

        at = AppTest.from_file(HOME_PAGE)
        at.session_state[SCENARIO_STATE_KEY] = "non-existent-scenario"
        at.run(timeout=20)
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state[SCENARIO_STATE_KEY], first_id)


if __name__ == "__main__":
    unittest.main()
