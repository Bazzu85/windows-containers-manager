from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from docker_manager.engine import EngineRequest, build_engine_command, parse_engine_result

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
IMAGE_ID = "sha256:" + "1" * 64
LOCAL_IMAGE_ID = "sha256:" + "2" * 64
REMOTE_DIGEST = "sha256:" + "a" * 64


def test_current_version_is_cached_and_check_returns_container_version(
    tmp_path: Path,
) -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        pytest.skip("Windows PowerShell is not installed.")

    app_directory = tmp_path / "app"
    (app_directory / "config").mkdir(parents=True)
    containers_directory = tmp_path / "containers"
    project_directory = containers_directory / "demo"
    project_directory.mkdir(parents=True)
    (project_directory / "docker-compose.yml").write_text(
        "services: {}\n",
        encoding="utf-8",
    )
    docker_directory = tmp_path / "mock-bin"
    docker_directory.mkdir()
    docker_log = tmp_path / "docker.log"
    docker = docker_directory / "docker.cmd"
    docker.write_text(
        f"""@echo off
echo %~1;%~2;%~3;%~4;%~5>>"%DOCKER_MOCK_LOG%"
if /I "%~1"=="compose" goto compose
if /I "%~1"=="inspect" goto inspect
if /I "%~1"=="image" goto image
if /I "%~1"=="buildx" goto buildx
if /I "%~1"=="info" exit /b 0
exit /b 1
:compose
if /I "%~4"=="config" (echo %DOCKER_MOCK_IMAGE%& exit /b 0)
if /I "%~4"=="ps" (echo container-id& exit /b 0)
exit /b 1
:inspect
if /I "%~2"=="container-id" (echo %DOCKER_MOCK_IMAGE%;{IMAGE_ID}& exit /b 0)
exit /b 1
:image
if /I "%~2"=="inspect" goto imageinspect
exit /b 1
:imageinspect
if /I "%~5"=="{{{{.Id}}}}" (echo {LOCAL_IMAGE_ID}& exit /b 0)
if /I "%~5"=="{{{{json .Config.Labels}}}}" if /I "%~3"=="{LOCAL_IMAGE_ID}" (echo {{"org.opencontainers.image.version":"%DOCKER_MOCK_NEW_VERSION%"}}& echo label-inspect>>"%DOCKER_MOCK_LOG%"& exit /b 0)
if /I "%~5"=="{{{{json .Config.Labels}}}}" (echo {{"org.opencontainers.image.version":"%DOCKER_MOCK_CURRENT_VERSION%"}}& echo label-inspect>>"%DOCKER_MOCK_LOG%"& exit /b 0)
if /I "%~5"=="{{{{json .RepoDigests}}}}" (echo ["demo@{REMOTE_DIGEST}"]& exit /b 0)
exit /b 1
:buildx
echo Digest: {REMOTE_DIGEST}
exit /b 0
""",
        encoding="utf-8",
    )

    environment = os.environ.copy()
    docker_executable = shutil.which("docker.exe")
    existing_paths = environment["PATH"].split(os.pathsep)
    if docker_executable:
        docker_directory_path = str(Path(docker_executable).resolve().parent).casefold()
        existing_paths = [
            path
            for path in existing_paths
            if str(Path(path).resolve()).casefold() != docker_directory_path
        ]
    environment["PATH"] = str(docker_directory) + os.pathsep + os.pathsep.join(existing_paths)
    environment["DOCKER_MOCK_LOG"] = str(docker_log)
    environment["DOCKER_MOCK_IMAGE"] = "demo:latest"
    environment["DOCKER_MOCK_CURRENT_VERSION"] = "2.4.1"
    environment["DOCKER_MOCK_NEW_VERSION"] = "2.5.0"

    def run_engine(mode: str) -> dict[str, object]:
        request = EngineRequest(
            mode=mode,
            containers_directory=containers_directory,
            app_directory=app_directory,
            project_directory=project_directory,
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
            env=environment,
        )
        assert completed.returncode == 0, completed.stderr
        result = parse_engine_result(completed.stdout)
        assert result is not None and result["ok"] is True
        return result

    first_current = run_engine("Current")
    cache_path = app_directory / "config" / "version-cache.json"
    assert first_current["data"]["CurrentVersion"] == "2.4.1"
    assert json.loads(cache_path.read_text(encoding="utf-8")) == {IMAGE_ID: "2.4.1"}

    docker_log.unlink()
    second_current = run_engine("Current")
    assert second_current["data"]["CurrentVersion"] == "2.4.1"
    assert "label-inspect" not in docker_log.read_text(encoding="utf-8")

    check_result = run_engine("Check")
    assert check_result["data"]["CurrentVersion"] == "2.4.1"
    assert check_result["data"]["NewVersion"] == "2.5.0"
    assert check_result["data"]["Status"] == "Aggiornamento disponibile"
    assert check_result["data"]["VersionChanges"] == [
        {"CurrentVersion": "2.4.1", "NewVersion": "2.5.0"}
    ]

    environment["DOCKER_MOCK_CURRENT_VERSION"] = "0.25.212-ls123"
    environment["DOCKER_MOCK_NEW_VERSION"] = "0.25.212-ls124"
    cache_path.unlink()
    ls_build_result = run_engine("Check")
    assert ls_build_result["data"]["VersionChanges"] == [
        {
            "CurrentVersion": "0.25.212-ls123",
            "NewVersion": "0.25.212-ls124",
        }
    ]
