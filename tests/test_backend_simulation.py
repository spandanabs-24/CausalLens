"""Tests for Member 1 executable microservice simulation, logs, and JSON export."""

import json
from pathlib import Path
import random
import tempfile
import unittest

from causallens.models.schemas import FaultInjectionConfig, ScenarioBundle
from causallens.services.blast_radius_service import BlastRadiusService
from causallens.services.investigation_service import MockInvestigationService
from causallens.services.recovery_service import MockRecoveryService
from causallens.services.simulated_services import (
    InventoryService,
    NotificationService,
    OrderService,
    PaymentDBService,
    PaymentService,
    RequestContext,
)
from causallens.services.simulation_provider import (
    DEFAULT_SAMPLE_DIR,
    PaymentDBSimulationRunner,
    SimulatedCausalLensProvider,
    export_sample_datasets,
    load_simulation_json,
    main as simulator_cli_main,
    scenario_bundle_from_dict,
)

REQUIRED_LOG_FIELDS = {
    "timestamp",
    "level",
    "service",
    "event",
    "message",
    "request_id",
    "trace_id",
    "scenario_id",
    "status",
    "latency_ms",
    "error_details",
}


class TestSimulatedMicroservices(unittest.TestCase):
    """Unit tests for the five executable Python service simulators."""

    def _build_service_mesh(self, fault_config: FaultInjectionConfig):
        logs = []
        payment_db = PaymentDBService(fault_config=fault_config, log_sink=logs)
        payment_service = PaymentService(
            payment_db=payment_db,
            max_retries=fault_config.max_retries,
            downstream_timeout_ms=560.0,
            log_sink=logs,
        )
        inventory_service = InventoryService(log_sink=logs)
        notification_service = NotificationService(
            payment_service=payment_service,
            lookup_timeout_ms=540.0,
            log_sink=logs,
        )
        order_service = OrderService(
            payment_service=payment_service,
            inventory_service=inventory_service,
            notification_service=notification_service,
            sla_timeout_ms=1350.0,
            log_sink=logs,
        )
        return {
            "logs": logs,
            "payment_db": payment_db,
            "payment_service": payment_service,
            "inventory_service": inventory_service,
            "notification_service": notification_service,
            "order_service": order_service,
        }

    def test_normal_service_behavior_has_zero_errors_and_info_logs(self) -> None:
        config = FaultInjectionConfig(
            enabled=False, scenario_id="unit-normal", seed=7
        )
        mesh = self._build_service_mesh(config)
        rng = random.Random(7)

        for idx in range(1, 6):
            ctx = RequestContext(
                scenario_id="unit-normal",
                trace_id=f"tr-normal-{idx:04d}",
                window_label="09:00",
                window_iso_prefix="2026-12-09T09:00:00Z",
                request_index=idx,
                fault_intensity=0.0,
                rng=rng,
            )
            res = mesh["order_service"].place_order(ctx)
            self.assertTrue(res.success)
            self.assertEqual(res.status_code, 200)
            self.assertEqual(ctx.failed_services, [])

        for svc_key in (
            "payment_db",
            "payment_service",
            "inventory_service",
            "notification_service",
            "order_service",
        ):
            health = mesh[svc_key].build_service_health()
            self.assertEqual(health.status, "Healthy")
            self.assertEqual(health.error_rate_pct, 0.0)

        self.assertGreater(len(mesh["logs"]), 0)
        self.assertTrue(all(entry.level == "INFO" for entry in mesh["logs"]))

    def test_payment_db_fault_cascades_while_inventory_stays_healthy(self) -> None:
        config = FaultInjectionConfig(
            enabled=True,
            scenario_id="unit-cascade",
            db_lock_wait_ms=650.0,
            db_timeout_ms=600.0,
            pool_capacity=10,
            concurrent_load=13,
            max_retries=2,
            seed=99,
        )
        mesh = self._build_service_mesh(config)
        rng = random.Random(99)

        order_failures = 0
        for idx in range(1, 21):
            ctx = RequestContext(
                scenario_id="unit-cascade",
                trace_id=f"tr-cascade-{idx:04d}",
                window_label="09:10",
                window_iso_prefix="2026-12-09T09:10:00Z",
                request_index=idx,
                fault_intensity=1.0,
                rng=rng,
            )
            res = mesh["order_service"].place_order(ctx)
            if not res.success:
                order_failures += 1
                self.assertEqual(res.caused_by, "Payment DB")

        self.assertGreater(order_failures, 0)
        self.assertNotEqual(mesh["payment_db"].build_service_health().status, "Healthy")
        self.assertNotEqual(
            mesh["payment_service"].build_service_health().status, "Healthy"
        )
        self.assertNotEqual(
            mesh["order_service"].build_service_health().status, "Healthy"
        )
        # Inventory Service has no dependency on Payment DB and must stay Healthy.
        inv_health = mesh["inventory_service"].build_service_health()
        self.assertEqual(inv_health.status, "Healthy")
        self.assertEqual(inv_health.error_rate_pct, 0.0)


