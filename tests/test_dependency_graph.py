"""Tests for Member 2 NetworkX dependency graph, root-failure inference, blast radius, and JSON APIs."""

from dataclasses import replace
import json
from pathlib import Path
import unittest

import causallens.services as services_pkg
from causallens.models.schemas import (
    DependencyGraphReport,
    FaultInjectionConfig,
    IncidentSummary,
    ScenarioBundle,
    ServiceHealth,
    ServiceLogEntry,
    TelemetryPoint,
)
from causallens.services import (
    BlastRadiusService,
    build_dependency_graph,
    build_graph_from_json,
    build_graph_from_simulation,
    classify_downstream_impact,
    compute_hop_distances,
    dependency_graph_to_dict,
    dependency_graph_to_json,
    dependency_graph_to_report,
    get_dependency_chains,
    get_service_dependencies,
    get_service_dependents,
    identify_initial_failing_service,
    summarize_graph,
)
from causallens.services.mock_provider import MockCausalLensProvider
from causallens.services.simulation_provider import (
    DEFAULT_SAMPLE_DIR,
    PaymentDBSimulationRunner,
    SimulatedCausalLensProvider,
    load_simulation_json,
)


class TestDependencyGraphAndRelationships(unittest.TestCase):
    """Verify NetworkX graph construction, relationships, and cycle handling."""

    def test_order_payment_graph_relationships_and_hop_distances(self) -> None:
        provider = MockCausalLensProvider()
        bundle = provider.get_scenario_bundle("order-payment-db-cascade")
        graph = build_dependency_graph(bundle)
        summary = summarize_graph(graph)

        self.assertEqual(summary.total_services, 5)
        self.assertEqual(summary.total_dependencies, 5)
        self.assertEqual(summary.initial_failing_service, "Payment DB")
        self.assertEqual(
            summary.downstream_affected_services,
            ["Notification Service", "Order Service", "Payment Service"],
        )
        self.assertEqual(summary.unaffected_services, ["Inventory Service"])

        self.assertEqual(
            get_service_dependencies(graph, "Order Service"),
            ["Inventory Service", "Notification Service", "Payment Service"],
        )
        self.assertEqual(
            get_service_dependencies(graph, "Order Service", transitive=True),
            ["Inventory Service", "Notification Service", "Payment DB", "Payment Service"],
        )
        self.assertEqual(
            get_service_dependents(graph, "Payment DB"),
            ["Payment Service"],
        )
        self.assertEqual(
            get_service_dependents(graph, "Payment DB", transitive=True),
            ["Notification Service", "Order Service", "Payment Service"],
        )
        self.assertEqual(
            get_dependency_chains(graph, "Order Service", "Payment DB"),
            [
                ["Order Service", "Payment Service", "Payment DB"],
                ["Order Service", "Notification Service", "Payment Service", "Payment DB"],
            ],
        )

        hop_distances = compute_hop_distances(graph, "Payment DB")
        self.assertEqual(hop_distances["Payment DB"], 0)
        self.assertEqual(hop_distances["Payment Service"], 1)
        self.assertEqual(hop_distances["Notification Service"], 2)
        self.assertEqual(hop_distances["Order Service"], 2)
        self.assertNotIn("Inventory Service", hop_distances)

        self.assertEqual(graph.nodes["Payment DB"]["hop_distance"], 0)
        self.assertEqual(graph.nodes["Order Service"]["out_degree"], 3)
        self.assertEqual(graph.nodes["Payment DB"]["in_degree"], 1)
        self.assertIsNone(graph.nodes["Inventory Service"]["hop_distance"])

        # Impact path edges exclude Inventory Service edge.
        self.assertFalse(graph.edges["Order Service", "Inventory Service"]["is_impact_path"])
        self.assertTrue(graph.edges["Payment Service", "Payment DB"]["is_impact_path"])

    def test_cyclic_dependencies_do_not_break_graph_or_blast_radius(self) -> None:
        cyclic_bundle = ScenarioBundle(
            incident=IncidentSummary(
                scenario_id="cyclic-mesh",
                title="Cyclic Service Retry Loop",
                severity="High",
                affected_endpoint="POST /cycle",
                impacted_services_count=2,
                mean_detection_time_sec=10,
                top_root_cause="service-b",
                top_confidence=0.80,
                description="Two services with mutual fallback dependency.",
            ),
            root_causes=[],
            services=[
                ServiceHealth("service-a", "Degraded", 480.0, 6.0, 42.0, ["service-b"]),
                ServiceHealth("service-b", "Critical", 910.0, 22.0, 88.0, ["service-a"]),
            ],
            telemetry=[],
        )

        report, graph = BlastRadiusService.analyze_bundle(cyclic_bundle)
        self.assertEqual(report.initial_failing_service, "service-b")
        self.assertEqual(report.direct_affected_services, ["service-a"])
        self.assertEqual(report.indirect_affected_services, [])
        self.assertEqual(graph.nodes["service-a"]["hop_distance"], 1)


