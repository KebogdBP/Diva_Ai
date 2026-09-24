"""Transaction boundary shared by application use cases."""

from __future__ import annotations

from types import TracebackType
from typing import Protocol, Self

from diva.application.ports.repositories import (
    ArtifactRepository,
    BillingRepository,
    DeliveryRepository,
    JobRepository,
    OperationEventRepository,
    OperationRepository,
    OperationUsageRepository,
    SessionRepository,
    TranscriptRepository,
)


class UnitOfWork(Protocol):
    """Atomic boundary for repositories participating in one use case."""

    @property
    def operations(self) -> OperationRepository: ...

    @property
    def operation_events(self) -> OperationEventRepository: ...

    @property
    def sessions(self) -> SessionRepository: ...

    @property
    def jobs(self) -> JobRepository: ...

    @property
    def artifacts(self) -> ArtifactRepository: ...

    @property
    def deliveries(self) -> DeliveryRepository: ...

    @property
    def transcripts(self) -> TranscriptRepository: ...

    @property
    def billing(self) -> BillingRepository: ...

    @property
    def operation_usage(self) -> OperationUsageRepository: ...

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...
