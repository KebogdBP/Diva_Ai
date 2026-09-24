"""Provider-neutral integer operation usage and cost records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from diva.core.errors import ValidationError
from diva.core.identifiers import OperationId
from diva.core.time import as_utc


@dataclass(frozen=True, slots=True)
class OperationUsage:
    operation_id: OperationId
    usage_key: str
    provider: str
    model: str
    input_units: int
    output_units: int
    cost_microunits: int
    recorded_at: datetime

    def __post_init__(self) -> None:
        if not all(item.strip() for item in (self.usage_key, self.provider, self.model)):
            raise ValidationError("operation usage provenance must not be empty")
        values = (self.input_units, self.output_units, self.cost_microunits)
        if any(
            not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values
        ):
            raise ValidationError("operation usage values must be non-negative integers")
        object.__setattr__(self, "recorded_at", as_utc(self.recorded_at))


@dataclass(frozen=True, slots=True)
class OperationUsageTotal:
    input_units: int
    output_units: int
    cost_microunits: int

    @classmethod
    def from_records(cls, records: tuple[OperationUsage, ...]) -> OperationUsageTotal:
        return cls(
            sum(item.input_units for item in records),
            sum(item.output_units for item in records),
            sum(item.cost_microunits for item in records),
        )
