from __future__ import annotations

import diva


def test_installed_package_has_version() -> None:
    assert diva.__version__ == "0.1.0"
