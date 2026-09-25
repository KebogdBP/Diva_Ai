from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from diva.application.session_service import CancelOutcome, OperationSummary
from diva.core.errors import (
    CapabilityDisabledError,
    CapabilityNotFoundError,
    ConflictError,
    DeliveryError,
    DeliveryReconciliationRequiredError,
    DivaError,
    DuplicateCapabilityError,
    ExternalServiceUnavailableError,
    ForbiddenError,
    InvalidOperationTransitionError,
    LimitExceededError,
    NotFoundError,
    OperationCancelledError,
    OperationTimeoutError,
    TemporaryUnavailableError,
    UnsupportedInputError,
    ValidationError,
)
from diva.core.identifiers import OperationId
from diva.core.operations import OperationStatus
from diva.interfaces.telegram.presenters import RussianPresenter


def test_presenter_renders_shell_views() -> None:
    presenter = RussianPresenter()
    summary = OperationSummary(
        OperationId(UUID("00000000-0000-4000-8000-000000000001")),
        "video.trim",
        OperationStatus.RUNNING,
        17,
    )

    assert "Diva_Ai" in presenter.start()
    assert "временно недоступна" in presenter.help(()).lower()
    assert "Видео" in presenter.help(("video.trim",))
    assert "/aigenerate" in presenter.help(("advanced.generate",))
    assert "Ссылка получена" in presenter.link_prompt()
    assert "не общаюсь как обычный чат-бот" in presenter.unknown_input()
    assert "нет операций" in presenter.status(None)
    assert "выполняется" in presenter.status(summary)
    assert "17 μ-credit" in presenter.status(summary)
    assert "отменила" in presenter.cancel(CancelOutcome.CANCELLED)
    assert "нет активной" in presenter.cancel(CancelOutcome.NOTHING_TO_CANCEL)
    assert "уже завершена" in presenter.cancel(CancelOutcome.ALREADY_FINISHED)


@pytest.mark.parametrize(
    "error",
    [
        DivaError(),
        ValidationError(),
        NotFoundError(),
        ConflictError(),
        ForbiddenError(),
        InvalidOperationTransitionError(),
        CapabilityNotFoundError(),
        DuplicateCapabilityError(),
        TemporaryUnavailableError(),
        UnsupportedInputError(),
        LimitExceededError(),
        CapabilityDisabledError(),
        OperationCancelledError(),
        ExternalServiceUnavailableError(),
        OperationTimeoutError(),
        DeliveryError(),
        DeliveryReconciliationRequiredError(),
    ],
)
def test_every_public_error_has_a_safe_localized_message(error: DivaError) -> None:
    rendered = RussianPresenter().error(error)

    assert rendered
    assert error.detail not in rendered if error.detail else True


def test_unexpected_error_contains_only_support_reference() -> None:
    rendered = RussianPresenter().unexpected_error("incident-123")

    assert "incident-123" in rendered
    assert str(datetime.now(UTC)) not in rendered
