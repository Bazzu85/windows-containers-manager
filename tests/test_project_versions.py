from __future__ import annotations

import json
import os
from pathlib import Path

from docker_manager.project_versions import ProjectVersionCache


def test_project_version_cache_round_trip_and_compose_invalidation(
    tmp_path: Path,
) -> None:
    project_directory = tmp_path / "demo"
    project_directory.mkdir()
    compose_file = project_directory / "docker-compose.yml"
    compose_file.write_text("services: {}\n", encoding="utf-8")
    cache_file = tmp_path / "config" / "project-version-cache.json"
    cache = ProjectVersionCache(cache_file)

    cache.save(
        project_directory,
        compose_file,
        "Aggiornamento disponibile",
        "1.0.0",
        "2.0.0",
        ("stable", "nightly"),
    )
    loaded_cache = ProjectVersionCache(cache_file)
    loaded_cache.load()

    snapshot = loaded_cache.get(project_directory, compose_file)
    assert snapshot is not None
    assert snapshot.current_version == "1.0.0"
    assert snapshot.new_version == "2.0.0"
    assert snapshot.release_types == ("stable", "nightly")

    modified_ns = compose_file.stat().st_mtime_ns + 5_000_000_000
    os.utime(compose_file, ns=(modified_ns, modified_ns))
    assert loaded_cache.get(project_directory, compose_file) is None
    loaded_cache.save(project_directory, compose_file, "Non verificabile", "N/A", "N/A")
    assert loaded_cache.get(project_directory, compose_file) is None


def test_project_version_cache_reads_entries_without_release_types(
    tmp_path: Path,
) -> None:
    project_directory = tmp_path / "demo"
    project_directory.mkdir()
    compose_file = project_directory / "docker-compose.yml"
    compose_file.write_text("services: {}\n", encoding="utf-8")
    cache_file = tmp_path / "project-version-cache.json"
    cache_file.write_text(
        json.dumps(
            {
                "projects": {
                    os.path.normcase(str(project_directory.resolve())): {
                        "status": "Up to date",
                        "current_version": "1.0",
                        "new_version": "1.0",
                        "compose_modified_ns": compose_file.stat().st_mtime_ns,
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    cache = ProjectVersionCache(cache_file)
    cache.load()

    snapshot = cache.get(project_directory, compose_file)
    assert snapshot is not None
    assert snapshot.release_types == ()
