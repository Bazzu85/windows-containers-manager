from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppPaths:
    app_directory: Path
    config_directory: Path
    logs_directory: Path
    backups_directory: Path
    settings_file: Path
    log_file: Path
    engine_script: Path
    icon_file: Path


def resolve_app_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resolve_app_paths(app_directory: Path | None = None) -> AppPaths:
    app_dir = (app_directory or resolve_app_directory()).resolve()
    bundle_directory = Path(getattr(sys, "_MEIPASS", app_dir))
    engine_script = bundle_directory / "docker-manager.ps1"
    if not engine_script.is_file():
        engine_script = app_dir / "docker-manager.ps1"
    icon_file = bundle_directory / "assets" / "docker-manager.ico"
    if not icon_file.is_file():
        icon_file = app_dir / "assets" / "docker-manager.ico"

    return AppPaths(
        app_directory=app_dir,
        config_directory=app_dir / "config",
        logs_directory=app_dir / "logs",
        backups_directory=app_dir / "Backups",
        settings_file=app_dir / "config" / "settings.json",
        log_file=app_dir / "logs" / "docker-manager.log",
        engine_script=engine_script,
        icon_file=icon_file,
    )


def ensure_app_directories(paths: AppPaths) -> None:
    for directory in (
        paths.config_directory,
        paths.logs_directory,
        paths.backups_directory,
    ):
        directory.mkdir(parents=True, exist_ok=True)


def resolve_containers_directory(
    configured_directory: str | None,
    app_directory: Path,
) -> Path:
    candidate = Path(configured_directory).expanduser() if configured_directory else app_directory
    candidate = candidate.resolve()
    if not candidate.is_dir():
        raise ValueError(f"Containers directory does not exist: {candidate}")
    return candidate
