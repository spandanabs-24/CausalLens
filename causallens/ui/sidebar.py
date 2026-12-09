"""Sidebar controls for scenario selection and display filters."""

from typing import Dict, List, Tuple

import streamlit as st

from causallens.models.schemas import IncidentSummary

SCENARIO_STATE_KEY = "selected_scenario_id"
CONFIDENCE_STATE_KEY = "min_confidence"
DEFAULT_MIN_CONFIDENCE = 0.30


def sync_scenario_state(
    scenarios: List[IncidentSummary],
    default_scenario_id: str | None = None,
) -> str:
    """Ensure st.session_state holds a valid selected_scenario_id and return it."""
    if not scenarios:
        raise ValueError("At least one scenario is required to render the sidebar.")

    valid_ids = [item.scenario_id for item in scenarios]
    fallback_id = (
        default_scenario_id
        if default_scenario_id in valid_ids
        else valid_ids[0]
    )

    current_id = st.session_state.get(SCENARIO_STATE_KEY)
    if current_id not in valid_ids:
        st.session_state[SCENARIO_STATE_KEY] = fallback_id

    return str(st.session_state[SCENARIO_STATE_KEY])


def _on_scenario_change(widget_key: str, title_to_id: Dict[str, str]) -> None:
    """Persist the newly selected scenario ID into shared session state."""
    selected_title = st.session_state.get(widget_key)
    if selected_title in title_to_id:
        st.session_state[SCENARIO_STATE_KEY] = title_to_id[selected_title]


def _on_confidence_change(widget_key: str) -> None:
    """Persist the minimum confidence filter into shared session state."""
    st.session_state[CONFIDENCE_STATE_KEY] = float(
        st.session_state.get(widget_key, DEFAULT_MIN_CONFIDENCE)
    )


def render_sidebar(
    scenarios: List[IncidentSummary],
    show_confidence_filter: bool = True,
    page_key: str = "default",
) -> Tuple[str, float]:
    """Render scenario selection and return (selected_scenario_id, min_confidence)."""
    selected_scenario_id = sync_scenario_state(scenarios)
    title_to_id = {item.title: item.scenario_id for item in scenarios}
    id_to_title = {item.scenario_id: item.title for item in scenarios}
    titles = list(title_to_id.keys())
    selected_title = id_to_title[selected_scenario_id]

    scenario_widget_key = f"{page_key}_scenario_selector"
    confidence_widget_key = f"{page_key}_confidence_slider"

    if CONFIDENCE_STATE_KEY not in st.session_state:
        st.session_state[CONFIDENCE_STATE_KEY] = DEFAULT_MIN_CONFIDENCE

    with st.sidebar:
        st.header("CausalLens Controls")
        st.caption("Simulated Microservice Failure Scenarios (Mock Data)")

        if scenario_widget_key in st.session_state:
            st.session_state[scenario_widget_key] = selected_title
            chosen_title = st.selectbox(
                "Failure Scenario",
                options=titles,
                key=scenario_widget_key,
                on_change=_on_scenario_change,
                args=(scenario_widget_key, title_to_id),
            )
        else:
            chosen_title = st.selectbox(
                "Failure Scenario",
                options=titles,
                index=titles.index(selected_title),
                key=scenario_widget_key,
                on_change=_on_scenario_change,
                args=(scenario_widget_key, title_to_id),
            )

        selected_scenario_id = title_to_id[chosen_title]
        st.session_state[SCENARIO_STATE_KEY] = selected_scenario_id

        min_confidence = float(st.session_state[CONFIDENCE_STATE_KEY])
        if show_confidence_filter:
            if confidence_widget_key in st.session_state:
                st.session_state[confidence_widget_key] = min_confidence
                min_confidence = st.slider(
                    "Min Root Cause Confidence",
                    min_value=0.0,
                    max_value=1.0,
                    step=0.05,
                    key=confidence_widget_key,
                    on_change=_on_confidence_change,
                    args=(confidence_widget_key,),
                )
            else:
                min_confidence = st.slider(
                    "Min Root Cause Confidence",
                    min_value=0.0,
                    max_value=1.0,
                    value=min_confidence,
                    step=0.05,
                    key=confidence_widget_key,
                    on_change=_on_confidence_change,
                    args=(confidence_widget_key,),
                )
            st.session_state[CONFIDENCE_STATE_KEY] = float(min_confidence)

        st.divider()
        st.info(
            "Currently using `MockCausalLensProvider`. Backend engineers can "
            "plug in a live causal inference engine via `CausalLensDataProvider`."
        )

    return selected_scenario_id, min_confidence
