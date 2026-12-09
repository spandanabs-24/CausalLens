"""Modular NetworkX dependency graph construction and failure impact analysis."""

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import networkx as nx

from causallens.models.schemas import (
    DependencyGraphEdge,
    DependencyGraphNode,
    DependencyGraphReport,
    RootCauseCandidate,
    ScenarioBundle,
    ServiceHealth,
    ServiceLogEntry,
    SimulatedRequestTrace,
    SimulationRunResult,
)
from causallens.services.simulation_provider import (
    load_simulation_json,
    scenario_bundle_from_dict,
)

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

UNHEALTHY_STATUSES = {"Critical", "Degraded"}


@dataclass(frozen=True)
class GraphSummary:
    """High-level summary metrics derived from a service dependency graph."""

    total_services: int
    total_dependencies: int
    initial_failing_service: Optional[str]
    downstream_affected_services: List[str]
    unaffected_services: List[str]


def _build_raw_topology(bundle: ScenarioBundle) -> nx.DiGraph:
    """Construct the directed caller -> dependency topology from a ScenarioBundle."""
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

    return graph


def _collect_telemetry_signals(
    bundle: ScenarioBundle,
) -> Tuple[Dict[str, Optional[str]], Dict[str, float]]:
    """Extract earliest anomaly timestamp and peak latency ratio per service."""
    by_service: Dict[str, List[Tuple[str, float, float]]] = {}
    for point in bundle.telemetry:
        by_service.setdefault(point.service, []).append(
            (point.timestamp, point.latency_ms, point.error_rate_pct)
        )

    onset_by_service: Dict[str, Optional[str]] = {}
    ratio_by_service: Dict[str, float] = {}

    for svc_name, series in by_service.items():
        ordered = sorted(series, key=lambda item: item[0])
        baseline_latency = max(1.0, min(item[1] for item in ordered))
        peak_latency = max(item[1] for item in ordered)
        ratio_by_service[svc_name] = peak_latency / baseline_latency

        onset_ts: Optional[str] = None
        for ts, lat, err in ordered:
            if err >= 1.0 or (lat >= 100.0 and lat >= baseline_latency * 3.0):
                onset_ts = ts
                break
        onset_by_service[svc_name] = onset_ts

    return onset_by_service, ratio_by_service


def _collect_log_and_trace_signals(
    known_services: Set[str],
    logs: Optional[Sequence[ServiceLogEntry]],
    traces: Optional[Sequence[SimulatedRequestTrace]],
    graph: nx.DiGraph,
) -> Tuple[
    Dict[str, int],
    Dict[str, int],
    Dict[str, Optional[str]],
    Dict[str, int],
    Dict[str, int],
    Set[str],
]:
    """Summarize origin errors, cascaded errors, earliest error timestamps, and trace roots."""
    origin_errors: Dict[str, int] = {}
    cascaded_errors: Dict[str, int] = {}
    earliest_error_ts: Dict[str, Optional[str]] = {}
    root_origin_mentions: Dict[str, int] = {}
    independent_trace_failures: Dict[str, int] = {}
    faulted_in_logs_or_traces: Set[str] = set()

    if logs:
        for entry in logs:
            if entry.service not in known_services:
                continue
            if entry.level != "ERROR" and entry.status not in {"ERROR", "TIMEOUT"}:
                continue

            faulted_in_logs_or_traces.add(entry.service)
            prev_ts = earliest_error_ts.get(entry.service)
            if prev_ts is None or entry.timestamp < prev_ts:
                earliest_error_ts[entry.service] = entry.timestamp

            details = entry.error_details or {}
            blamed = (
                details.get("upstream_service")
                or details.get("failed_dependency")
                or details.get("caused_by")
            )
            root_origin = details.get("root_origin")
            if isinstance(root_origin, str) and root_origin in known_services:
                root_origin_mentions[root_origin] = (
                    root_origin_mentions.get(root_origin, 0) + 1
                )

            if isinstance(blamed, str) and blamed != entry.service and blamed in known_services:
                cascaded_errors[entry.service] = (
                    cascaded_errors.get(entry.service, 0) + 1
                )
            else:
                origin_errors[entry.service] = origin_errors.get(entry.service, 0) + 1

    if traces:
        for trace in traces:
            failed_set = {svc for svc in trace.failed_services if svc in known_services}
            faulted_in_logs_or_traces.update(failed_set)
            for svc in failed_set:
                deps = set(graph.successors(svc)) if svc in graph else set()
                if not (deps & failed_set):
                    independent_trace_failures[svc] = (
                        independent_trace_failures.get(svc, 0) + 1
                    )

    return (
        origin_errors,
        cascaded_errors,
        earliest_error_ts,
        root_origin_mentions,
        independent_trace_failures,
        faulted_in_logs_or_traces,
    )


