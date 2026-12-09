"""Abstract data provider interface for CausalLens backend integration."""

from typing import List, Protocol

from causallens.models.schemas import IncidentSummary, ScenarioBundle


class CausalLensDataProvider(Protocol):
    """Contract that any backend or simulator adapter must implement."""

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available failure scenarios for selection in the UI."""
        ...

    def get_scenario_bundle(self, scenario_id: str) -> ScenarioBundle:
        """Return the full root-cause, service-health, and telemetry bundle."""
        ...

