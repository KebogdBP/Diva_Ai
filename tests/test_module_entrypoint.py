from __future__ import annotations

import os
import subprocess
import sys


def test_module_entrypoint_validates_configuration_without_network() -> None:
    environment = os.environ.copy()
    environment.update({"DIVA_ENVIRONMENT": "test", "DIVA_DATA_DIR": "var/test"})

    result = subprocess.run(
        [sys.executable, "-m", "diva", "--check-config"],
        check=False,
        capture_output=True,
        env=environment,
        text=True,
        timeout=10,
    )

    assert result.returncode == 0
    assert "Configuration is valid" in result.stdout
    assert result.stderr == ""