def _infer_initial_failing_service(
    bundle: ScenarioBundle,
    graph: nx.DiGraph,
    logs: Optional[Sequence[ServiceLogEntry]] = None,
    traces: Optional[Sequence[SimulatedRequestTrace]] = None,
) -> Optional[str]:
    """Deterministically infer the initial failing service from multi-signal evidence."""
    service_map: Dict[str, ServiceHealth] = {
        svc.service: svc for svc in bundle.services
    }
    known_services = set(service_map.keys())
    if not known_services:
        return None

    (
        origin_errors,
        cascaded_errors,
        earliest_error_ts,
        root_origin_mentions,
        independent_trace_failures,
        faulted_in_logs_or_traces,
    ) = _collect_log_and_trace_signals(known_services, logs, traces, graph)

    candidates: Set[str] = {
        svc.service
        for svc in bundle.services
        if svc.status in UNHEALTHY_STATUSES or svc.error_rate_pct > 0.0
    }
    candidates.update(faulted_in_logs_or_traces)

    if not candidates:
        return None

    onset_by_service, ratio_by_service = _collect_telemetry_signals(bundle)
    candidate_onsets = sorted(
        {onset_by_service[svc] for svc in candidates if onset_by_service.get(svc)}
    )
    onset_rank = {ts: idx for idx, ts in enumerate(candidate_onsets)}

    candidate_log_ts = sorted(
        {earliest_error_ts[svc] for svc in candidates if earliest_error_ts.get(svc)}
    )
    log_ts_rank = {ts: idx for idx, ts in enumerate(candidate_log_ts)}

    scored: List[Tuple[float, int, int, str]] = []
    for svc_name in sorted(candidates):
        svc = service_map[svc_name]
        score = 0.0

        # 1. Service health severity & local error/resource saturation signals.
        if svc.status == "Critical":
            score += 15.0
        elif svc.status == "Degraded":
            score += 8.0
        score += min(15.0, svc.error_rate_pct * 0.5)
        if svc.cpu_pct >= 70.0:
            score += 5.0

        # 2. Temporal precedence from telemetry windows & latency surge magnitude.
        svc_onset = onset_by_service.get(svc_name)
        if svc_onset is not None:
            rank_pos = onset_rank.get(svc_onset, len(onset_rank))
            score += max(0.0, 30.0 - 10.0 * rank_pos)
        lat_ratio = ratio_by_service.get(svc_name, 1.0)
        score += min(12.0, max(0.0, lat_ratio - 1.5) * 1.5)

        # 3. Log & trace fault attribution (origin errors vs. blamed downstream errors).
        score += min(20.0, origin_errors.get(svc_name, 0) * 4.0)
        score -= min(18.0, cascaded_errors.get(svc_name, 0) * 3.0)
        svc_log_ts = earliest_error_ts.get(svc_name)
        if svc_log_ts is not None:
            score += max(0.0, 15.0 - 5.0 * log_ts_rank.get(svc_log_ts, 0))
        score += min(12.0, root_origin_mentions.get(svc_name, 0) * 3.0)
        score += min(15.0, independent_trace_failures.get(svc_name, 0) * 3.0)

        # 4. Dependency direction corroboration (without assuming leaf == root cause).
        unhealthy_deps = [
            dep for dep in graph.successors(svc_name) if dep in candidates
        ]
        if not unhealthy_deps:
            score += 22.0
        else:
            score -= 12.0 * min(len(unhealthy_deps), 2)

        unhealthy_callers = [
            caller for caller in nx.ancestors(graph, svc_name) if caller in candidates
        ]
        score += 4.0 * min(len(unhealthy_callers), 4)

        is_critical = 1 if svc.status == "Critical" else 0
        scored.append((score, is_critical, -len(unhealthy_deps), svc_name))

    # Pick highest score, then Critical status, fewer unhealthy dependencies, alphabetical.
    best = min(
        scored,
        key=lambda item: (-item[0], -item[1], -item[2], item[3]),
    )
    return best[3]


