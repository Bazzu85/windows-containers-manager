from __future__ import annotations

import base64
import json
import shutil
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

RESULT_MARKER = "DOCKER_MANAGER_RESULT="


@dataclass(frozen=True)
class EngineRequest:
    mode: str
    containers_directory: Path
    app_directory: Path
    project_directory: Path | None = None
    excluded_directories: tuple[Path, ...] = ()
    backup_retention_mode: str = "days"
    backup_retention_value: int = 30


def find_powershell() -> str:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise FileNotFoundError("Windows PowerShell was not found on PATH.")
    return powershell


def build_engine_command(
    powershell: str,
    script_path: Path,
    request: EngineRequest,
) -> list[str]:
    if not script_path.is_file():
        raise FileNotFoundError(f"PowerShell engine script not found: {script_path}")
    if request.mode not in {
        "Scan",
        "Current",
        "Check",
        "Backup",
        "Up",
        "Detached",
        "Stop",
        "Update",
    }:
        raise ValueError(f"Unsupported engine mode: {request.mode}")
    if request.backup_retention_mode not in {"count", "days"}:
        raise ValueError("Unsupported backup retention mode.")
    if (
        not isinstance(request.backup_retention_value, int)
        or isinstance(request.backup_retention_value, bool)
        or not 1 <= request.backup_retention_value <= 36500
    ):
        raise ValueError("Backup retention value must be between 1 and 36500.")

    arguments = [
        "-Mode",
        request.mode,
        "-AppDirectory",
        str(request.app_directory.resolve()),
        "-ContainersDirectory",
        str(request.containers_directory.resolve()),
        "-BackupRetentionMode",
        "Count" if request.backup_retention_mode == "count" else "Days",
        "-BackupRetentionValue",
        str(request.backup_retention_value),
    ]
    if request.project_directory is not None:
        arguments.extend(["-ProjectDirectory", str(request.project_directory.resolve())])

    invocation = "& " + _ps_quote(str(script_path.resolve()))
    for index in range(0, len(arguments), 2):
        invocation += f" {arguments[index]} {_ps_quote(arguments[index + 1])}"
    if request.excluded_directories:
        excluded_paths = ", ".join(
            _ps_quote(str(path.expanduser().resolve()))
            for path in request.excluded_directories
        )
        invocation += f" -ExcludedDirectories @({excluded_paths})"
    command = (
        "$ProgressPreference = 'SilentlyContinue'; "
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        + invocation
    )
    encoded_command = base64.b64encode(command.encode("utf-16le")).decode("ascii")
    return [
        powershell,
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-EncodedCommand",
        encoded_command,
    ]


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def parse_engine_result(output: str) -> dict[str, object] | None:
    for line in reversed(output.splitlines()):
        if line.startswith(RESULT_MARKER):
            payload = line[len(RESULT_MARKER) :]
            result = json.loads(payload)
            if not isinstance(result, dict):
                raise ValueError("The PowerShell engine returned an invalid result.")
            return result
    return None


def parse_powershell_stderr(output: str) -> list[str]:
    marker = "#< CLIXML"
    if marker not in output:
        return [line.strip() for line in output.splitlines() if line.strip()]

    xml_output = output[output.index(marker) + len(marker) :].strip()
    try:
        root = ElementTree.fromstring(xml_output)
    except ElementTree.ParseError:
        return [output.strip()]

    messages = []
    for element in root.iter():
        if (
            element.tag.rsplit("}", maxsplit=1)[-1] == "S"
            and element.attrib.get("S") in {"Error", "Warning"}
            and element.text
        ):
            messages.append(element.text.strip())
    return messages
