"""Modular NetworkX dependency graph construction and failure impact analysis."""

from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

import networkx as nx

from causallens.models.schemas import RootCauseCandidate, ScenarioBundle, ServiceHealth

HEALTH_COLORS: Dict[str, str] = {
    "Critical": "#D93025",
    "Degraded": "#F9AB00",
    "Healthy": "#1E8E3E",
    "Unknown": "#5F6368",
}

ROLE_INITIAL_FAILURE = "Initial Failing Component"
ROLE_DOWNSTREAM_AFFECTED = "Downstream Affected Service"
ROLE_UNAFFECTED = "Healthy / Unaffected"

TIER_ROOT_FAILURE = "Root Failure"
TIER_DIRECT_IMPACT = "Direct Impact"
TIER_INDIRECT_IMPACT = "Indirect Impact"
TIER_UNAFFECTED = "Unaffected"


@dataclass(frozen=True)
class GraphSummary:
    """High-level summary metrics derived from a service dependency graph."""

    total_services: int
    total_dependencies: int
    initial_failing_service: Optional[str]
    downstream_affected_services: List[str]
    unaffected_services: List[str]


def identify_initial_failing_service(bundle: ScenarioBundle) -> Optional[str]:
    """Identify the primary root-cause service for a scenario bundle."""
    known_services = {svc.service for svc in bundle.services}
    ranked: List[RootCauseCandidate] = sorted(
        bundle.root_causes, key=lambda candidate: candidate.rank
    )
    for candidate in ranked:
        if candidate.service in known_services:
            return candidate.service

    for svc in bundle.services:
        if svc.status == "Critical":
            return svc.service
    return None


def get_downstream_affected_services(
    graph: nx.DiGraph, initial_service: Optional[str]
) -> Set[str]:
    """Return services impacted by the initial failing component.

    Edges follow caller -> dependency semantics, so any service that directly or
    transitively depends on `initial_service` (its NetworkX ancestors) is affected
    downstream of the failure propagation.
    """
    if not initial_service or initial_service not in graph:
        return set()
    return set(nx.ancestors(graph, initial_service))


def classify_downstream_impact(
    graph: nx.DiGraph, initial_service: Optional[str]
) -> Tuple[List[str], List[str]]:
    """Split affected downstream services into (direct_impact, indirect_impact).

    A service is directly affected if it has a direct dependency edge to
    `initial_service` (1 hop). All remaining downstream affected services are
    indirectly affected (2+ hops).
    """
    affected = get_downstream_affected_services(graph, initial_service)
    if not affected or not initial_service:
        return [], []

    direct_set = {
        svc for svc in affected if graph.has_edge(svc, initial_service)
    }
    indirect_set = affected - direct_set
    return sorted(direct_set), sorted(indirect_set)


