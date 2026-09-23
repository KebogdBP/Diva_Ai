from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from diva.cli import build_parser, main


def test_build_parser_uses_expected_program_name() -> None:
    assert build_parser().prog == "diva"


def test_main_prints_help_without_starting_external_services(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main([]) == 0
    assert "Diva_Ai service" in capsys.readouterr().out


def test_main_validates_non_secret_configuration(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DIVA_ENVIRONMENT", "test")
    monkeypatch.setenv("DIVA_DATA_DIR", "var/test")

    assert main(["--check-config"]) == 0
    output = capsys.readouterr().out
    assert "Configuration is valid" in output
    assert "environment=test" in output


def test_main_reports_invalid_configuration_without_secret(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DIVA_ENVIRONMENT", "invalid")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "must-not-leak")

    with pytest.raises(SystemExit) as error:
        main(["--check-config"])

    assert error.value.code == 2
    assert "must-not-leak" not in capsys.readouterr().err


def test_main_rejects_conflicting_actions(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--check-config", "--run-telegram"])

    assert error.value.code == 2
    assert "cannot be used together" in capsys.readouterr().err


def test_main_builds_and_runs_telegram_application(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application = Mock()
    application.run = AsyncMock()
    build = Mock(return_value=application)
    monkeypatch.setattr("diva.cli.build_telegram_application", build)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:TEST_TOKEN")

    assert main(["--run-telegram"]) == 0
    build.assert_called_once()
    application.run.assert_awaited_once()


def test_main_treats_keyboard_interrupt_as_clean_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application = Mock()
    application.run = AsyncMock(side_effect=KeyboardInterrupt)
    monkeypatch.setattr("diva.cli.build_telegram_application", Mock(return_value=application))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:TEST_TOKEN")

    assert main(["--run-telegram"]) == 0