def identify_initial_failing_service(
    bundle: ScenarioBundle,
    graph: Optional[nx.DiGraph] = None,
    logs: Optional[Sequence[ServiceLogEntry]] = None,
    traces: Optional[Sequence[SimulatedRequestTrace]] = None,
) -> Optional[str]:
    """Identify the primary root-cause service for a scenario bundle.

    Uses ranked `root_causes` when present; otherwise infers the failing origin
    deterministically from dependency direction, health, telemetry, logs, and traces.
    Returns None when no fault is established.
    """
    known_services = {svc.service for svc in bundle.services}
    ranked: List[RootCauseCandidate] = sorted(
        bundle.root_causes, key=lambda candidate: candidate.rank
    )
    for candidate in ranked:
        if candidate.service in known_services:
            return candidate.service

    topo_graph = graph if graph is not None else _build_raw_topology(bundle)
    return _infer_initial_failing_service(
        bundle=bundle,
        graph=topo_graph,
        logs=logs,
        traces=traces,
    )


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


def compute_hop_distances(
    graph: nx.DiGraph, initial_service: Optional[str]
) -> Dict[str, int]:
    """Compute shortest caller-to-failure hop distances starting from `initial_service`."""
    if not initial_service or initial_service not in graph:
        return {}
    reverse_graph = graph.reverse(copy=False)
    return {
        node: int(dist)
        for node, dist in nx.shortest_path_length(
            reverse_graph, source=initial_service
        ).items()
    }


def get_service_dependencies(
    graph: nx.DiGraph, service: str, transitive: bool = False
) -> List[str]:
    """Return direct or transitive dependencies that `service` calls."""
    if service not in graph:
        return []
    nodes = nx.descendants(graph, service) if transitive else graph.successors(service)
    return sorted(nodes)


def get_service_dependents(
    graph: nx.DiGraph, service: str, transitive: bool = False
) -> List[str]:
    """Return direct or transitive callers that depend on `service`."""
    if service not in graph:
        return []
    nodes = nx.ancestors(graph, service) if transitive else graph.predecessors(service)
    return sorted(nodes)


def get_dependency_chains(
    graph: nx.DiGraph, caller: str, dependency: str
) -> List[List[str]]:
    """Return all simple directed paths from `caller` to `dependency`."""
    if caller not in graph or dependency not in graph:
        return []
    paths = [list(p) for p in nx.all_simple_paths(graph, source=caller, target=dependency)]
    return sorted(paths, key=lambda p: (len(p), p))


def _annotate_edge_trace_stats(
    graph: nx.DiGraph,
    traces: Optional[Sequence[SimulatedRequestTrace]],
) -> None:
    """Attach observed/failed call counts from Member 1 traces onto directed edges."""
    if not traces:
        return

    edge_observed: Dict[Tuple[str, str], int] = {}
    edge_failed: Dict[Tuple[str, str], int] = {}
    for trace in traces:
        involved = set(trace.service_request_ids.keys())
        failed_set = set(trace.failed_services)
        for source, target in graph.edges:
            if source in involved and target in involved:
                edge_observed[(source, target)] = (
                    edge_observed.get((source, target), 0) + 1
                )
                if source in failed_set and target in failed_set:
                    edge_failed[(source, target)] = (
                        edge_failed.get((source, target), 0) + 1
                    )

    for source, target in graph.edges:
        graph.edges[source, target]["observed_calls"] = edge_observed.get(
            (source, target), 0
        )
        graph.edges[source, target]["failed_calls"] = edge_failed.get(
            (source, target), 0
        )


def build_dependency_graph(
    bundle: ScenarioBundle,
    logs: Optional[Sequence[ServiceLogEntry]] = None,
    traces: Optional[Sequence[SimulatedRequestTrace]] = None,
) -> nx.DiGraph:
    """Build an annotated NetworkX DiGraph from a ScenarioBundle."""
    graph = _build_raw_topology(bundle)

    initial_service = identify_initial_failing_service(
        bundle, graph=graph, logs=logs, traces=traces
    )
    affected_services = get_downstream_affected_services(graph, initial_service)
    direct_services, indirect_services = classify_downstream_impact(
        graph, initial_service
    )
    hop_distances = compute_hop_distances(graph, initial_service)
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
        graph.nodes[node]["hop_distance"] = hop_distances.get(node)
        graph.nodes[node]["in_degree"] = int(graph.in_degree(node))
        graph.nodes[node]["out_degree"] = int(graph.out_degree(node))
        graph.nodes[node]["depends_on"] = sorted(graph.successors(node))
        graph.nodes[node]["called_by"] = sorted(graph.predecessors(node))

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

    _annotate_edge_trace_stats(graph, traces)
    return graph


def parse_simulation_logs_and_traces(
    payload: Dict[str, Any],
) -> Tuple[List[ServiceLogEntry], List[SimulatedRequestTrace]]:
    """Deserialize optional Member 1 `logs` and `request_traces` from an exported dict."""
    logs = [ServiceLogEntry(**entry) for entry in payload.get("logs", [])]
    traces = [
        SimulatedRequestTrace(**trace) for trace in payload.get("request_traces", [])
    ]
    return logs, traces


