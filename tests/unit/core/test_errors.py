"""Public error classification tests."""

from __future__ import annotations

import pytest

from diva.core.errors import (
    CapabilityNotFoundError,
    ConflictError,
    DeliveryReconciliationRequiredError,
    DivaError,
    DuplicateCapabilityError,
    ErrorCode,
    ForbiddenError,
    InvalidOperationTransitionError,
    MediaUnavailableError,
    NotFoundError,
    TemporaryUnavailableError,
    ValidationError,
)


@pytest.mark.parametrize(
    ("error", "code", "retryable"),
    [
        (DivaError(), ErrorCode.INTERNAL, False),
        (ValidationError(), ErrorCode.VALIDATION, False),
        (NotFoundError(), ErrorCode.NOT_FOUND, False),
        (ConflictError(), ErrorCode.CONFLICT, False),
        (ForbiddenError(), ErrorCode.FORBIDDEN, False),
        (
            InvalidOperationTransitionError(),
            ErrorCode.INVALID_OPERATION_TRANSITION,
            False,
        ),
        (CapabilityNotFoundError(), ErrorCode.CAPABILITY_NOT_FOUND, False),
        (DuplicateCapabilityError(), ErrorCode.DUPLICATE_CAPABILITY, False),
        (TemporaryUnavailableError(), ErrorCode.TEMPORARY_UNAVAILABLE, True),
        (MediaUnavailableError(), ErrorCode.UNSUPPORTED_INPUT, False),
        (DeliveryReconciliationRequiredError(), ErrorCode.DELIVERY, False),
    ],
)
def test_error_has_stable_classification(
    error: DivaError,
    code: ErrorCode,
    retryable: bool,
) -> None:
    assert error.code is code
    assert error.retryable is retryable
    assert str(error) == error.public_message


def test_internal_detail_is_available_without_changing_public_message() -> None:
    error = ValidationError("field x is malformed")

    assert error.detail == "field x is malformed"
    assert str(error) == "field x is malformed"
    assert error.public_message == "The supplied data is invalid."
