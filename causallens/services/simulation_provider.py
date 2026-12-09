"""Simulation runner, CausalLensDataProvider adapter, and JSON exporter."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import random
from typing import Any, Dict, List

from causallens.models.schemas import (
    FaultInjectionConfig,
    IncidentSummary,
    RootCauseCandidate,
    ScenarioBundle,
    ServiceHealth,
    ServiceLogEntry,
    SimulatedRequestTrace,
    SimulationRunResult,
    TelemetryPoint,
)
from causallens.services.simulated_services import (
    DEFAULT_WINDOWS,
    InventoryService,
    NotificationService,
    OrderService,
    PaymentDBService,
    PaymentService,
    RequestContext,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_SAMPLE_DIR = PROJECT_ROOT / "data" / "samples"
SIMULATION_SCHEMA_VERSION = "1.0"
DEFAULT_GENERATED_AT = "2026-12-09T09:20:00Z"


class PaymentDBSimulationRunner:
    """Executes deterministic local microservice workflows with optional fault injection."""

    @staticmethod
    def run(config: FaultInjectionConfig) -> SimulationRunResult:
        """Run a full multi-window simulation across all five Python microservices."""
        rng = random.Random(config.seed)
        logs: List[ServiceLogEntry] = []

        payment_db = PaymentDBService(fault_config=config, log_sink=logs)
        payment_service = PaymentService(
            payment_db=payment_db,
            max_retries=config.max_retries,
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

        services = [
            order_service,
            notification_service,
            payment_service,
            payment_db,
            inventory_service,
        ]

        traces: List[SimulatedRequestTrace] = []
        all_lock_waits: List[float] = []
        all_pool_used: List[float] = []
        window_labels: List[str] = []
        req_counter = 0

        for win_idx, (win_label, win_iso, default_intensity) in enumerate(
            DEFAULT_WINDOWS
        ):
            window_labels.append(win_label)
            active_intensity = (
                default_intensity
                if (config.enabled and win_idx >= config.fault_start_window)
                else 0.0
            )
            for _ in range(config.requests_per_window):
                req_counter += 1
                trace_id = f"tr-{config.scenario_id}-{req_counter:04d}"
                ctx = RequestContext(
                    scenario_id=config.scenario_id,
                    trace_id=trace_id,
                    window_label=win_label,
                    window_iso_prefix=win_iso,
                    request_index=req_counter,
                    fault_intensity=active_intensity,
                    rng=rng,
                )
                order_res = order_service.place_order(ctx)
                all_lock_waits.extend(ctx.observed_db_lock_wait_ms)
                all_pool_used.extend(ctx.observed_pool_used_pct)
                traces.append(
                    SimulatedRequestTrace(
                        trace_id=trace_id,
                        window=win_label,
                        entry_service=order_service.name,
                        overall_status="OK" if order_res.success else "ERROR",
                        total_latency_ms=order_res.latency_ms,
                        service_request_ids=dict(ctx.service_request_ids),
                        failed_services=list(ctx.failed_services),
                    )
                )

        # Select the peak degraded window when faults are active, else final steady window.
        peak_window = "09:10" if config.enabled else "09:10"
        service_health = [
            svc.build_service_health(peak_window=peak_window) for svc in services
        ]
        telemetry: List[TelemetryPoint] = []
        for win in window_labels:
            for svc in services:
                telemetry.extend(svc.build_telemetry_points([win]))

        impacted_count = sum(
            1 for svc in service_health if svc.status != "Healthy"
        )
        max_lock_wait = round(max(all_lock_waits), 1) if all_lock_waits else 0.0
        max_pool_used = round(max(all_pool_used), 1) if all_pool_used else 0.0

        health_by_name = {svc.service: svc for svc in service_health}
        root_causes = _derive_simulation_candidates(
            config=config,
            health_by_name=health_by_name,
            max_lock_wait=max_lock_wait,
            max_pool_used=max_pool_used,
            logs=logs,
        )

        if config.enabled and impacted_count > 0:
            top_candidate = root_causes[0] if root_causes else None
            severity = (
                "Critical"
                if any(svc.status == "Critical" for svc in service_health)
                else "High"
            )
            title = "Payment DB Lock Cascade (Simulated Order Flow)"
            top_root = (
                f"{top_candidate.service} ({top_candidate.fault_type})"
                if top_candidate
                else f"{config.target_service} ({config.fault_type})"
            )
            top_conf = top_candidate.confidence if top_candidate else 0.90
            description = (
                f"Executable local simulation with fault injection on {config.target_service} "
                f"({config.fault_type}). Lock wait reached {max_lock_wait:.0f}ms with "
                f"{max_pool_used:.0f}% pool saturation, cascading timeouts through "
                "Payment Service, Notification Service, and Order Service while "
                "Inventory Service remained healthy."
            )
            detection_sec = 14
        else:
            severity = "Low"
            title = "Order Flow Baseline (Normal Operation)"
            top_root = "None (Healthy Baseline)"
            top_conf = 0.0
            description = (
                "Executable local baseline simulation with fault injection disabled. "
                "All five simulated microservices operated within normal latency and "
                "zero-error SLA bounds."
            )
            detection_sec = 0

        incident = IncidentSummary(
            scenario_id=config.scenario_id,
            title=title,
            severity=severity,
            affected_endpoint="POST /api/v1/orders",
            impacted_services_count=impacted_count,
            mean_detection_time_sec=detection_sec,
            top_root_cause=top_root,
            top_confidence=top_conf,
            description=description,
        )

        bundle = ScenarioBundle(
            incident=incident,
            root_causes=root_causes,
            services=service_health,
            telemetry=telemetry,
        )

        return SimulationRunResult(
            scenario_id=config.scenario_id,
            fault_config=config,
            bundle=bundle,
            logs=logs,
            traces=traces,
            generated_at=DEFAULT_GENERATED_AT,
            is_simulated_data=True,
        )


def _derive_simulation_candidates(
    config: FaultInjectionConfig,
    health_by_name: Dict[str, ServiceHealth],
    max_lock_wait: float,
    max_pool_used: float,
    logs: List[ServiceLogEntry],
) -> List[RootCauseCandidate]:
    """Summarize observed simulation faults into ScenarioBundle RootCauseCandidates."""
    if not config.enabled:
        return []

    retry_logs = sum(1 for entry in logs if entry.event == "payment.db_call.retry")
    db_err_logs = sum(
        1
        for entry in logs
        if entry.service == "Payment DB" and entry.level == "ERROR"
    )
    pay_health = health_by_name.get("Payment Service")
    db_health = health_by_name.get("Payment DB")
    notif_health = health_by_name.get("Notification Service")

    candidates: List[RootCauseCandidate] = []
    if db_health and (db_health.status != "Healthy" or db_err_logs > 0):
        candidates.append(
            RootCauseCandidate(
                rank=1,
                service="Payment DB",
                fault_type="Row Lock Contention & Pool Exhaustion",
                confidence=0.93,
                explanation=(
                    f"Simulated {config.fault_type} on Payment DB pushed lock wait to "
                    f"{max_lock_wait:.0f}ms and pool usage to {max_pool_used:.0f}%, "
                    f"producing {db_err_logs} DB error events and cascading timeouts upstream."
                ),
                evidence_signals=[
                    f"max_db_lock_wait_ms = {max_lock_wait:.1f}ms",
                    f"max_pool_used_pct = {max_pool_used:.1f}%",
                    f"db_error_logs = {db_err_logs}",
                ],
            )
        )

    if pay_health and pay_health.status != "Healthy":
        candidates.append(
            RootCauseCandidate(
                rank=len(candidates) + 1,
                service="Payment Service",
                fault_type="Downstream Pool Starvation & Retries",
                confidence=0.67,
                explanation=(
                    f"Payment Service issued {retry_logs} retries against Payment DB, "
                    f"reaching {pay_health.latency_p95_ms:.0f}ms p95 latency and "
                    f"{pay_health.error_rate_pct:.1f}% errors."
                ),
                evidence_signals=[
                    f"payment_retries_logged = {retry_logs}",
                    f"payment_error_rate_pct = {pay_health.error_rate_pct:.1f}%",
                ],
            )
        )

    if notif_health and notif_health.status != "Healthy":
        candidates.append(
            RootCauseCandidate(
                rank=len(candidates) + 1,
                service="Notification Service",
                fault_type="Payment Verification Timeout",
                confidence=0.35,
                explanation=(
                    f"Notification Service verification calls failed at "
                    f"{notif_health.error_rate_pct:.1f}% error rate while CPU stayed "
                    f"nominal ({notif_health.cpu_pct:.1f}%)."
                ),
                evidence_signals=[
                    f"notification_error_rate_pct = {notif_health.error_rate_pct:.1f}%",
                    f"notification_cpu_pct = {notif_health.cpu_pct:.1f}%",
                ],
            )
        )

    return candidates


class SimulatedCausalLensProvider:
    """CausalLensDataProvider backed by executable local microservice simulations."""

    def __init__(
        self,
        configs: List[FaultInjectionConfig] | None = None,
    ) -> None:
        if configs is None:
            configs = [
                FaultInjectionConfig(
                    enabled=True,
                    scenario_id="order-payment-db-cascade",
                    target_service="Payment DB",
                    fault_type="row_lock_contention",
                    db_lock_wait_ms=520.0,
                    db_timeout_ms=650.0,
                    pool_capacity=10,
                    concurrent_load=12,
                    max_retries=2,
                    requests_per_window=20,
                    fault_start_window=1,
                    seed=42,
                ),
                FaultInjectionConfig(
                    enabled=False,
                    scenario_id="payment-db-normal",
                    target_service="Payment DB",
                    fault_type="none",
                    db_lock_wait_ms=0.0,
                    db_timeout_ms=650.0,
                    pool_capacity=10,
                    concurrent_load=4,
                    max_retries=2,
                    requests_per_window=20,
                    fault_start_window=1,
                    seed=42,
                ),
            ]
        self._runs: Dict[str, SimulationRunResult] = {
            cfg.scenario_id: PaymentDBSimulationRunner.run(cfg)
            for cfg in configs
        }

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return available simulated incident summaries."""
        return [run.bundle.incident for run in self._runs.values()]

    def get_scenario_bundle(self, scenario_id: str) -> ScenarioBundle:
        """Return the ScenarioBundle for the requested simulated scenario_id."""
        return self.get_simulation_run(scenario_id).bundle

    def get_simulation_run(self, scenario_id: str) -> SimulationRunResult:
        """Return the full SimulationRunResult including logs, traces, and bundle."""
        if scenario_id not in self._runs:
            available = ", ".join(self._runs.keys())
            raise KeyError(
                f"Unknown scenario_id '{scenario_id}'. Available: {available}"
            )
        return self._runs[scenario_id]

    def run_custom_scenario(
        self, config: FaultInjectionConfig
    ) -> SimulationRunResult:
        """Execute and register a custom FaultInjectionConfig simulation run."""
        result = PaymentDBSimulationRunner.run(config)
        self._runs[config.scenario_id] = result
        return result

    def get_logs(
        self,
        scenario_id: str,
        level: str | None = None,
        service: str | None = None,
    ) -> List[ServiceLogEntry]:
        """Return structured logs for a scenario with optional level/service filters."""
        logs = self.get_simulation_run(scenario_id).logs
        return [
            entry
            for entry in logs
            if (level is None or entry.level == level)
            and (service is None or entry.service == service)
        ]

    def get_traces(self, scenario_id: str) -> List[SimulatedRequestTrace]:
        """Return correlated end-to-end request traces for a scenario."""
        return list(self.get_simulation_run(scenario_id).traces)

    def to_json_dict(self, scenario_id: str) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary for the requested scenario."""
        return simulation_result_to_dict(self.get_simulation_run(scenario_id))

    def to_json_string(self, scenario_id: str, indent: int = 2) -> str:
        """Serialize the requested scenario simulation output to formatted JSON."""
        return json.dumps(self.to_json_dict(scenario_id), indent=indent)

    def export_scenario_json(
        self, scenario_id: str, output_path: Path | str
    ) -> Path:
        """Write a scenario's full simulation output to a valid JSON file."""
        return export_simulation_to_json(
            self.get_simulation_run(scenario_id), output_path
        )


