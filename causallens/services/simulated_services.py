"""Executable local Python microservice simulators for CausalLens Member 1."""

from dataclasses import dataclass, field
import math
import random
from typing import Any, Dict, List

from causallens.models.schemas import (
    FaultInjectionConfig,
    ServiceHealth,
    ServiceLogEntry,
    TelemetryPoint,
)

DEFAULT_WINDOWS: tuple[tuple[str, str, float], ...] = (
    ("09:00", "2026-12-09T09:00:00Z", 0.0),
    ("09:05", "2026-12-09T09:05:00Z", 0.55),
    ("09:10", "2026-12-09T09:10:00Z", 1.0),
    ("09:15", "2026-12-09T09:15:00Z", 0.45),
)


@dataclass
class RequestContext:
    """Shared execution context propagated across simulated service calls."""

    scenario_id: str
    trace_id: str
    window_label: str
    window_iso_prefix: str
    request_index: int
    fault_intensity: float
    rng: random.Random
    retry_pressure: int = 0
    service_request_ids: Dict[str, str] = field(default_factory=dict)
    failed_services: List[str] = field(default_factory=list)
    observed_db_lock_wait_ms: List[float] = field(default_factory=list)
    observed_pool_used_pct: List[float] = field(default_factory=list)

    def next_request_id(self, service_slug: str, service_name: str) -> str:
        """Assign or return a deterministic request ID for a service hop."""
        if service_name not in self.service_request_ids:
            req_id = f"req-{self.request_index:04d}-{service_slug}"
            self.service_request_ids[service_name] = req_id
        return self.service_request_ids[service_name]

    def record_failure(self, service_name: str) -> None:
        """Track distinct failing services along the trace."""
        if service_name not in self.failed_services:
            self.failed_services.append(service_name)

    def event_timestamp(self, second_offset: int) -> str:
        """Build an ISO-8601 UTC timestamp within the active simulation window."""
        sec = max(0, min(59, second_offset))
        return f"{self.window_iso_prefix[:17]}{sec:02d}Z"


@dataclass(frozen=True)
class ServiceCallResult:
    """Structured response returned by one simulated microservice call."""

    service: str
    success: bool
    status_code: int
    latency_ms: float
    error_code: str | None = None
    error_message: str | None = None
    caused_by: str | None = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class _WindowSample:
    """Per-request metric sample stored by a service for dynamic aggregation."""

    window_label: str
    latency_ms: float
    failed: bool
    cpu_pct: float


