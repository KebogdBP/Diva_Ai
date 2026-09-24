"""Executable dependency rules for the infrastructure-independent core."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

CORE_ROOT = Path(__file__).parents[2] / "src" / "diva" / "core"
APPLICATION_ROOT = Path(__file__).parents[2] / "src" / "diva" / "application"
INTERFACES_ROOT = Path(__file__).parents[2] / "src" / "diva" / "interfaces"
MODULES_ROOT = Path(__file__).parents[2] / "src" / "diva" / "modules"
INTELLIGENCE_ROOT = Path(__file__).parents[2] / "src" / "diva" / "intelligence"


def imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.partition(".")[0])
    return roots


def test_core_imports_only_standard_library_and_core() -> None:
    violations: dict[str, set[str]] = {}
    allowed_roots = set(sys.stdlib_module_names) | {"__future__", "diva"}

    for path in CORE_ROOT.glob("*.py"):
        forbidden = imported_roots(path) - allowed_roots
        if forbidden:
            violations[path.name] = forbidden

    assert violations == {}


def test_core_never_imports_outside_its_own_package() -> None:
    violations: list[str] = []

    for path in CORE_ROOT.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = (node.module,)
            else:
                continue
            for name in names:
                if name == "diva" or (
                    name.startswith("diva.") and not name.startswith("diva.core")
                ):
                    violations.append(f"{path.name}: {name}")

    assert violations == []


def test_application_never_imports_infrastructure_or_interfaces() -> None:
    violations: list[str] = []

    for path in APPLICATION_ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = (node.module,)
            else:
                continue
            for name in names:
                if name == "diva" or (
                    name.startswith("diva.")
                    and not name.startswith(("diva.application", "diva.core"))
                ):
                    violations.append(f"{path.relative_to(APPLICATION_ROOT)}: {name}")

    assert violations == []


def test_interfaces_never_import_infrastructure() -> None:
    violations: list[str] = []

    for path in INTERFACES_ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = (node.module,)
            else:
                continue
            for name in names:
                if name.startswith("diva.infrastructure"):
                    violations.append(f"{path.relative_to(INTERFACES_ROOT)}: {name}")

    assert violations == []


def test_telegram_routers_do_not_import_processing_or_io_implementations() -> None:
    violations: list[str] = []
    forbidden_roots = {"aiohttp", "sqlite3", "subprocess", "requests"}

    for path in (INTERFACES_ROOT / "telegram").glob("*router.py"):
        forbidden = imported_roots(path) & forbidden_roots
        if forbidden:
            violations.append(f"{path.name}: {sorted(forbidden)}")

    assert violations == []


def test_video_and_audio_modules_do_not_import_each_other() -> None:
    violations: list[str] = []
    for module in ("video", "audio"):
        other = "audio" if module == "video" else "video"
        for path in (MODULES_ROOT / module).rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            if f"diva.modules.{other}" in source:
                violations.append(f"{module}/{path.name}")
    assert violations == []


def test_documents_module_does_not_import_images_module() -> None:
    violations = [
        str(path.relative_to(MODULES_ROOT))
        for path in (MODULES_ROOT / "documents").rglob("*.py")
        if "diva.modules.images" in path.read_text(encoding="utf-8")
    ]
    assert violations == []


def test_intelligence_never_imports_infrastructure_interfaces_or_modules() -> None:
    violations: list[str] = []
    forbidden = ("diva.infrastructure", "diva.interfaces", "diva.modules")
    for path in INTELLIGENCE_ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = (node.module,)
            else:
                continue
            violations.extend(
                f"{path.relative_to(INTELLIGENCE_ROOT)}: {name}"
                for name in names
                if name.startswith(forbidden)
            )
    assert violations == []
