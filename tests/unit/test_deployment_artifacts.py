from __future__ import annotations

import json
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).parents[2]


def test_release_script_is_valid_bash_and_has_health_rollback_backup() -> None:
    script = PROJECT_ROOT / "deploy" / "release.sh"
    result = subprocess.run(  # noqa: S603 - fixed shell and repository-owned script
        ["/bin/bash", "-n", str(script)],
        check=False,
        capture_output=True,
        text=True,
    )
    source = script.read_text(encoding="utf-8")

    assert result.returncode == 0, result.stderr
    assert "rollback" in source
    assert "--backup-now" in source
    assert "--health-check" in source
    assert "--telegram-smoke" in source
    assert "TELEGRAM_BOT_TOKEN" not in source
    assert 'source "${ENV_FILE}"' in source
    assert 'runuser -u "${APP_USER}"' in source
    assert '"${EUID}" -ne 0' in source
    assert "prune_old_releases" in source
    assert "deploy/systemd/diva-ai.service" in source


def test_systemd_units_have_resilient_restart_hardening_and_daily_restore_drill() -> None:
    service = (PROJECT_ROOT / "deploy/systemd/diva-ai.service").read_text(encoding="utf-8")
    backup = (PROJECT_ROOT / "deploy/systemd/diva-ai-backup.service").read_text(encoding="utf-8")
    timer = (PROJECT_ROOT / "deploy/systemd/diva-ai-backup.timer").read_text(encoding="utf-8")

    assert "--health-check" not in service
    assert "Restart=always" in service
    assert "RestartSec=30s" in service
    assert "current/.venv/bin:/usr/local/sbin" in service
    assert "NoNewPrivileges=true" in service
    assert "CapabilityBoundingSet=\n" in service
    assert "PrivateDevices=true" in service
    assert "ProtectKernelTunables=true" in service
    assert "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6" in service
    assert "TasksMax=256" in service
    assert "MemoryMax=2560M" in service
    assert "--backup-now" in backup
    assert "OnCalendar=daily" in timer


def test_observability_artifacts_define_user_slo_signals() -> None:
    dashboard = json.loads(
        (PROJECT_ROOT / "deploy/observability/diva-ai-grafana-dashboard.json").read_text(
            encoding="utf-8"
        )
    )
    alerts = (PROJECT_ROOT / "deploy/observability/alerts.yaml").read_text(encoding="utf-8")
    collector = (PROJECT_ROOT / "deploy/observability/otel-collector.yaml").read_text(
        encoding="utf-8"
    )

    assert dashboard["uid"] == "diva-ai-slo"
    assert len(dashboard["panels"]) == 3
    assert "DivaAiQueueWaitP95High" in alerts
    assert "DivaAiJobFailureRatioHigh" in alerts
    assert "127.0.0.1:4318" in collector
