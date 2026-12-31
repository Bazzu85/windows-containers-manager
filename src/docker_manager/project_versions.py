from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ProjectVersionSnapshot:
    status: str
    current_version: str
    new_version: str
    release_types: tuple[str, ...]
    compose_modified_ns: int


class ProjectVersionCache:
    def __init__(self, cache_file: Path) -> None:
        self.cache_file = cache_file
        self._projects: dict[str, ProjectVersionSnapshot] = {}

    def load(self) -> None:
        if not self.cache_file.exists():
            return
        try:
            raw: Any = json.loads(self.cache_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"Cannot read project version cache: {error}") from error
        if not isinstance(raw, dict) or not isinstance(raw.get("projects"), dict):
            raise ValueError("Project version cache must contain a projects object.")

        projects: dict[str, ProjectVersionSnapshot] = {}
        for directory, value in raw["projects"].items():
            if (
                not isinstance(directory, str)
                or not isinstance(value, dict)
                or not isinstance(value.get("status"), str)
                or not isinstance(value.get("current_version"), str)
                or not isinstance(value.get("new_version"), str)
                or not isinstance(value.get("release_types", []), list)
                or any(
                    not isinstance(release_type, str)
                    for release_type in value.get("release_types", [])
                )
                or not isinstance(value.get("compose_modified_ns"), int)
                or isinstance(value.get("compose_modified_ns"), bool)
            ):
                raise ValueError("Project version cache contains an invalid entry.")
            projects[directory] = ProjectVersionSnapshot(
                status=value["status"],
                current_version=value["current_version"],
                new_version=value["new_version"],
                release_types=tuple(value.get("release_types", [])),
                compose_modified_ns=value["compose_modified_ns"],
            )
        self._projects = projects

    def get(
        self,
        project_directory: Path,
        compose_file: Path,
    ) -> ProjectVersionSnapshot | None:
        project_key = self._project_key(project_directory)
        snapshot = self._projects.get(project_key)
        if snapshot is None:
            return None
        try:
            modified_ns = compose_file.stat().st_mtime_ns
        except OSError:
            return None
        if snapshot.compose_modified_ns != modified_ns or snapshot.current_version == "N/A":
            return None
        return snapshot

    def save(
        self,
        project_directory: Path,
        compose_file: Path,
        status: str,
        current_version: str,
        new_version: str,
        release_types: tuple[str, ...] = (),
    ) -> None:
        if not all(isinstance(value, str) for value in (status, current_version, new_version)):
            raise ValueError("Project version cache values must be strings.")
        if not isinstance(release_types, tuple) or any(
            not isinstance(release_type, str) for release_type in release_types
        ):
            raise ValueError("Project release types must be a tuple of strings.")
        modified_ns = compose_file.stat().st_mtime_ns
        projects = dict(self._projects)
        projects[self._project_key(project_directory)] = ProjectVersionSnapshot(
            status=status,
            current_version=current_version,
            new_version=new_version,
            release_types=release_types,
            compose_modified_ns=modified_ns,
        )
        payload = {
            "projects": {
                directory: {
                    "status": snapshot.status,
                    "current_version": snapshot.current_version,
                    "new_version": snapshot.new_version,
                    "release_types": list(snapshot.release_types),
                    "compose_modified_ns": snapshot.compose_modified_ns,
                }
                for directory, snapshot in projects.items()
            }
        }

        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        file_descriptor, temporary_name = tempfile.mkstemp(
            dir=self.cache_file.parent,
            prefix="project_versions_",
            suffix=".tmp",
        )
        try:
            with os.fdopen(file_descriptor, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, indent=2, ensure_ascii=False)
                stream.write("\n")
            Path(temporary_name).replace(self.cache_file)
        except Exception:
            Path(temporary_name).unlink(missing_ok=True)
            raise
        self._projects = projects

    @staticmethod
    def _project_key(project_directory: Path) -> str:
        return os.path.normcase(str(project_directory.resolve()))
