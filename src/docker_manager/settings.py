from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SUPPORTED_LANGUAGES = {"it", "en"}
SUPPORTED_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


@dataclass(frozen=True)
class Settings:
    containers_directory: str
    language: str | None = None
    log_level: str = "INFO"
    excluded_directories: tuple[str, ...] = ()
    disabled_update_checks: tuple[str, ...] = ()


class SettingsStore:
    def __init__(self, settings_file: Path, app_directory: Path) -> None:
        self.settings_file = settings_file
        self.app_directory = app_directory.resolve()

    def load(self) -> Settings:
        if not self.settings_file.exists():
            return Settings(containers_directory=str(self.app_directory))

        try:
            raw: Any = json.loads(self.settings_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"Cannot read settings file: {error}") from error

        if not isinstance(raw, dict):
            raise ValueError("Settings file must contain a JSON object.")

        containers_directory = raw.get("containers_directory", str(self.app_directory))
        language = raw.get("language")
        log_level = raw.get("log_level", "INFO")
        excluded_directories = raw.get("excluded_directories", [])
        disabled_update_checks = raw.get("disabled_update_checks", [])
        if not isinstance(containers_directory, str) or not containers_directory.strip():
            raise ValueError("The containers_directory setting must be a non-empty path.")
        if not isinstance(excluded_directories, list) or any(
            not isinstance(directory, str) or not directory.strip()
            for directory in excluded_directories
        ):
            raise ValueError(
                "The excluded_directories setting must be a list of non-empty paths."
            )
        if not isinstance(disabled_update_checks, list) or any(
            not isinstance(directory, str) or not directory.strip()
            for directory in disabled_update_checks
        ):
            raise ValueError(
                "The disabled_update_checks setting must be a list of non-empty paths."
            )
        if language is not None and (
            not isinstance(language, str) or language not in SUPPORTED_LANGUAGES
        ):
            raise ValueError("The language setting must be 'it', 'en', or null.")
        if not isinstance(log_level, str) or log_level not in SUPPORTED_LOG_LEVELS:
            raise ValueError("The log_level setting is not supported.")

        return Settings(
            containers_directory=str(
                Path(containers_directory).expanduser().resolve()
            ),
            language=language,
            log_level=log_level,
            excluded_directories=tuple(
                str(Path(directory).expanduser().resolve())
                for directory in excluded_directories
            ),
            disabled_update_checks=tuple(
                str(Path(directory).expanduser().resolve())
                for directory in disabled_update_checks
            ),
        )

    def save(self, settings: Settings) -> None:
        if (
            not isinstance(settings.containers_directory, str)
            or not settings.containers_directory.strip()
        ):
            raise ValueError("The containers_directory setting must be a non-empty path.")
        if settings.language is not None and (
            not isinstance(settings.language, str)
            or settings.language not in SUPPORTED_LANGUAGES
        ):
            raise ValueError("The language setting must be 'it', 'en', or null.")
        if not isinstance(settings.log_level, str) or settings.log_level not in SUPPORTED_LOG_LEVELS:
            raise ValueError("The log_level setting is not supported.")
        if any(
            not isinstance(directory, str) or not directory.strip()
            for directory in settings.excluded_directories
        ):
            raise ValueError("Excluded directories must be non-empty paths.")
        if any(
            not isinstance(directory, str) or not directory.strip()
            for directory in settings.disabled_update_checks
        ):
            raise ValueError("Disabled update-check directories must be non-empty paths.")

        containers_directory = Path(settings.containers_directory).expanduser().resolve()
        if not containers_directory.is_dir():
            raise ValueError(f"Containers directory does not exist: {containers_directory}")

        self.settings_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "containers_directory": str(containers_directory),
            "language": settings.language,
            "log_level": settings.log_level,
            "excluded_directories": [
                str(Path(directory).expanduser().resolve())
                for directory in settings.excluded_directories
            ],
            "disabled_update_checks": [
                str(Path(directory).expanduser().resolve())
                for directory in settings.disabled_update_checks
            ],
        }
        file_descriptor, temporary_name = tempfile.mkstemp(
            dir=self.settings_file.parent,
            prefix="settings_",
            suffix=".tmp",
        )
        try:
            with os.fdopen(file_descriptor, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, indent=2, ensure_ascii=False)
                stream.write("\n")
            Path(temporary_name).replace(self.settings_file)
        except Exception:
            Path(temporary_name).unlink(missing_ok=True)
            raise
