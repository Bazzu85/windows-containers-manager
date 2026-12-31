import base64
import json
from pathlib import Path

import pytest

from docker_manager.engine import (
    RESULT_MARKER,
    EngineRequest,
    build_engine_command,
    parse_engine_result,
    parse_powershell_stderr,
)


def test_build_engine_command_encodes_paths_safely(tmp_path: Path) -> None:
    script = tmp_path / "engine's script.ps1"
    script.write_text("", encoding="utf-8")
    project = tmp_path / "project's files"
    project.mkdir()
    excluded_directory = tmp_path / "excluded's folder"
    request = EngineRequest(
        "Check",
        tmp_path,
        tmp_path,
        project,
        excluded_directories=(excluded_directory,),
        backup_retention_mode="count",
        backup_retention_value=7,
    )

    command = build_engine_command("powershell.exe", script, request)
    encoded = command[command.index("-EncodedCommand") + 1]
    decoded = base64.b64decode(encoded).decode("utf-16le")

    assert command[0] == "powershell.exe"
    assert "engine''s script.ps1" in decoded
    assert "project''s files" in decoded
    assert "excluded''s folder" in decoded
    assert "-ExcludedDirectories @(" in decoded
    assert "-BackupRetentionMode 'Count'" in decoded
    assert "-BackupRetentionValue '7'" in decoded
    assert "-Mode 'Check'" in decoded
    assert "$ProgressPreference = 'SilentlyContinue'" in decoded


def test_build_engine_command_rejects_invalid_backup_retention() -> None:
    with pytest.raises(ValueError, match="retention mode"):
        build_engine_command(
            "powershell.exe",
            Path(__file__).resolve().parents[1] / "docker-manager.ps1",
            EngineRequest(
                "Scan",
                Path("."),
                Path("."),
                backup_retention_mode="weeks",
            ),
        )


def test_parse_engine_result_reads_marker_json() -> None:
    payload = {"ok": True, "data": {"Status": "Up to date"}}

    result = parse_engine_result(f"ordinary output\n{RESULT_MARKER}{json.dumps(payload)}\n")

    assert result == payload


def test_parse_engine_result_returns_none_without_marker() -> None:
    assert parse_engine_result("ordinary output") is None


def test_stop_operation_is_available_to_the_gui_engine() -> None:
    script = Path(__file__).resolve().parents[1] / "docker-manager.ps1"
    request = EngineRequest("Stop", script.parent, script.parent, script.parent)

    command = build_engine_command("powershell.exe", script, request)
    encoded = command[command.index("-EncodedCommand") + 1]
    decoded = base64.b64decode(encoded).decode("utf-16le")

    assert "-Mode 'Stop'" in decoded


def test_parse_powershell_progress_clixml_is_not_reported_as_an_error() -> None:
    output = """#< CLIXML
<Objs xmlns="http://schemas.microsoft.com/powershell/2004/04">
  <Obj S="progress"><MS><PR><AV>Preparing modules.</AV></PR></MS></Obj>
</Objs>"""

    assert parse_powershell_stderr(output) == []


def test_parse_powershell_error_clixml_extracts_message() -> None:
    output = """#< CLIXML
<Objs xmlns="http://schemas.microsoft.com/powershell/2004/04">
  <S S="Error">Docker command failed.</S>
</Objs>"""

    assert parse_powershell_stderr(output) == ["Docker command failed."]