class TestFirstFailingComponentIdentification(unittest.TestCase):
    """Verify deterministic multi-signal root-failure identification."""

    def test_returns_none_when_no_fault_is_established(self) -> None:
        normal_json = DEFAULT_SAMPLE_DIR / "payment_db_normal.json"
        bundle, graph = build_graph_from_json(normal_json)

        self.assertIsNone(identify_initial_failing_service(bundle))
        self.assertIsNone(summarize_graph(graph).initial_failing_service)
        self.assertEqual(classify_downstream_impact(graph, None), ([], []))

    def test_unannotated_cascade_json_identifies_payment_db_not_first_service(self) -> None:
        cascade_payload = load_simulation_json(
            DEFAULT_SAMPLE_DIR / "payment_db_failure_cascade.json"
        )
        # Strip pre-computed root_causes to force inference from health, telemetry, logs, traces.
        cascade_payload["root_causes"] = []

        bundle, graph = build_graph_from_json(cascade_payload)
        self.assertEqual(identify_initial_failing_service(bundle), "Payment DB")
        self.assertEqual(summarize_graph(graph).initial_failing_service, "Payment DB")

    def test_mid_tier_failure_with_healthy_leaf_picks_mid_tier(self) -> None:
        bundle = ScenarioBundle(
            incident=IncidentSummary(
                scenario_id="mid-tier-bug",
                title="Payment Service NullPointer Bug",
                severity="Critical",
                affected_endpoint="POST /api/v1/orders",
                impacted_services_count=3,
                mean_detection_time_sec=10,
                top_root_cause="",
                top_confidence=0.0,
                description="Payment Service crashed locally while Payment DB remained healthy.",
            ),
            root_causes=[],
            services=[
                ServiceHealth("Order Service", "Degraded", 620.0, 9.0, 45.0, ["Payment Service"]),
                ServiceHealth("Notification Service", "Degraded", 540.0, 7.0, 35.0, ["Payment Service"]),
                ServiceHealth("Payment Service", "Critical", 1100.0, 28.0, 91.0, ["Payment DB"]),
                ServiceHealth("Payment DB", "Healthy", 21.0, 0.0, 26.0, []),
            ],
            telemetry=[],
        )

        self.assertEqual(identify_initial_failing_service(bundle), "Payment Service")

    def test_does_not_blindly_pick_downstream_node_when_upstream_fails_first(self) -> None:
        bundle = ScenarioBundle(
            incident=IncidentSummary(
                scenario_id="upstream-early-fault",
                title="Order Service Early Independent Failure",
                severity="Critical",
                affected_endpoint="POST /api/v1/orders",
                impacted_services_count=2,
                mean_detection_time_sec=8,
                top_root_cause="",
                top_confidence=0.0,
                description="Order Service failed early with independent local errors before minor DB blip.",
            ),
            root_causes=[],
            services=[
                ServiceHealth("Order Service", "Critical", 1450.0, 24.0, 94.0, ["Payment DB"]),
                ServiceHealth("Payment DB", "Degraded", 140.0, 1.8, 40.0, []),
            ],
            telemetry=[
                TelemetryPoint("09:00", "Order Service", 1200.0, 18.0),
                TelemetryPoint("09:00", "Payment DB", 22.0, 0.0),
                TelemetryPoint("09:15", "Order Service", 1450.0, 24.0),
                TelemetryPoint("09:15", "Payment DB", 140.0, 1.8),
            ],
        )
        logs = [
            ServiceLogEntry(
                timestamp="2026-12-09T09:00:05Z",
                level="ERROR",
                service="Order Service",
                event="order.serializer.crash",
                message="Local serialization crash in Order Service.",
                request_id="req-0001-order",
                trace_id="tr-0001",
                scenario_id="upstream-early-fault",
                status="ERROR",
                latency_ms=1200.0,
                error_details={"error_code": "SERIALIZER_PANIC"},
            ),
            ServiceLogEntry(
                timestamp="2026-12-09T09:15:10Z",
                level="WARN",
                service="Payment DB",
                event="db.slow_query",
                message="Minor query slowdown.",
                request_id="req-0010-db",
                trace_id="tr-0010",
                scenario_id="upstream-early-fault",
                status="DEGRADED",
                latency_ms=140.0,
                error_details=None,
            ),
        ]

        self.assertEqual(
            identify_initial_failing_service(bundle, logs=logs),
            "Order Service",
        )