def build_dependency_graph(bundle: ScenarioBundle) -> nx.DiGraph:
    """Build an annotated NetworkX DiGraph from a ScenarioBundle."""
    graph = nx.DiGraph()
    service_map: Dict[str, ServiceHealth] = {
        svc.service: svc for svc in bundle.services
    }
    root_cause_map: Dict[str, RootCauseCandidate] = {
        rc.service: rc for rc in bundle.root_causes
    }

    for svc in bundle.services:
        rc = root_cause_map.get(svc.service)
        graph.add_node(
            svc.service,
            status=svc.status,
            health_color=HEALTH_COLORS.get(svc.status, HEALTH_COLORS["Unknown"]),
            latency_p95_ms=svc.latency_p95_ms,
            error_rate_pct=svc.error_rate_pct,
            cpu_pct=svc.cpu_pct,
            upstream_dependencies=list(svc.upstream_dependencies),
            root_cause_rank=rc.rank if rc else None,
            root_cause_confidence=rc.confidence if rc else None,
            fault_type=rc.fault_type if rc else None,
            explanation=rc.explanation if rc else None,
        )

    for svc in bundle.services:
        for dep in svc.upstream_dependencies:
            if dep not in service_map and dep not in graph:
                graph.add_node(
                    dep,
                    status="Unknown",
                    health_color=HEALTH_COLORS["Unknown"],
                    latency_p95_ms=0.0,
                    error_rate_pct=0.0,
                    cpu_pct=0.0,
                    upstream_dependencies=[],
                    root_cause_rank=None,
                    root_cause_confidence=None,
                    fault_type=None,
                    explanation=None,
                )
            graph.add_edge(svc.service, dep, relationship="depends_on")

    initial_service = identify_initial_failing_service(bundle)
    affected_services = get_downstream_affected_services(graph, initial_service)
    direct_services, indirect_services = classify_downstream_impact(
        graph, initial_service
    )
    direct_set = set(direct_services)
    indirect_set = set(indirect_services)

    for node in graph.nodes:
        is_initial = node == initial_service
        is_affected = node in affected_services
        if is_initial:
            role = ROLE_INITIAL_FAILURE
            impact_tier = TIER_ROOT_FAILURE
        elif node in direct_set:
            role = ROLE_DOWNSTREAM_AFFECTED
            impact_tier = TIER_DIRECT_IMPACT
        elif node in indirect_set:
            role = ROLE_DOWNSTREAM_AFFECTED
            impact_tier = TIER_INDIRECT_IMPACT
        else:
            role = ROLE_UNAFFECTED
            impact_tier = TIER_UNAFFECTED

        graph.nodes[node]["is_initial_failure"] = is_initial
        graph.nodes[node]["is_downstream_affected"] = is_affected
        graph.nodes[node]["role"] = role
        graph.nodes[node]["impact_tier"] = impact_tier

    impacted_reachable: Set[str] = set()
    if initial_service and initial_service in graph:
        impacted_reachable = affected_services | {initial_service}

    for source, target in graph.edges:
        reaches_initial = (
            initial_service is not None
            and (
                target == initial_service
                or (
                    target in graph
                    and initial_service in nx.descendants(graph, target)
                )
            )
        )
        graph.edges[source, target]["is_impact_path"] = (
            source in impacted_reachable
            and target in impacted_reachable
            and reaches_initial
        )

    return graph


def summarize_graph(graph: nx.DiGraph) -> GraphSummary:
    """Compute summary counts and role groupings from a dependency graph."""
    initial_service: Optional[str] = None
    downstream: List[str] = []
    unaffected: List[str] = []

    for node, attrs in graph.nodes(data=True):
        if attrs.get("is_initial_failure"):
            initial_service = node
        elif attrs.get("is_downstream_affected"):
            downstream.append(node)
        else:
            unaffected.append(node)

    return GraphSummary(
        total_services=graph.number_of_nodes(),
        total_dependencies=graph.number_of_edges(),
        initial_failing_service=initial_service,
        downstream_affected_services=sorted(downstream),
        unaffected_services=sorted(unaffected),
    )


def compute_hierarchical_layout(
    graph: nx.DiGraph,
) -> Dict[str, Tuple[float, float]]:
    """Compute left-to-right layered positions for DAGs, with spring fallback."""
    if graph.number_of_nodes() == 0:
        return {}

    if nx.is_directed_acyclic_graph(graph):
        generations = list(nx.topological_generations(graph))
        positions: Dict[str, Tuple[float, float]] = {}
        num_layers = len(generations)
        for layer_idx, layer_nodes in enumerate(generations):
            ordered = sorted(layer_nodes)
            count = len(ordered)
            x = float(layer_idx) if num_layers > 1 else 0.0
            for item_idx, node in enumerate(ordered):
                y = (count - 1) / 2.0 - float(item_idx)
                positions[node] = (x, y)
        return positions

    spring_pos = nx.spring_layout(graph, seed=42)
    return {node: (float(coords[0]), float(coords[1])) for node, coords in spring_pos.items()}