class TestSimulationRunnerAndProvider(unittest.TestCase):
    """Tests for runner determinism, structured logs, JSON export, and integration."""

    def test_normal_and_fault_modes_in_runner(self) -> None:
        normal_run = PaymentDBSimulationRunner.run(
            FaultInjectionConfig(enabled=False, scenario_id="normal-mode")
        )
        fault_run = PaymentDBSimulationRunner.run(
            FaultInjectionConfig(enabled=True, scenario_id="fault-mode")
        )

        self.assertEqual(normal_run.bundle.incident.impacted_services_count, 0)
        self.assertEqual(normal_run.bundle.incident.severity, "Low")
        self.assertTrue(
            all(svc.status == "Healthy" for svc in normal_run.bundle.services)
        )
        self.assertTrue(all(log.level == "INFO" for log in normal_run.logs))

        self.assertGreaterEqual(fault_run.bundle.incident.impacted_services_count, 3)
        self.assertEqual(fault_run.bundle.incident.severity, "Critical")
        health_map = {s.service: s for s in fault_run.bundle.services}
        self.assertEqual(health_map["Inventory Service"].status, "Healthy")
        self.assertEqual(health_map["Inventory Service"].error_rate_pct, 0.0)
        self.assertGreater(health_map["Payment DB"].error_rate_pct, 0.0)
        self.assertGreater(health_map["Payment Service"].error_rate_pct, 0.0)
        self.assertGreater(health_map["Order Service"].error_rate_pct, 0.0)

        levels = {log.level for log in fault_run.logs}
        self.assertTrue({"INFO", "WARN", "ERROR"}.issubset(levels))

    def test_structured_logs_have_valid_fields_and_trace_correlation(self) -> None:
        provider = SimulatedCausalLensProvider()
        fault_run = provider.get_simulation_run("order-payment-db-cascade")

        trace_ids = {t.trace_id for t in fault_run.traces}
        self.assertEqual(len(fault_run.traces), 80)

        error_logs = [entry for entry in fault_run.logs if entry.level == "ERROR"]
        self.assertGreater(len(error_logs), 0)

        for entry in fault_run.logs:
            self.assertEqual(set(entry.__dict__.keys()), REQUIRED_LOG_FIELDS)
            self.assertTrue(entry.timestamp.endswith("Z"))
            self.assertIn(entry.level, {"INFO", "WARN", "ERROR"})
            self.assertTrue(entry.service)
            self.assertTrue(entry.event)
            self.assertTrue(entry.message)
            self.assertTrue(entry.request_id.startswith("req-"))
            self.assertIn(entry.trace_id, trace_ids)
            self.assertEqual(entry.scenario_id, "order-payment-db-cascade")
            self.assertGreaterEqual(entry.latency_ms, 0.0)

        for err_entry in error_logs:
            self.assertIsInstance(err_entry.error_details, dict)
            self.assertIn("error_code", err_entry.error_details)

        # Filtered log access works cleanly.
        db_errors = provider.get_logs(
            "order-payment-db-cascade", level="ERROR", service="Payment DB"
        )
        self.assertGreater(len(db_errors), 0)
        self.assertTrue(
            all(e.service == "Payment DB" and e.level == "ERROR" for e in db_errors)
        )

    def test_simulation_is_deterministic_across_runs(self) -> None:
        provider_a = SimulatedCausalLensProvider()
        provider_b = SimulatedCausalLensProvider()

        for scenario_id in ("payment-db-normal", "order-payment-db-cascade"):
            self.assertEqual(
                provider_a.to_json_string(scenario_id),
                provider_b.to_json_string(scenario_id),
            )

    def test_json_export_and_cli_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            exit_code = simulator_cli_main(
                ["--mode", "all", "--output-dir", tmp_dir]
            )
            self.assertEqual(exit_code, 0)

            normal_path = Path(tmp_dir) / "payment_db_normal.json"
            fault_path = Path(tmp_dir) / "payment_db_failure_cascade.json"
            self.assertTrue(normal_path.exists())
            self.assertTrue(fault_path.exists())

            for path in (normal_path, fault_path):
                raw_text = path.read_text(encoding="utf-8")
                self.assertNotIn("ServiceHealth(", raw_text)
                self.assertNotIn("TelemetryPoint(", raw_text)
                payload = load_simulation_json(path)
                for key in (
                    "schema_version",
                    "generated_at",
                    "scenario",
                    "fault_injection",
                    "services",
                    "root_causes",
                    "telemetry",
                    "logs",
                    "request_traces",
                ):
                    self.assertIn(key, payload)

                # Ensure reconstructed bundle is valid for Member 2/3 consumers.
                bundle = scenario_bundle_from_dict(payload)
                self.assertIsInstance(bundle, ScenarioBundle)
                self.assertEqual(len(bundle.services), 5)

        # Verify committed sample JSON artifacts are present and valid JSON.
        committed_normal = DEFAULT_SAMPLE_DIR / "payment_db_normal.json"
        committed_fault = DEFAULT_SAMPLE_DIR / "payment_db_failure_cascade.json"
        self.assertTrue(committed_normal.exists())
        self.assertTrue(committed_fault.exists())
        self.assertEqual(
            json.loads(committed_fault.read_text(encoding="utf-8"))["fault_injection"][
                "enabled"
            ],
            True,
        )
        self.assertEqual(
            json.loads(committed_normal.read_text(encoding="utf-8"))["fault_injection"][
                "enabled"
            ],
            False,
        )

    def test_compatibility_with_member2_and_member3_consumers(self) -> None:
        provider = SimulatedCausalLensProvider()
        scenarios = provider.list_scenarios()
        self.assertEqual(
            {s.scenario_id for s in scenarios},
            {"order-payment-db-cascade", "payment-db-normal"},
        )

        # Drop-in compatibility with existing Member 2 and Member 3 services.
        blast_service = BlastRadiusService(data_provider=provider)
        inv_service = MockInvestigationService(data_provider=provider)
        rec_service = MockRecoveryService(
            data_provider=provider,
            investigation_service=inv_service,
            blast_radius_service=blast_service,
        )

        blast_report = blast_service.analyze("order-payment-db-cascade")
        self.assertEqual(blast_report.initial_failing_service, "Payment DB")
        self.assertEqual(
            blast_report.direct_affected_services, ["Payment Service"]
        )
        self.assertEqual(
            blast_report.indirect_affected_services,
            ["Notification Service", "Order Service"],
        )
        self.assertEqual(blast_report.unaffected_services, ["Inventory Service"])

        inv_report = inv_service.investigate("order-payment-db-cascade")
        self.assertEqual(inv_report.first_failing_service, "Payment DB")

        rec_report = rec_service.recommend("order-payment-db-cascade")
        self.assertGreaterEqual(len(rec_report.recommendations), 2)

        # Normal scenario also works cleanly without exceptions.
        normal_blast = blast_service.analyze("payment-db-normal")
        self.assertFalse(normal_blast.has_downstream_impact)
        self.assertEqual(normal_blast.total_affected_count, 0)

    def test_export_sample_datasets_helper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            exported = export_sample_datasets(output_dir=tmp_dir, mode="fault")
            self.assertEqual(list(exported.keys()), ["fault"])
            self.assertTrue(exported["fault"].exists())


if __name__ == "__main__":
    unittest.main()