def _percentile(values: List[float], pct: float) -> float:
    """Compute linear-interpolated percentile without external dependencies."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 1)
    rank = (len(ordered) - 1) * pct
    low = int(math.floor(rank))
    high = int(math.ceil(rank))
    if low == high:
        return round(ordered[low], 1)
    frac = rank - low
    return round(ordered[low] + (ordered[high] - ordered[low]) * frac, 1)


def _derive_health_status(
    latency_p95_ms: float, error_rate_pct: float, cpu_pct: float
) -> str:
    """Classify service health from simulated latency, errors, and CPU."""
    if error_rate_pct >= 12.0 or cpu_pct >= 88.0:
        return "Critical"
    if error_rate_pct >= 3.0 and latency_p95_ms >= 750.0:
        return "Critical"
    if error_rate_pct >= 1.5 or latency_p95_ms >= 350.0 or cpu_pct >= 75.0:
        return "Degraded"
    return "Healthy"


class SimulatedMicroservice:
    """Base class for deterministic local Python microservice simulators."""

    def __init__(
        self,
        name: str,
        slug: str,
        dependencies: List[str],
        base_cpu_pct: float,
        log_sink: List[ServiceLogEntry],
    ) -> None:
        self.name = name
        self.slug = slug
        self.dependencies = list(dependencies)
        self.base_cpu_pct = base_cpu_pct
        self._log_sink = log_sink
        self._samples: List[_WindowSample] = []

    def _emit_log(
        self,
        ctx: RequestContext,
        level: str,
        event: str,
        message: str,
        status: str,
        latency_ms: float,
        second_offset: int,
        error_details: Dict[str, Any] | None = None,
    ) -> ServiceLogEntry:
        """Append a machine-readable structured log entry to the shared sink."""
        req_id = ctx.next_request_id(self.slug, self.name)
        entry = ServiceLogEntry(
            timestamp=ctx.event_timestamp(second_offset),
            level=level,
            service=self.name,
            event=event,
            message=message,
            request_id=req_id,
            trace_id=ctx.trace_id,
            scenario_id=ctx.scenario_id,
            status=status,
            latency_ms=round(latency_ms, 1),
            error_details=error_details,
        )
        self._log_sink.append(entry)
        return entry

    def _record_sample(
        self, ctx: RequestContext, latency_ms: float, failed: bool, cpu_pct: float
    ) -> None:
        """Record an invocation sample for telemetry and ServiceHealth rollup."""
        self._samples.append(
            _WindowSample(
                window_label=ctx.window_label,
                latency_ms=round(latency_ms, 1),
                failed=failed,
                cpu_pct=round(min(99.0, max(5.0, cpu_pct)), 1),
            )
        )

    def build_service_health(self, peak_window: str | None = None) -> ServiceHealth:
        """Aggregate recorded calls into a ServiceHealth snapshot."""
        target_samples = self._samples
        if peak_window is not None:
            window_matches = [
                s for s in self._samples if s.window_label == peak_window
            ]
            if window_matches:
                target_samples = window_matches

        if not target_samples:
            return ServiceHealth(
                service=self.name,
                status="Healthy",
                latency_p95_ms=0.0,
                error_rate_pct=0.0,
                cpu_pct=self.base_cpu_pct,
                upstream_dependencies=list(self.dependencies),
            )

        latencies = [s.latency_ms for s in target_samples]
        failures = sum(1 for s in target_samples if s.failed)
        p95 = _percentile(latencies, 0.95)
        err_pct = round((failures / len(target_samples)) * 100.0, 1)
        avg_cpu = round(
            sum(s.cpu_pct for s in target_samples) / len(target_samples), 1
        )
        status = _derive_health_status(p95, err_pct, avg_cpu)

        return ServiceHealth(
            service=self.name,
            status=status,
            latency_p95_ms=p95,
            error_rate_pct=err_pct,
            cpu_pct=avg_cpu,
            upstream_dependencies=list(self.dependencies),
        )

    def build_telemetry_points(self, windows: List[str]) -> List[TelemetryPoint]:
        """Aggregate recorded calls per window into TelemetryPoint series."""
        points: List[TelemetryPoint] = []
        for win in windows:
            win_samples = [s for s in self._samples if s.window_label == win]
            if not win_samples:
                continue
            latencies = [s.latency_ms for s in win_samples]
            failures = sum(1 for s in win_samples if s.failed)
            p95 = _percentile(latencies, 0.95)
            err_pct = round((failures / len(win_samples)) * 100.0, 1)
            points.append(
                TelemetryPoint(
                    timestamp=win,
                    service=self.name,
                    latency_ms=p95,
                    error_rate_pct=err_pct,
                )
            )
        return points


class PaymentDBService(SimulatedMicroservice):
    """Simulated Payment DB supporting normal queries and lock/pool faults."""

    def __init__(
        self,
        fault_config: FaultInjectionConfig,
        log_sink: List[ServiceLogEntry],
    ) -> None:
        super().__init__(
            name="Payment DB",
            slug="payment-db",
            dependencies=[],
            base_cpu_pct=28.0,
            log_sink=log_sink,
        )
        self._fault_config = fault_config

    def execute_payment_write(
        self, ctx: RequestContext, attempt: int = 1
    ) -> ServiceCallResult:
        """Simulate a transactional payment write against Payment DB."""
        return self._run_query(
            ctx=ctx,
            operation="execute_payment_write",
            base_query_ms=19.0,
            write_lock_factor=1.0,
            attempt=attempt,
        )

    def read_payment_status(
        self, ctx: RequestContext, attempt: int = 1
    ) -> ServiceCallResult:
        """Simulate a payment verification lookup query against Payment DB."""
        return self._run_query(
            ctx=ctx,
            operation="read_payment_status",
            base_query_ms=14.0,
            write_lock_factor=0.68,
            attempt=attempt,
        )

    def _run_query(
        self,
        ctx: RequestContext,
        operation: str,
        base_query_ms: float,
        write_lock_factor: float,
        attempt: int,
    ) -> ServiceCallResult:
        fault_active = (
            self._fault_config.enabled
            and self._fault_config.target_service == self.name
            and ctx.fault_intensity > 0.0
        )

        jitter = ctx.rng.uniform(0.0, 6.0)
        if not fault_active:
            latency_ms = base_query_ms + jitter
            cpu_pct = self.base_cpu_pct + ctx.rng.uniform(0.0, 5.0)
            ctx.observed_db_lock_wait_ms.append(round(3.0 + jitter * 0.5, 1))
            ctx.observed_pool_used_pct.append(28.0)
            self._record_sample(ctx, latency_ms, failed=False, cpu_pct=cpu_pct)
            self._emit_log(
                ctx=ctx,
                level="INFO",
                event=f"db.{operation}.ok",
                message=f"Payment DB {operation} completed cleanly.",
                status="OK",
                latency_ms=latency_ms,
                second_offset=(ctx.request_index % 45) + 4,
            )
            return ServiceCallResult(
                service=self.name,
                success=True,
                status_code=200,
                latency_ms=round(latency_ms, 1),
                metadata={"pool_used_pct": 28.0, "lock_wait_ms": 5.0},
            )

        # Fault-injected path: row-lock contention + connection-pool saturation.
        intensity = ctx.fault_intensity
        retry_load = ctx.retry_pressure * 1.15
        effective_load = (self._fault_config.concurrent_load * intensity) + retry_load
        pool_capacity = max(1, self._fault_config.pool_capacity)
        pool_used_pct = min(100.0, round((effective_load / pool_capacity) * 76.0, 1))

        # Deterministic variation across requests creates realistic p95 & tail timeouts.
        contention_spread = ctx.rng.uniform(0.65, 1.35)
        lock_wait_ms = (
            self._fault_config.db_lock_wait_ms
            * intensity
            * write_lock_factor
            * contention_spread
            + (ctx.retry_pressure * 65.0)
        )
        total_latency = base_query_ms + lock_wait_ms
        cpu_pct = min(98.0, self.base_cpu_pct + 42.0 * intensity + ctx.retry_pressure * 4.5)

        ctx.observed_db_lock_wait_ms.append(round(lock_wait_ms, 1))
        ctx.observed_pool_used_pct.append(pool_used_pct)

        if pool_used_pct >= 98.0 and ctx.rng.random() < (0.35 * intensity):
            capped_latency = min(total_latency, self._fault_config.db_timeout_ms)
            ctx.record_failure(self.name)
            self._record_sample(ctx, capped_latency, failed=True, cpu_pct=cpu_pct)
            self._emit_log(
                ctx=ctx,
                level="ERROR",
                event="db.pool.exhausted",
                message=(
                    f"Payment DB connection pool saturated ({pool_used_pct:.0f}% used) "
                    f"during {operation} (attempt {attempt})."
                ),
                status="ERROR",
                latency_ms=capped_latency,
                second_offset=(ctx.request_index % 45) + 4,
                error_details={
                    "error_code": "DB_POOL_EXHAUSTED",
                    "fault_type": self._fault_config.fault_type,
                    "pool_used_pct": pool_used_pct,
                    "lock_wait_ms": round(lock_wait_ms, 1),
                    "attempt": attempt,
                },
            )
            return ServiceCallResult(
                service=self.name,
                success=False,
                status_code=503,
                latency_ms=round(capped_latency, 1),
                error_code="DB_POOL_EXHAUSTED",
                error_message="Connection pool exhausted waiting on row locks.",
                caused_by=self.name,
                metadata={"pool_used_pct": pool_used_pct, "lock_wait_ms": round(lock_wait_ms, 1)},
            )

        if total_latency > self._fault_config.db_timeout_ms:
            capped_latency = self._fault_config.db_timeout_ms + ctx.rng.uniform(10.0, 90.0)
            ctx.record_failure(self.name)
            self._record_sample(ctx, capped_latency, failed=True, cpu_pct=cpu_pct)
            self._emit_log(
                ctx=ctx,
                level="ERROR",
                event="db.lock.timeout",
                message=(
                    f"Payment DB row-lock wait ({lock_wait_ms:.0f}ms) exceeded statement "
                    f"timeout on {operation} (attempt {attempt})."
                ),
                status="TIMEOUT",
                latency_ms=capped_latency,
                second_offset=(ctx.request_index % 45) + 4,
                error_details={
                    "error_code": "DB_LOCK_TIMEOUT",
                    "fault_type": self._fault_config.fault_type,
                    "pool_used_pct": pool_used_pct,
                    "lock_wait_ms": round(lock_wait_ms, 1),
                    "attempt": attempt,
                },
            )
            return ServiceCallResult(
                service=self.name,
                success=False,
                status_code=503,
                latency_ms=round(capped_latency, 1),
                error_code="DB_LOCK_TIMEOUT",
                error_message=f"Row-lock timeout after {lock_wait_ms:.0f}ms.",
                caused_by=self.name,
                metadata={"pool_used_pct": pool_used_pct, "lock_wait_ms": round(lock_wait_ms, 1)},
            )

        # Slow but completed below hard DB timeout.
        self._record_sample(ctx, total_latency, failed=False, cpu_pct=cpu_pct)
        self._emit_log(
            ctx=ctx,
            level="WARN",
            event="db.lock.contention",
            message=(
                f"Payment DB experienced elevated lock wait ({lock_wait_ms:.0f}ms) "
                f"on {operation}."
            ),
            status="DEGRADED",
            latency_ms=total_latency,
            second_offset=(ctx.request_index % 45) + 4,
        )
        return ServiceCallResult(
            service=self.name,
            success=True,
            status_code=200,
            latency_ms=round(total_latency, 1),
            caused_by=self.name,
            metadata={"pool_used_pct": pool_used_pct, "lock_wait_ms": round(lock_wait_ms, 1)},
        )


class PaymentService(SimulatedMicroservice):
    """Simulated Payment Service calling Payment DB with timeouts & retries."""

    def __init__(
        self,
        payment_db: PaymentDBService,
        max_retries: int,
        downstream_timeout_ms: float,
        log_sink: List[ServiceLogEntry],
    ) -> None:
        super().__init__(
            name="Payment Service",
            slug="payment",
            dependencies=[payment_db.name],
            base_cpu_pct=34.0,
            log_sink=log_sink,
        )
        self._payment_db = payment_db
        self._max_retries = max_retries
        self._downstream_timeout_ms = downstream_timeout_ms

    def charge(self, ctx: RequestContext) -> ServiceCallResult:
        """Process a payment charge by writing to Payment DB with bounded retries."""
        return self._execute_with_retries(ctx, is_write=True)

    def lookup_payment_status(self, ctx: RequestContext) -> ServiceCallResult:
        """Verify payment status for receipt dispatch via Payment DB."""
        return self._execute_with_retries(ctx, is_write=False)

    def _execute_with_retries(
        self, ctx: RequestContext, is_write: bool
    ) -> ServiceCallResult:
        op_name = "charge" if is_write else "lookup_payment_status"
        accumulated_ms = 0.0
        last_db_result: ServiceCallResult | None = None
        attempts_allowed = 1 + max(0, self._max_retries)

        for attempt in range(1, attempts_allowed + 1):
            local_overhead = 22.0 + ctx.rng.uniform(0.0, 12.0)
            db_result = (
                self._payment_db.execute_payment_write(ctx, attempt=attempt)
                if is_write
                else self._payment_db.read_payment_status(ctx, attempt=attempt)
            )
            last_db_result = db_result
            step_latency = local_overhead + db_result.latency_ms
            accumulated_ms += step_latency

            timed_out_by_client = db_result.latency_ms > self._downstream_timeout_ms
            if db_result.success and not timed_out_by_client:
                cpu_pct = self.base_cpu_pct + min(52.0, (accumulated_ms / 18.0))
                self._record_sample(ctx, accumulated_ms, failed=False, cpu_pct=cpu_pct)
                level = "WARN" if accumulated_ms > 250.0 else "INFO"
                status = "DEGRADED" if accumulated_ms > 250.0 else "OK"
                self._emit_log(
                    ctx=ctx,
                    level=level,
                    event=f"payment.{op_name}.ok",
                    message=(
                        f"Payment Service {op_name} succeeded on attempt {attempt} "
                        f"({accumulated_ms:.0f}ms)."
                    ),
                    status=status,
                    latency_ms=accumulated_ms,
                    second_offset=(ctx.request_index % 45) + 5,
                )
                return ServiceCallResult(
                    service=self.name,
                    success=True,
                    status_code=200,
                    latency_ms=round(accumulated_ms, 1),
                    caused_by=db_result.caused_by,
                    metadata={"attempts": attempt},
                )

            if attempt < attempts_allowed:
                # Retry amplification adds real load/contention on Payment DB.
                ctx.retry_pressure += 1
                backoff_ms = 25.0 * attempt
                accumulated_ms += backoff_ms
                self._emit_log(
                    ctx=ctx,
                    level="WARN",
                    event="payment.db_call.retry",
                    message=(
                        f"Payment Service retrying {self._payment_db.name} after "
                        f"{db_result.error_code or 'SLOW_RESPONSE'} (attempt {attempt})."
                    ),
                    status="DEGRADED",
                    latency_ms=step_latency,
                    second_offset=(ctx.request_index % 45) + 5,
                    error_details={
                        "upstream_service": self._payment_db.name,
                        "upstream_error": db_result.error_code or "CLIENT_TIMEOUT",
                        "attempt": attempt,
                    },
                )

        # All retries exhausted -> cascading failure in Payment Service.
        cpu_pct = min(92.0, self.base_cpu_pct + 32.0 + ctx.retry_pressure * 3.0)
        ctx.record_failure(self.name)
        self._record_sample(ctx, accumulated_ms, failed=True, cpu_pct=cpu_pct)
        root_err = (
            last_db_result.error_code
            if last_db_result and last_db_result.error_code
            else "DOWNSTREAM_TIMEOUT"
        )
        self._emit_log(
            ctx=ctx,
            level="ERROR",
            event=f"payment.{op_name}.failed",
            message=(
                f"Payment Service {op_name} failed after {attempts_allowed} attempts "
                f"waiting on {self._payment_db.name} ({root_err})."
            ),
            status="TIMEOUT",
            latency_ms=accumulated_ms,
            second_offset=(ctx.request_index % 45) + 6,
            error_details={
                "error_code": "PAYMENT_DOWNSTREAM_FAILURE",
                "upstream_service": self._payment_db.name,
                "upstream_error": root_err,
                "attempts": attempts_allowed,
            },
        )
        return ServiceCallResult(
            service=self.name,
            success=False,
            status_code=504,
            latency_ms=round(accumulated_ms, 1),
            error_code="PAYMENT_DOWNSTREAM_FAILURE",
            error_message=f"Payment DB call failed ({root_err}).",
            caused_by=(
                last_db_result.caused_by
                if (last_db_result and last_db_result.caused_by)
                else self._payment_db.name
            ),
            metadata={"attempts": attempts_allowed},
        )


class NotificationService(SimulatedMicroservice):
    """Simulated Notification Service that verifies payment state before dispatch."""

    def __init__(
        self,
        payment_service: PaymentService,
        lookup_timeout_ms: float,
        log_sink: List[ServiceLogEntry],
    ) -> None:
        super().__init__(
            name="Notification Service",
            slug="notification",
            dependencies=[payment_service.name],
            base_cpu_pct=36.0,
            log_sink=log_sink,
        )
        self._payment_service = payment_service
        self._lookup_timeout_ms = lookup_timeout_ms

    def send_receipt(self, ctx: RequestContext) -> ServiceCallResult:
        """Verify payment status with Payment Service and send receipt."""
        local_ms = 18.0 + ctx.rng.uniform(0.0, 8.0)
        verify_result = self._payment_service.lookup_payment_status(ctx)
        total_ms = local_ms + verify_result.latency_ms
        # Notification CPU stays relatively low because threads block on I/O.
        cpu_pct = self.base_cpu_pct + ctx.rng.uniform(0.0, 5.0)

        if not verify_result.success or verify_result.latency_ms > self._lookup_timeout_ms:
            ctx.record_failure(self.name)
            self._record_sample(ctx, total_ms, failed=True, cpu_pct=cpu_pct)
            reason = verify_result.error_code or "PAYMENT_LOOKUP_TIMEOUT"
            self._emit_log(
                ctx=ctx,
                level="ERROR",
                event="notification.receipt.failed",
                message=(
                    "Notification Service failed to verify payment with "
                    f"{self._payment_service.name}: {reason}."
                ),
                status="ERROR",
                latency_ms=total_ms,
                second_offset=(ctx.request_index % 45) + 7,
                error_details={
                    "error_code": "PAYMENT_VERIFICATION_FAILED",
                    "upstream_service": self._payment_service.name,
                    "caused_by": verify_result.caused_by or self._payment_service.name,
                },
            )
            return ServiceCallResult(
                service=self.name,
                success=False,
                status_code=502,
                latency_ms=round(total_ms, 1),
                error_code="PAYMENT_VERIFICATION_FAILED",
                error_message="Receipt dispatch failed awaiting Payment Service.",
                caused_by=verify_result.caused_by or self._payment_service.name,
            )

        level = "WARN" if total_ms > 250.0 else "INFO"
        status = "DEGRADED" if total_ms > 250.0 else "OK"
        self._record_sample(ctx, total_ms, failed=False, cpu_pct=cpu_pct)
        self._emit_log(
            ctx=ctx,
            level=level,
            event="notification.receipt.dispatched",
            message="Order confirmation receipt dispatched.",
            status=status,
            latency_ms=total_ms,
            second_offset=(ctx.request_index % 45) + 7,
        )
        return ServiceCallResult(
            service=self.name,
            success=True,
            status_code=200,
            latency_ms=round(total_ms, 1),
        )


class InventoryService(SimulatedMicroservice):
    """Simulated Inventory Service independent of Payment DB."""

    def __init__(self, log_sink: List[ServiceLogEntry]) -> None:
        super().__init__(
            name="Inventory Service",
            slug="inventory",
            dependencies=[],
            base_cpu_pct=25.0,
            log_sink=log_sink,
        )

    def reserve_stock(self, ctx: RequestContext) -> ServiceCallResult:
        """Reserve order inventory locally with zero Payment DB dependency."""
        latency_ms = 31.0 + ctx.rng.uniform(0.0, 8.0)
        cpu_pct = self.base_cpu_pct + ctx.rng.uniform(0.0, 4.0)
        self._record_sample(ctx, latency_ms, failed=False, cpu_pct=cpu_pct)
        self._emit_log(
            ctx=ctx,
            level="INFO",
            event="inventory.reserve.ok",
            message="Inventory stock reserved for order.",
            status="OK",
            latency_ms=latency_ms,
            second_offset=(ctx.request_index % 45) + 2,
        )
        return ServiceCallResult(
            service=self.name,
            success=True,
            status_code=200,
            latency_ms=round(latency_ms, 1),
        )


class OrderService(SimulatedMicroservice):
    """Simulated Order Service orchestrating Inventory, Payment, and Notification."""

    def __init__(
        self,
        payment_service: PaymentService,
        inventory_service: InventoryService,
        notification_service: NotificationService,
        sla_timeout_ms: float,
        log_sink: List[ServiceLogEntry],
    ) -> None:
        super().__init__(
            name="Order Service",
            slug="order",
            dependencies=[
                payment_service.name,
                inventory_service.name,
                notification_service.name,
            ],
            base_cpu_pct=44.0,
            log_sink=log_sink,
        )
        self._payment_service = payment_service
        self._inventory_service = inventory_service
        self._notification_service = notification_service
        self._sla_timeout_ms = sla_timeout_ms

    def place_order(self, ctx: RequestContext) -> ServiceCallResult:
        """Execute POST /api/v1/orders across downstream microservices."""
        orchestration_ms = 14.0 + ctx.rng.uniform(0.0, 6.0)
        inventory_res = self._inventory_service.reserve_stock(ctx)
        payment_res = self._payment_service.charge(ctx)

        # Trigger receipt / payment-status notification workflow even if slow;
        # on hard payment failure, NotificationService also hits payment lookup.
        notification_res = self._notification_service.send_receipt(ctx)

        total_ms = (
            orchestration_ms
            + inventory_res.latency_ms
            + payment_res.latency_ms
            + (notification_res.latency_ms * 0.35)
        )
        cpu_pct = self.base_cpu_pct + min(15.0, (total_ms / 180.0))

        downstream_failure = (
            not payment_res.success
            or not notification_res.success
            or total_ms > self._sla_timeout_ms
        )

        if downstream_failure:
            ctx.record_failure(self.name)
            self._record_sample(ctx, total_ms, failed=True, cpu_pct=cpu_pct)
            failed_dep = (
                self._payment_service.name
                if not payment_res.success
                else self._notification_service.name
            )
            root_cause = (
                payment_res.caused_by
                or notification_res.caused_by
                or failed_dep
            )
            err_code = (
                "ORDER_SLA_TIMEOUT"
                if total_ms > self._sla_timeout_ms and payment_res.success
                else "ORDER_PAYMENT_CASCADE_FAILURE"
            )
            self._emit_log(
                ctx=ctx,
                level="ERROR",
                event="order.create.failed",
                message=(
                    f"Order Service request failed due to downstream degradation in "
                    f"{failed_dep} (root origin: {root_cause})."
                ),
                status="ERROR",
                latency_ms=total_ms,
                second_offset=(ctx.request_index % 45) + 9,
                error_details={
                    "error_code": err_code,
                    "failed_dependency": failed_dep,
                    "root_origin": root_cause,
                    "inventory_status": inventory_res.status_code,
                    "payment_status": payment_res.status_code,
                    "notification_status": notification_res.status_code,
                },
            )
            return ServiceCallResult(
                service=self.name,
                success=False,
                status_code=503,
                latency_ms=round(total_ms, 1),
                error_code=err_code,
                error_message=f"Downstream failure in {failed_dep}.",
                caused_by=root_cause,
            )

        level = "WARN" if total_ms > 400.0 else "INFO"
        status = "DEGRADED" if total_ms > 400.0 else "OK"
        self._record_sample(ctx, total_ms, failed=False, cpu_pct=cpu_pct)
        self._emit_log(
            ctx=ctx,
            level=level,
            event="order.create.succeeded",
            message="Order created successfully.",
            status=status,
            latency_ms=total_ms,
            second_offset=(ctx.request_index % 45) + 9,
        )
        return ServiceCallResult(
            service=self.name,
            success=True,
            status_code=200,
            latency_ms=round(total_ms, 1),
        )
