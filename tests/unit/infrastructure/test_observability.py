from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from diva.core.capabilities import ResourceClass
from diva.core.identifiers import JobId, OperationId
from diva.core.jobs import Job
from diva.infrastructure.observability import NoOpJobTelemetry, build_job_telemetry


def test_disabled_telemetry_is_no_op_without_endpoint() -> None:
    telemetry = build_job_telemetry(enabled=False, endpoint=None, service_name="diva-ai")
    job = Job.create(
        job_id=JobId(UUID("10000000-0000-4000-8000-000000000001")),
        operation_id=OperationId(UUID("20000000-0000-4000-8000-000000000001")),
        resource_class=ResourceClass.CPU_MEDIA,
        queue="media_cpu",
        max_attempts=2,
        payload={"handler": "secret-user-payload"},
        now=datetime(2026, 9, 24, tzinfo=UTC),
    )

    assert isinstance(telemetry, NoOpJobTelemetry)
    with telemetry.execution(job) as observation:
        observation.finish("succeeded")


def test_enabled_telemetry_requires_endpoint() -> None:
    with pytest.raises(ValueError, match="endpoint"):
        build_job_telemetry(enabled=True, endpoint=None, service_name="diva-ai")
