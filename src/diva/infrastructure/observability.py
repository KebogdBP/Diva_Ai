"""OpenTelemetry adapter with bounded, content-free job attributes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import perf_counter
from typing import Final

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode

from diva.application.ports.telemetry import JobExecutionObservation, NoOpJobTelemetry
from diva.core.jobs import Job

_INSTRUMENTATION_NAME: Final = "diva.jobs"


@dataclass(slots=True)
class _Observation:
    span: trace.Span
    counter: metrics.Counter
    duration: metrics.Histogram
    attributes: dict[str, str]
    started: float
    outcome: str = "unknown"

    def finish(self, outcome: str) -> None:
        self.outcome = outcome

    def close(self) -> None:
        attributes = {**self.attributes, "job.outcome": self.outcome}
        self.span.set_attribute("job.outcome", self.outcome)
        if self.outcome in {"failed", "cancelled"}:
            self.span.set_status(Status(StatusCode.ERROR, self.outcome))
        self.counter.add(1, attributes)
        self.duration.record((perf_counter() - self.started) * 1000, attributes)


class OpenTelemetryJobTelemetry:
    """Create one short span and two metrics per durable job execution."""

    def __init__(self, tracer: trace.Tracer, meter: metrics.Meter) -> None:
        self._tracer = tracer
        self._counter = meter.create_counter("diva.job.executions")
        self._duration = meter.create_histogram("diva.job.duration", unit="ms")
        self._queue_wait = meter.create_histogram("diva.job.queue_wait", unit="ms")

    @contextmanager
    def execution(self, job: Job) -> Iterator[JobExecutionObservation]:
        attributes = {
            "job.id": str(job.id),
            "job.queue": job.queue,
            "job.resource_class": job.resource_class.value,
        }
        self._queue_wait.record(
            max(0.0, (job.updated_at - job.created_at).total_seconds() * 1000),
            attributes,
        )
        with self._tracer.start_as_current_span("diva.job.execute", attributes=attributes) as span:
            observation = _Observation(
                span,
                self._counter,
                self._duration,
                attributes,
                perf_counter(),
            )
            try:
                yield observation
            finally:
                observation.close()


def build_job_telemetry(
    *, enabled: bool, endpoint: str | None, service_name: str
) -> OpenTelemetryJobTelemetry | NoOpJobTelemetry:
    """Build isolated SDK providers; disabled mode performs no registration or I/O."""
    if not enabled:
        return NoOpJobTelemetry()
    if endpoint is None:
        raise ValueError("OpenTelemetry endpoint is required when telemetry is enabled")
    resource = Resource.create({"service.name": service_name})
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces"))
    )
    metric_reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=f"{endpoint.rstrip('/')}/v1/metrics")
    )
    meter_provider = MeterProvider(resource=resource, metric_readers=(metric_reader,))
    return OpenTelemetryJobTelemetry(
        tracer_provider.get_tracer(_INSTRUMENTATION_NAME),
        meter_provider.get_meter(_INSTRUMENTATION_NAME),
    )
