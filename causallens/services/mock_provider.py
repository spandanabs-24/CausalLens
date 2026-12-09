"""Mock data provider simulating microservice failure scenarios and RCA output."""

from typing import Dict, List

from causallens.models.schemas import (
    IncidentSummary,
    RootCauseCandidate,
    ScenarioBundle,
    ServiceHealth,
    TelemetryPoint,
)


class MockCausalLensProvider:
    """In-memory mock implementation of CausalLensDataProvider."""

    def __init__(self) -> None:
        self._scenarios: Dict[str, ScenarioBundle] = self._build_mock_scenarios()

    def list_scenarios(self) -> List[IncidentSummary]:
        """Return all simulated incident summaries."""
        return [bundle.incident for bundle in self._scenarios.values()]

    def get_scenario_bundle(self, scenario_id: str) -> ScenarioBundle:
        """Return the full scenario payload for the requested scenario_id."""
        if scenario_id not in self._scenarios:
            available = ", ".join(self._scenarios.keys())
            raise KeyError(
                f"Unknown scenario_id '{scenario_id}'. Available: {available}"
            )
        return self._scenarios[scenario_id]

    @staticmethod
    def _build_mock_scenarios() -> Dict[str, ScenarioBundle]:
        """Construct deterministic mock scenarios for initial UI development."""
        order_payment_cascade = ScenarioBundle(
            incident=IncidentSummary(
                scenario_id="order-payment-db-cascade",
                title="Payment DB Lock Cascade (Order Flow)",
                severity="Critical",
                affected_endpoint="POST /api/v1/orders",
                impacted_services_count=4,
                mean_detection_time_sec=14,
                top_root_cause="Payment DB (Lock Contention)",
                top_confidence=0.93,
                description=(
                    "Simulated row-lock contention on Payment DB triggered request "
                    "timeouts in Payment Service, degrading Notification Service and "
                    "Order Service while Inventory Service remained healthy."
                ),
            ),
            root_causes=[
                RootCauseCandidate(
                    rank=1,
                    service="Payment DB",
                    fault_type="Row Lock Contention & Pool Exhaustion",
                    confidence=0.93,
                    explanation=(
                        "Write-lock wait duration jumped 15x on Payment DB before any "
                        "upstream latency alerts fired, driving cascading timeouts in "
                        "Payment Service, Notification Service, and Order Service."
                    ),
                    evidence_signals=[
                        "db_lock_wait_ms > 900ms",
                        "db_connection_pool_used = 98%",
                        "Preceded Order Service SLA breach by 11s",
                    ],
                ),
                RootCauseCandidate(
                    rank=2,
                    service="Payment Service",
                    fault_type="Downstream Pool Starvation & Retries",
                    confidence=0.67,
                    explanation=(
                        "Worker threads blocked waiting on Payment DB connections and "
                        "amplified load through automated retry attempts."
                    ),
                    evidence_signals=[
                        "http_retries_total +290%",
                        "thread_pool_saturation = 94%",
                    ],
                ),
                RootCauseCandidate(
                    rank=3,
                    service="Notification Service",
                    fault_type="Payment Verification Timeout",
                    confidence=0.35,
                    explanation=(
                        "Receipt dispatch slowed while awaiting payment confirmation "
                        "from Payment Service; local resource utilization stayed normal."
                    ),
                    evidence_signals=[
                        "payment_lookup_timeout_pct = 7.5%",
                        "cpu_pct nominal (38%)",
                    ],
                ),
            ],
            services=[
                ServiceHealth(
                    service="Order Service",
                    status="Degraded",
                    latency_p95_ms=1380.0,
                    error_rate_pct=10.9,
                    cpu_pct=49.0,
                    upstream_dependencies=[
                        "Payment Service",
                        "Inventory Service",
                        "Notification Service",
                    ],
                ),
                ServiceHealth(
                    service="Notification Service",
                    status="Degraded",
                    latency_p95_ms=710.0,
                    error_rate_pct=7.5,
                    cpu_pct=38.0,
                    upstream_dependencies=["Payment Service"],
                ),
                ServiceHealth(
                    service="Payment Service",
                    status="Critical",
                    latency_p95_ms=1240.0,
                    error_rate_pct=18.4,
                    cpu_pct=81.0,
                    upstream_dependencies=["Payment DB"],
                ),
                ServiceHealth(
                    service="Payment DB",
                    status="Critical",
                    latency_p95_ms=960.0,
                    error_rate_pct=6.8,
                    cpu_pct=92.0,
                    upstream_dependencies=[],
                ),
                ServiceHealth(
                    service="Inventory Service",
                    status="Healthy",
                    latency_p95_ms=38.0,
                    error_rate_pct=0.1,
                    cpu_pct=26.0,
                    upstream_dependencies=[],
                ),
            ],
            telemetry=[
                TelemetryPoint("09:00", "Order Service", 98.0, 0.2),
                TelemetryPoint("09:00", "Payment Service", 72.0, 0.1),
                TelemetryPoint("09:00", "Payment DB", 22.0, 0.0),
                TelemetryPoint("09:00", "Notification Service", 54.0, 0.1),
                TelemetryPoint("09:00", "Inventory Service", 34.0, 0.1),
                TelemetryPoint("09:05", "Order Service", 240.0, 1.1),
                TelemetryPoint("09:05", "Payment Service", 210.0, 2.3),
                TelemetryPoint("09:05", "Payment DB", 290.0, 1.2),
                TelemetryPoint("09:05", "Notification Service", 145.0, 0.9),
                TelemetryPoint("09:05", "Inventory Service", 36.0, 0.1),
                TelemetryPoint("09:10", "Order Service", 1380.0, 10.9),
                TelemetryPoint("09:10", "Payment Service", 1240.0, 18.4),
                TelemetryPoint("09:10", "Payment DB", 960.0, 6.8),
                TelemetryPoint("09:10", "Notification Service", 710.0, 7.5),
                TelemetryPoint("09:10", "Inventory Service", 38.0, 0.1),
                TelemetryPoint("09:15", "Order Service", 580.0, 3.4),
                TelemetryPoint("09:15", "Payment Service", 460.0, 5.1),
                TelemetryPoint("09:15", "Payment DB", 295.0, 1.6),
                TelemetryPoint("09:15", "Notification Service", 280.0, 2.1),
                TelemetryPoint("09:15", "Inventory Service", 37.0, 0.1),
            ],
        )

        checkout_latency = ScenarioBundle(
            incident=IncidentSummary(
                scenario_id="checkout-latency-cascade",
                title="Checkout Latency Cascade",
                severity="Critical",
                affected_endpoint="POST /api/v1/checkout",
                impacted_services_count=4,
                mean_detection_time_sec=18,
                top_root_cause="payment-db (Lock Contention)",
                top_confidence=0.91,
                description=(
                    "Simulated transaction lock contention on payment-db caused "
                    "retry amplification in payment-service and propagated p95 "
                    "latency spikes upstream to checkout-service and api-gateway."
                ),
            ),
            root_causes=[
                RootCauseCandidate(
                    rank=1,
                    service="payment-db",
                    fault_type="Row Lock Contention",
                    confidence=0.91,
                    explanation=(
                        "Write-lock wait time rose 14x prior to upstream timeouts; "
                        "causal graph propagation accounts for 89% of checkout latency variance."
                    ),
                    evidence_signals=[
                        "db_lock_wait_ms > 850ms",
                        "payment-service retry_rate +320%",
                        "Granger lead lag = 12s before api-gateway breach",
                    ],
                ),
                RootCauseCandidate(
                    rank=2,
                    service="payment-service",
                    fault_type="Retry Storm Amplification",
                    confidence=0.64,
                    explanation=(
                        "Aggressive client retries amplified load on payment-db "
                        "after initial query slowdowns."
                    ),
                    evidence_signals=[
                        "http_retries_total +320%",
                        "thread_pool_active = 96%",
                    ],
                ),
                RootCauseCandidate(
                    rank=3,
                    service="checkout-service",
                    fault_type="Downstream Timeout Saturation",
                    confidence=0.38,
                    explanation=(
                        "Worker threads blocked awaiting payment-service responses; "
                        "no local CPU or memory anomaly detected."
                    ),
                    evidence_signals=[
                        "downstream_timeout_errors = 14.2%",
                        "cpu_pct nominal (44%)",
                    ],
                ),
            ],
            services=[
                ServiceHealth(
                    service="api-gateway",
                    status="Degraded",
                    latency_p95_ms=1420.0,
                    error_rate_pct=8.4,
                    cpu_pct=52.0,
                    upstream_dependencies=["checkout-service"],
                ),
                ServiceHealth(
                    service="checkout-service",
                    status="Degraded",
                    latency_p95_ms=1310.0,
                    error_rate_pct=11.2,
                    cpu_pct=44.0,
                    upstream_dependencies=["payment-service", "inventory-service"],
                ),
                ServiceHealth(
                    service="payment-service",
                    status="Critical",
                    latency_p95_ms=1180.0,
                    error_rate_pct=19.5,
                    cpu_pct=78.0,
                    upstream_dependencies=["payment-db"],
                ),
                ServiceHealth(
                    service="payment-db",
                    status="Critical",
                    latency_p95_ms=940.0,
                    error_rate_pct=4.1,
                    cpu_pct=89.0,
                    upstream_dependencies=[],
                ),
                ServiceHealth(
                    service="inventory-service",
                    status="Healthy",
                    latency_p95_ms=42.0,
                    error_rate_pct=0.1,
                    cpu_pct=29.0,
                    upstream_dependencies=[],
                ),
            ],
            telemetry=[
                TelemetryPoint("10:00", "api-gateway", 110.0, 0.2),
                TelemetryPoint("10:00", "checkout-service", 95.0, 0.2),
                TelemetryPoint("10:00", "payment-service", 68.0, 0.1),
                TelemetryPoint("10:00", "payment-db", 24.0, 0.0),
                TelemetryPoint("10:05", "api-gateway", 180.0, 0.5),
                TelemetryPoint("10:05", "checkout-service", 165.0, 0.6),
                TelemetryPoint("10:05", "payment-service", 145.0, 1.4),
                TelemetryPoint("10:05", "payment-db", 210.0, 0.8),
                TelemetryPoint("10:10", "api-gateway", 890.0, 4.9),
                TelemetryPoint("10:10", "checkout-service", 840.0, 6.8),
                TelemetryPoint("10:10", "payment-service", 790.0, 12.1),
                TelemetryPoint("10:10", "payment-db", 680.0, 2.7),
                TelemetryPoint("10:15", "api-gateway", 1420.0, 8.4),
                TelemetryPoint("10:15", "checkout-service", 1310.0, 11.2),
                TelemetryPoint("10:15", "payment-service", 1180.0, 19.5),
                TelemetryPoint("10:15", "payment-db", 940.0, 4.1),
                TelemetryPoint("10:20", "api-gateway", 610.0, 2.3),
                TelemetryPoint("10:20", "checkout-service", 540.0, 3.1),
                TelemetryPoint("10:20", "payment-service", 430.0, 5.2),
                TelemetryPoint("10:20", "payment-db", 280.0, 1.1),
            ],
        )

        auth_memory_leak = ScenarioBundle(
            incident=IncidentSummary(
                scenario_id="auth-memory-leak",
                title="Auth Service Memory Pressure",
                severity="High",
                affected_endpoint="POST /api/v1/token/verify",
                impacted_services_count=3,
                mean_detection_time_sec=24,
                top_root_cause="auth-service (JVM Heap Exhaustion)",
                top_confidence=0.87,
                description=(
                    "Simulated token cache eviction bug in auth-service triggered "
                    "continuous GC pauses, degrading downstream session validation "
                    "across api-gateway and user-profile-service."
                ),
            ),
            root_causes=[
                RootCauseCandidate(
                    rank=1,
                    service="auth-service",
                    fault_type="Heap Memory Leak / GC Pause",
                    confidence=0.87,
                    explanation=(
                        "Heap utilization climbed monotonically to 97% with 1.8s GC "
                        "stop-the-world pauses preceding gateway 503 responses."
                    ),
                    evidence_signals=[
                        "heap_usage_pct = 97.4%",
                        "gc_pause_ms_p99 = 1820ms",
                        "503 errors localized to token verify calls",
                    ],
                ),
                RootCauseCandidate(
                    rank=2,
                    service="user-profile-service",
                    fault_type="Auth Verification Backlog",
                    confidence=0.41,
                    explanation=(
                        "Request queue depth increased while waiting on token checks "
                        "from auth-service."
                    ),
                    evidence_signals=[
                        "request_queue_depth = 148",
                        "auth_client_timeouts +190%",
                    ],
                ),
            ],
            services=[
                ServiceHealth(
                    service="api-gateway",
                    status="Degraded",
                    latency_p95_ms=780.0,
                    error_rate_pct=6.2,
                    cpu_pct=48.0,
                    upstream_dependencies=["auth-service", "user-profile-service"],
                ),
                ServiceHealth(
                    service="auth-service",
                    status="Critical",
                    latency_p95_ms=1120.0,
                    error_rate_pct=15.8,
                    cpu_pct=93.0,
                    upstream_dependencies=[],
                ),
                ServiceHealth(
                    service="user-profile-service",
                    status="Degraded",
                    latency_p95_ms=540.0,
                    error_rate_pct=4.9,
                    cpu_pct=37.0,
                    upstream_dependencies=["auth-service"],
                ),
            ],
            telemetry=[
                TelemetryPoint("14:00", "api-gateway", 85.0, 0.1),
                TelemetryPoint("14:00", "auth-service", 40.0, 0.1),
                TelemetryPoint("14:00", "user-profile-service", 60.0, 0.1),
                TelemetryPoint("14:05", "api-gateway", 210.0, 1.2),
                TelemetryPoint("14:05", "auth-service", 320.0, 3.4),
                TelemetryPoint("14:05", "user-profile-service", 190.0, 0.9),
                TelemetryPoint("14:10", "api-gateway", 780.0, 6.2),
                TelemetryPoint("14:10", "auth-service", 1120.0, 15.8),
                TelemetryPoint("14:10", "user-profile-service", 540.0, 4.9),
                TelemetryPoint("14:15", "api-gateway", 420.0, 2.4),
                TelemetryPoint("14:15", "auth-service", 610.0, 7.1),
                TelemetryPoint("14:15", "user-profile-service", 310.0, 1.8),
            ],
        )

        return {
            order_payment_cascade.incident.scenario_id: order_payment_cascade,
            checkout_latency.incident.scenario_id: checkout_latency,
            auth_memory_leak.incident.scenario_id: auth_memory_leak,
        }

