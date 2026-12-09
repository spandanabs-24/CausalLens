"""Reusable Blast Radius Analysis service decoupled from Streamlit UI."""

from dataclasses import asdict
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple

import networkx as nx

from causallens.models.schemas import (
    BlastRadiusImpactItem,
    BlastRadiusReport,
    IncidentSummary,
    ScenarioBundle,
    ServiceLogEntry,
    SimulatedRequestTrace,
    SimulationRunResult,
)
from causallens.services.data_provider import CausalLensDataProvider
from causallens.services.dependency_graph import (
    TIER_DIRECT_IMPACT,
    TIER_INDIRECT_IMPACT,
    build_dependency_graph,
    classify_downstream_impact,
    compute_hop_distances,
    dependency_graph_to_dict,
    get_dependency_chains,
    parse_simulation_logs_and_traces,
    summarize_graph,
)
from causallens.services.simulation_provider import (
    load_simulation_json,
    scenario_bundle_from_dict,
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
        report, _ = self._analyze_with_provider_context(scenario_id, bundle)
        return report

    def analyze_with_graph(
        self, scenario_id: str
    ) -> Tuple[BlastRadiusReport, nx.DiGraph]:
        """Analyze blast radius and return both the report and NetworkX graph."""
        bundle = self._data_provider.get_scenario_bundle(scenario_id)
        return self._analyze_with_provider_context(scenario_id, bundle)

    def _analyze_with_provider_context(
        self, scenario_id: str, bundle: ScenarioBundle
    ) -> Tuple[BlastRadiusReport, nx.DiGraph]:
        """Pass optional Member 1 logs/traces if the provider exposes them."""
        logs: Optional[Sequence[ServiceLogEntry]] = None
        traces: Optional[Sequence[SimulatedRequestTrace]] = None
        get_run = getattr(self._data_provider, "get_simulation_run", None)
        if callable(get_run):
            sim_run = get_run(scenario_id)
            logs = sim_run.logs
            traces = sim_run.traces
        return self.analyze_bundle(bundle, logs=logs, traces=traces)

    @staticmethod
    def analyze_bundle(
        bundle: ScenarioBundle,
        logs: Optional[Sequence[ServiceLogEntry]] = None,
        traces: Optional[Sequence[SimulatedRequestTrace]] = None,
    ) -> Tuple[BlastRadiusReport, nx.DiGraph]:
        """Compute blast radius report from a ScenarioBundle using dependency_graph."""
        graph = build_dependency_graph(bundle, logs=logs, traces=traces)
        summary = summarize_graph(graph)
        initial_service = summary.initial_failing_service

        direct_services, indirect_services = classify_downstream_impact(
            graph, initial_service
        )
        hop_distances = compute_hop_distances(graph, initial_service)

        impact_items: List[BlastRadiusImpactItem] = []
        if initial_service and initial_service in graph:
            for svc_name in direct_services + indirect_services:
                is_direct = svc_name in direct_services
                impact_type = (
                    TIER_DIRECT_IMPACT if is_direct else TIER_INDIRECT_IMPACT
                )
                paths = get_dependency_chains(graph, svc_name, initial_service)
                hop_distance = hop_distances.get(
                    svc_name,
                    (len(paths[0]) - 1) if paths else (1 if is_direct else 2),
                )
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
                        dependency_paths=paths,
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

    @classmethod
    def analyze_simulation_run(
        cls, result: SimulationRunResult
    ) -> Tuple[BlastRadiusReport, nx.DiGraph]:
        """Compute blast radius directly from a Member 1 SimulationRunResult."""
        return cls.analyze_bundle(
            result.bundle, logs=result.logs, traces=result.traces
        )

    @classmethod
    def analyze_from_json(
        cls, source: Path | str | Dict[str, Any]
    ) -> Tuple[BlastRadiusReport, nx.DiGraph]:
        """Load Member 1 simulation JSON (path or dict) and compute blast radius."""
        payload = (
            dict(source) if isinstance(source, dict) else load_simulation_json(source)
        )
        bundle = scenario_bundle_from_dict(payload)
        logs, traces = parse_simulation_logs_and_traces(payload)
        return cls.analyze_bundle(bundle, logs=logs, traces=traces)

    @staticmethod
    def report_to_dict(report: BlastRadiusReport) -> Dict[str, Any]:
        """Serialize a BlastRadiusReport to a JSON-ready dictionary."""
        return asdict(report)

    def to_json_dict(
        self, scenario_id: str, include_graph: bool = False
    ) -> Dict[str, Any]:
        """Return a JSON-serializable blast radius payload (with optional graph)."""
        bundle = self._data_provider.get_scenario_bundle(scenario_id)
        report, graph = self._analyze_with_provider_context(scenario_id, bundle)
        if not include_graph:
            return self.report_to_dict(report)
        return {
            "blast_radius": self.report_to_dict(report),
            "dependency_graph": dependency_graph_to_dict(graph, bundle),
        }

    def to_json_string(
        self,
        scenario_id: str,
        include_graph: bool = False,
        indent: int = 2,
    ) -> str:
        """Serialize blast radius (and optionally graph) output to formatted JSON."""
        return json.dumps(
            self.to_json_dict(scenario_id, include_graph=include_graph),
            indent=indent,
        )