def simulation_result_to_dict(result: SimulationRunResult) -> Dict[str, Any]:
    """Convert a SimulationRunResult into a reusable, schema-aligned JSON dict."""
    return {
        "schema_version": SIMULATION_SCHEMA_VERSION,
        "generated_at": result.generated_at,
        "is_simulated_data": result.is_simulated_data,
        "scenario": asdict(result.bundle.incident),
        "fault_injection": asdict(result.fault_config),
        "services": [asdict(svc) for svc in result.bundle.services],
        "root_causes": [asdict(rc) for rc in result.bundle.root_causes],
        "telemetry": [asdict(tp) for tp in result.bundle.telemetry],
        "logs": [asdict(entry) for entry in result.logs],
        "request_traces": [asdict(trace) for trace in result.traces],
    }


def export_simulation_to_json(
    result: SimulationRunResult, output_path: Path | str
) -> Path:
    """Persist a SimulationRunResult as valid UTF-8 JSON on disk."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = simulation_result_to_dict(result)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def load_simulation_json(json_path: Path | str) -> Dict[str, Any]:
    """Load and parse a previously exported simulation JSON file."""
    path = Path(json_path)
    return dict(json.loads(path.read_text(encoding="utf-8")))


def scenario_bundle_from_dict(payload: Dict[str, Any]) -> ScenarioBundle:
    """Reconstruct a typed ScenarioBundle from an exported simulation JSON dict."""
    incident = IncidentSummary(**payload["scenario"])
    root_causes = [
        RootCauseCandidate(**item) for item in payload.get("root_causes", [])
    ]
    services = [ServiceHealth(**item) for item in payload.get("services", [])]
    telemetry = [TelemetryPoint(**item) for item in payload.get("telemetry", [])]
    return ScenarioBundle(
        incident=incident,
        root_causes=root_causes,
        services=services,
        telemetry=telemetry,
    )


def export_sample_datasets(
    output_dir: Path | str = DEFAULT_SAMPLE_DIR,
    mode: str = "all",
) -> Dict[str, Path]:
    """Generate reusable sample JSON files for normal and fault-injected runs."""
    target_dir = Path(output_dir)
    provider = SimulatedCausalLensProvider()
    exported: Dict[str, Path] = {}

    if mode in ("normal", "all"):
        exported["normal"] = provider.export_scenario_json(
            "payment-db-normal", target_dir / "payment_db_normal.json"
        )
    if mode in ("fault", "all"):
        exported["fault"] = provider.export_scenario_json(
            "order-payment-db-cascade",
            target_dir / "payment_db_failure_cascade.json",
        )
    return exported


def main(argv: List[str] | None = None) -> int:
    """CLI entrypoint to run the local simulation and export sample JSON data."""
    parser = argparse.ArgumentParser(
        description="Run CausalLens Member 1 backend simulation and export JSON samples."
    )
    parser.add_argument(
        "--mode",
        choices=("normal", "fault", "all"),
        default="all",
        help="Which simulation mode(s) to run and export.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_SAMPLE_DIR,
        help="Directory where sample JSON artifacts will be written.",
    )
    args = parser.parse_args(argv)

    paths = export_sample_datasets(output_dir=args.output_dir, mode=args.mode)
    for label, path in paths.items():
        print(f"Exported {label} simulation JSON -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
