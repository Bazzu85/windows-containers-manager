from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from docker_manager.engine import (
    EngineRequest,
    build_engine_command,
    parse_engine_result,
    parse_powershell_stderr,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def test_scan_excludes_application_config_and_logs(tmp_path: Path) -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        pytest.skip("Windows PowerShell is not installed.")

    (tmp_path / "config").mkdir()
    (tmp_path / "logs").mkdir()
    (tmp_path / "valid").mkdir()
    excluded = tmp_path / "ignored"
    excluded.mkdir()
    for directory in (
        tmp_path / "config",
        tmp_path / "logs",
        tmp_path / "valid",
        excluded,
    ):
        (directory / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")

    request = EngineRequest(
        mode="Scan",
        containers_directory=tmp_path,
        app_directory=tmp_path,
        excluded_directories=(excluded,),
    )
    command = build_engine_command(
        powershell,
        REPOSITORY_ROOT / "docker-manager.ps1",
        request,
    )
    completed = subprocess.run(
        command,
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )

    result = parse_engine_result(completed.stdout)
    assert completed.returncode == 0, completed.stderr
    assert parse_powershell_stderr(completed.stderr) == []
    assert result is not None
    assert result["ok"] is True
    assert [item["Name"] for item in result["data"]] == ["valid"]