def build_graph_from_simulation(result: SimulationRunResult) -> nx.DiGraph:
    """Build an annotated NetworkX DiGraph from a Member 1 SimulationRunResult."""
    return build_dependency_graph(
        result.bundle, logs=result.logs, traces=result.traces
    )


def build_graph_from_json(
    source: Path | str | Dict[str, Any],
) -> Tuple[ScenarioBundle, nx.DiGraph]:
    """Load Member 1 simulation JSON (path or dict) and build the NetworkX graph."""
    payload = (
        dict(source) if isinstance(source, dict) else load_simulation_json(source)
    )
    bundle = scenario_bundle_from_dict(payload)
    logs, traces = parse_simulation_logs_and_traces(payload)
    graph = build_dependency_graph(bundle, logs=logs, traces=traces)
    return bundle, graph


def dependency_graph_to_report(
    graph: nx.DiGraph,
    bundle: ScenarioBundle,
) -> DependencyGraphReport:
    """Convert an annotated NetworkX graph and ScenarioBundle into a typed report."""
    summary = summarize_graph(graph)
    direct_services, indirect_services = classify_downstream_impact(
        graph, summary.initial_failing_service
    )
    total_affected = len(direct_services) + len(indirect_services)
    blast_radius_pct = (
        round((total_affected / summary.total_services) * 100.0, 1)
        if summary.total_services > 0
        else 0.0
    )

    nodes: List[DependencyGraphNode] = []
    for node_name, attrs in sorted(graph.nodes(data=True), key=lambda item: item[0]):
        nodes.append(
            DependencyGraphNode(
                service=node_name,
                status=str(attrs.get("status", "Unknown")),
                health_color=str(attrs.get("health_color", HEALTH_COLORS["Unknown"])),
                latency_p95_ms=float(attrs.get("latency_p95_ms", 0.0)),
                error_rate_pct=float(attrs.get("error_rate_pct", 0.0)),
                cpu_pct=float(attrs.get("cpu_pct", 0.0)),
                role=str(attrs.get("role", ROLE_UNAFFECTED)),
                impact_tier=str(attrs.get("impact_tier", TIER_UNAFFECTED)),
                hop_distance=attrs.get("hop_distance"),
                is_initial_failure=bool(attrs.get("is_initial_failure", False)),
                is_downstream_affected=bool(attrs.get("is_downstream_affected", False)),
                in_degree=int(attrs.get("in_degree", graph.in_degree(node_name))),
                out_degree=int(attrs.get("out_degree", graph.out_degree(node_name))),
                depends_on=list(
                    attrs.get("depends_on", sorted(graph.successors(node_name)))
                ),
                called_by=list(
                    attrs.get("called_by", sorted(graph.predecessors(node_name)))
                ),
                root_cause_rank=attrs.get("root_cause_rank"),
                root_cause_confidence=attrs.get("root_cause_confidence"),
                fault_type=attrs.get("fault_type"),
            )
        )

    edges: List[DependencyGraphEdge] = []
    for source, target, attrs in sorted(
        graph.edges(data=True), key=lambda item: (item[0], item[1])
    ):
        edges.append(
            DependencyGraphEdge(
                source=source,
                target=target,
                relationship=str(attrs.get("relationship", "depends_on")),
                is_impact_path=bool(attrs.get("is_impact_path", False)),
                observed_calls=attrs.get("observed_calls"),
                failed_calls=attrs.get("failed_calls"),
            )
        )

    return DependencyGraphReport(
        scenario_id=bundle.incident.scenario_id,
        incident=bundle.incident,
        total_services=summary.total_services,
        total_dependencies=summary.total_dependencies,
        initial_failing_service=summary.initial_failing_service,
        direct_affected_services=direct_services,
        indirect_affected_services=indirect_services,
        unaffected_services=summary.unaffected_services,
        blast_radius_pct=blast_radius_pct,
        nodes=nodes,
        edges=edges,
        is_simulated_data=True,
    )


def dependency_graph_to_dict(
    graph: nx.DiGraph,
    bundle: ScenarioBundle,
) -> Dict[str, Any]:
    """Serialize an annotated NetworkX dependency graph to a JSON-ready dictionary."""
    return asdict(dependency_graph_to_report(graph, bundle))


def dependency_graph_to_json(
    graph: nx.DiGraph,
    bundle: ScenarioBundle,
    indent: int = 2,
) -> str:
    """Serialize an annotated NetworkX dependency graph to a formatted JSON string."""
    return json.dumps(dependency_graph_to_dict(graph, bundle), indent=indent)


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

