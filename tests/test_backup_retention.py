from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
RETENTION_HARNESS = r"""
param(
    [string]$EngineScript,
    [string]$AppDirectory,
    [string]$RetentionMode,
    [int]$RetentionValue,
    [string]$NewBackupPath
)
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $EngineScript,
    [ref]$tokens,
    [ref]$parseErrors
)
if ($parseErrors.Count -gt 0) {
    throw $parseErrors[0].Message
}
$functionAst = $ast.Find({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -eq 'Invoke-BackupRetention'
}, $true)
if ($null -eq $functionAst) {
    throw 'Invoke-BackupRetention was not found.'
}
Invoke-Expression $functionAst.Extent.Text
$script:AppDirectory = $AppDirectory
$script:BackupRetentionMode = $RetentionMode
$script:BackupRetentionValue = $RetentionValue
Invoke-BackupRetention -NewBackupPath $NewBackupPath
"""


def _run_retention(
    tmp_path: Path,
    mode: str,
    value: int,
    new_backup: Path,
) -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        pytest.skip("Windows PowerShell is not installed.")
    harness = tmp_path / "invoke-retention.ps1"
    harness.write_text(RETENTION_HARNESS, encoding="utf-8")
    subprocess.run(
        [
            powershell,
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(harness),
            "-EngineScript",
            str(REPOSITORY_ROOT / "docker-manager.ps1"),
            "-AppDirectory",
            str(tmp_path),
            "-RetentionMode",
            mode,
            "-RetentionValue",
            str(value),
            "-NewBackupPath",
            str(new_backup),
        ],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
        timeout=30,
    )


def _make_backup(path: Path, modified: datetime) -> None:
    path.write_text("backup", encoding="utf-8")
    timestamp = modified.timestamp()
    os.utime(path, (timestamp, timestamp))


def test_count_retention_keeps_only_the_latest_app_backups(tmp_path: Path) -> None:
    backup_directory = tmp_path / "Backups"
    backup_directory.mkdir()
    backup_paths = [
        backup_directory / f"backup_demo_202612{day:02}_120000.zip"
        for day in range(1, 5)
    ]
    for day, backup in enumerate(backup_paths):
        _make_backup(backup, datetime(2026, 12, 1) + timedelta(days=day))
    unrelated_archive = backup_directory / "backup_notes.zip"
    unrelated_archive.write_text("keep", encoding="utf-8")

    _run_retention(tmp_path, "Count", 2, backup_paths[-1])

    assert {path.name for path in backup_directory.glob("*.zip")} == {
        backup_paths[-2].name,
        backup_paths[-1].name,
        unrelated_archive.name,
    }


def test_count_retention_keeps_latest_backups_for_each_container(
    tmp_path: Path,
) -> None:
    backup_directory = tmp_path / "Backups"
    backup_directory.mkdir()
    demo_backups = [
        backup_directory / f"backup_demo_202612{day:02}_120000.zip"
        for day in range(1, 4)
    ]
    other_backups = [
        backup_directory / f"backup_other_202612{day:02}_120000.zip"
        for day in range(1, 3)
    ]
    all_backups = demo_backups + other_backups
    for day, backup in enumerate(all_backups):
        _make_backup(backup, datetime(2026, 12, 1) + timedelta(days=day))

    _run_retention(tmp_path, "Count", 2, demo_backups[-1])

    assert {path.name for path in backup_directory.glob("*.zip")} == {
        demo_backups[-2].name,
        demo_backups[-1].name,
        *[backup.name for backup in other_backups],
    }


def test_days_retention_removes_only_backups_older_than_cutoff(
    tmp_path: Path,
) -> None:
    backup_directory = tmp_path / "Backups"
    backup_directory.mkdir()
    old_backup = backup_directory / "backup_demo_20260101_120000.zip"
    recent_backup = backup_directory / "backup_demo_20261230_120000.zip"
    new_backup = backup_directory / "backup_demo_20261231_120000.zip"
    now = datetime.now()
    _make_backup(old_backup, now - timedelta(days=31))
    _make_backup(recent_backup, now - timedelta(days=2))
    _make_backup(new_backup, now)
    unrelated_archive = backup_directory / "backup_notes.zip"
    unrelated_archive.write_text("keep", encoding="utf-8")

    _run_retention(tmp_path, "Days", 30, new_backup)

    assert not old_backup.exists()
    assert recent_backup.exists()
    assert new_backup.exists()
    assert unrelated_archive.exists()
