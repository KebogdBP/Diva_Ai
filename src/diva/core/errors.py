"""Stable error taxonomy exposed by the domain and application layers."""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    """Machine-readable error codes safe to persist and expose to adapters."""

    INTERNAL = "internal"
    VALIDATION = "validation"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    FORBIDDEN = "forbidden"
    INVALID_OPERATION_TRANSITION = "invalid_operation_transition"
    CAPABILITY_NOT_FOUND = "capability_not_found"
    DUPLICATE_CAPABILITY = "duplicate_capability"
    TEMPORARY_UNAVAILABLE = "temporary_unavailable"
    MEDIA_VERIFICATION_REQUIRED = "media_verification_required"
    UNSUPPORTED_INPUT = "unsupported_input"
    LIMIT_EXCEEDED = "limit_exceeded"
    CAPABILITY_DISABLED = "capability_disabled"
    OPERATION_CANCELLED = "operation_cancelled"
    EXTERNAL_SERVICE_UNAVAILABLE = "external_service_unavailable"
    OPERATION_TIMEOUT = "operation_timeout"
    DELIVERY = "delivery"


class DivaError(Exception):
    """Base for expected failures that adapters can map without inspecting text."""

    code: ErrorCode = ErrorCode.INTERNAL
    public_message = "The operation could not be completed."
    retryable = False

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail
        super().__init__(detail or self.public_message)


class ValidationError(DivaError):
    """Input violates a domain contract."""

    code = ErrorCode.VALIDATION
    public_message = "The supplied data is invalid."


class NotFoundError(DivaError):
    """A requested entity does not exist."""

    code = ErrorCode.NOT_FOUND
    public_message = "The requested item was not found."


class ConflictError(DivaError):
    """A request conflicts with already persisted state."""

    code = ErrorCode.CONFLICT
    public_message = "The request conflicts with the current state."


class ForbiddenError(DivaError):
    """The actor is not allowed to access the requested entity."""

    code = ErrorCode.FORBIDDEN
    public_message = "Access is not allowed."


class InvalidOperationTransitionError(ConflictError):
    """An operation cannot move between the requested states."""

    code = ErrorCode.INVALID_OPERATION_TRANSITION


class CapabilityNotFoundError(NotFoundError):
    """No capability is registered under the requested identifier."""

    code = ErrorCode.CAPABILITY_NOT_FOUND


class DuplicateCapabilityError(ConflictError):
    """A registry already contains the requested capability identifier."""

    code = ErrorCode.DUPLICATE_CAPABILITY


class TemporaryUnavailableError(DivaError):
    """A dependency failed transiently and the request may be retried."""

    code = ErrorCode.TEMPORARY_UNAVAILABLE
    public_message = "The service is temporarily unavailable."
    retryable = True


class UnsupportedInputError(ValidationError):
    code = ErrorCode.UNSUPPORTED_INPUT
    public_message = "This input format is not supported."


class MediaUnavailableError(UnsupportedInputError):
    """The source site reports that the requested media cannot be accessed."""

    public_message = "The requested media is unavailable at its source."


class MediaRegionRestrictedError(MediaUnavailableError):
    """The source media is unavailable from the configured network region."""


class MediaVerificationRequiredError(DivaError):
    """The source requires verification that the bot cannot complete."""

    code = ErrorCode.MEDIA_VERIFICATION_REQUIRED
    public_message = "The source requires human verification."


class LimitExceededError(ValidationError):
    code = ErrorCode.LIMIT_EXCEEDED
    public_message = "The operation exceeds an allowed limit."


class CapabilityDisabledError(DivaError):
    code = ErrorCode.CAPABILITY_DISABLED
    public_message = "This capability is currently disabled."


class OperationCancelledError(DivaError):
    code = ErrorCode.OPERATION_CANCELLED
    public_message = "The operation was cancelled."


class ExternalServiceUnavailableError(TemporaryUnavailableError):
    code = ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE


class OperationTimeoutError(TemporaryUnavailableError):
    code = ErrorCode.OPERATION_TIMEOUT
    public_message = "The operation took too long and was stopped."


class DeliveryError(TemporaryUnavailableError):
    code = ErrorCode.DELIVERY
    public_message = "The result could not be delivered."


class DeliveryReconciliationRequiredError(DeliveryError):
    """Delivery may have happened, so automatic retry could duplicate the side effect."""

    retryable = False
