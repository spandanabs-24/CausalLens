"""Reusable Blast Radius Analysis service decoupled from Streamlit UI."""

from typing import List, Protocol, Tuple

import networkx as nx

from causallens.models.schemas import (
    BlastRadiusImpactItem,
    BlastRadiusReport,
    IncidentSummary,
    ScenarioBundle,
)
from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.dependency_graph import (
    TIER_DIRECT_IMPACT,
    TIER_INDIRECT_IMPACT,
    build_dependency_graph,
    classify_downstream_impact,
    summarize_graph,
)


class BlastRadiusProvider(Protocol):
    """Contract for blast radius analysis engines (UI or FastAPI compatible)."""

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available incident scenarios."""
        ...

    def analyze(self, scenario_id: str) -> BlastRadiusReport:
        """Compute blast radius impact report for a scenario."""
        ...


class BlastRadiusService:
    """Computes direct and indirect downstream impact from the dependency graph."""

    def __init__(self, data_provider: CausalLensDataProvider) -> None:
        self._data_provider = data_provider

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available scenarios from the underlying data provider."""
        return self._data_provider.list_scenarios()

    def analyze(self, scenario_id: str) -> BlastRadiusReport:
        """Analyze blast radius for the given scenario_id."""
        bundle = self._data_provider.get_scenario_bundle(scenario_id)
        report, _ = self.analyze_bundle(bundle)
        return report

    def analyze_with_graph(
        self, scenario_id: str
    ) -> Tuple[BlastRadiusReport, nx.DiGraph]:
        """Analyze blast radius and return both the report and NetworkX graph."""
        bundle = self._data_provider.get_scenario_bundle(scenario_id)
        return self.analyze_bundle(bundle)

    @staticmethod
    def analyze_bundle(
        bundle: ScenarioBundle,
    ) -> Tuple[BlastRadiusReport, nx.DiGraph]:
        """Compute blast radius report from a ScenarioBundle using dependency_graph."""
        graph = build_dependency_graph(bundle)
        summary = summarize_graph(graph)
        initial_service = summary.initial_failing_service

        direct_services, indirect_services = classify_downstream_impact(
            graph, initial_service
        )

        impact_items: List[BlastRadiusImpactItem] = []
        if initial_service and initial_service in graph:
            for svc_name in direct_services + indirect_services:
                is_direct = svc_name in direct_services
                impact_type = (
                    TIER_DIRECT_IMPACT if is_direct else TIER_INDIRECT_IMPACT
                )
                paths = sorted(
                    nx.all_simple_paths(
                        graph, source=svc_name, target=initial_service
                    ),
                    key=lambda p: (len(p), p),
                )
                hop_distance = (len(paths[0]) - 1) if paths else (1 if is_direct else 2)
                attrs = graph.nodes[svc_name]

                if is_direct:
                    reason = (
                        f"{svc_name} has a direct dependency on {initial_service}."
                    )
                else:
                    via = (
                        " ➔ ".join(paths[0][1:-1])
                        if paths and len(paths[0]) > 2
                        else "intermediate services"
                    )
                    reason = (
                        f"{svc_name} depends indirectly on {initial_service} "
                        f"via {via} ({hop_distance} hops)."
                    )

                impact_items.append(
                    BlastRadiusImpactItem(
                        service=svc_name,
                        impact_type=impact_type,
                        hop_distance=hop_distance,
                        health_status=str(attrs.get("status", "Unknown")),
                        latency_p95_ms=float(attrs.get("latency_p95_ms", 0.0)),
                        error_rate_pct=float(attrs.get("error_rate_pct", 0.0)),
                        dependency_paths=[list(p) for p in paths],
                        reason=reason,
                    )
                )

        impact_items.sort(key=lambda item: (item.hop_distance, item.service))
        total_affected = len(direct_services) + len(indirect_services)

        report = BlastRadiusReport(
            scenario_id=bundle.incident.scenario_id,
            incident=bundle.incident,
            initial_failing_service=initial_service,
            direct_affected_services=direct_services,
            indirect_affected_services=indirect_services,
            total_affected_count=total_affected,
            unaffected_services=summary.unaffected_services,
            impact_items=impact_items,
            has_downstream_impact=total_affected > 0,
            is_simulated_data=True,
        )
        return report, graph