class TestJsonGraphAndBlastRadiusApi(unittest.TestCase):
    """Verify JSON graph serialization and Member 1 / BlastRadiusService integration."""

    def test_dependency_graph_json_output_and_no_layout_coords(self) -> None:
        sim_run = PaymentDBSimulationRunner.run(
            FaultInjectionConfig(enabled=True, scenario_id="sim-cascade")
        )
        graph = build_graph_from_simulation(sim_run)
        report = dependency_graph_to_report(graph, sim_run.bundle)

        self.assertIsInstance(report, DependencyGraphReport)
        self.assertEqual(report.initial_failing_service, "Payment DB")
        self.assertEqual(report.direct_affected_services, ["Payment Service"])
        self.assertEqual(
            report.indirect_affected_services,
            ["Notification Service", "Order Service"],
        )
        self.assertEqual(report.unaffected_services, ["Inventory Service"])
        self.assertAlmostEqual(report.blast_radius_pct, 60.0)

        payload = dependency_graph_to_dict(graph, sim_run.bundle)
        raw_json = dependency_graph_to_json(graph, sim_run.bundle)
        parsed = json.loads(raw_json)
        self.assertEqual(parsed, payload)

        for node in parsed["nodes"]:
            self.assertNotIn("x", node)
            self.assertNotIn("y", node)
            self.assertIn("hop_distance", node)
            self.assertIn("depends_on", node)
            self.assertIn("called_by", node)

        impact_edge = next(
            e
            for e in parsed["edges"]
            if e["source"] == "Payment Service" and e["target"] == "Payment DB"
        )
        self.assertTrue(impact_edge["is_impact_path"])
        self.assertGreater(impact_edge["observed_calls"], 0)
        self.assertGreater(impact_edge["failed_calls"], 0)

    def test_blast_radius_service_integrates_with_simulation_and_sample_json(self) -> None:
        # 1. Sample JSON ingestion (fault cascade & normal baseline).
        cascade_report, _ = BlastRadiusService.analyze_from_json(
            DEFAULT_SAMPLE_DIR / "payment_db_failure_cascade.json"
        )
        self.assertEqual(cascade_report.initial_failing_service, "Payment DB")
        self.assertEqual(cascade_report.direct_affected_services, ["Payment Service"])
        self.assertEqual(
            cascade_report.indirect_affected_services,
            ["Notification Service", "Order Service"],
        )
        self.assertEqual(cascade_report.unaffected_services, ["Inventory Service"])
        self.assertEqual(cascade_report.total_affected_count, 3)

        normal_report, _ = BlastRadiusService.analyze_from_json(
            DEFAULT_SAMPLE_DIR / "payment_db_normal.json"
        )
        self.assertIsNone(normal_report.initial_failing_service)
        self.assertFalse(normal_report.has_downstream_impact)
        self.assertEqual(normal_report.total_affected_count, 0)

        # 2. SimulatedCausalLensProvider + JSON API output.
        sim_provider = SimulatedCausalLensProvider()
        blast_service = BlastRadiusService(data_provider=sim_provider)

        only_blast = json.loads(blast_service.to_json_string("order-payment-db-cascade"))
        self.assertEqual(only_blast["initial_failing_service"], "Payment DB")
        self.assertEqual(only_blast["total_affected_count"], 3)

        combined = blast_service.to_json_dict(
            "order-payment-db-cascade", include_graph=True
        )
        self.assertIn("blast_radius", combined)
        self.assertIn("dependency_graph", combined)
        self.assertEqual(
            combined["dependency_graph"]["initial_failing_service"], "Payment DB"
        )

        # 3. Direct SimulationRunResult analysis even without root_causes.
        sim_run = sim_provider.get_simulation_run("order-payment-db-cascade")
        unannotated_run = replace(
            sim_run,
            bundle=replace(sim_run.bundle, root_causes=[]),
        )
        inferred_report, _ = BlastRadiusService.analyze_simulation_run(unannotated_run)
        self.assertEqual(inferred_report.initial_failing_service, "Payment DB")
        self.assertEqual(inferred_report.total_affected_count, 3)

        # 4. Package exports verification.
        for symbol in ("BlastRadiusService", "build_dependency_graph", "dependency_graph_to_json"):
            self.assertTrue(hasattr(services_pkg, symbol))


if __name__ == "__main__":
    unittest.main()
