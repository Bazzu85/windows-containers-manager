from __future__ import annotations

import logging
import os
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from docker_manager.project_versions import ProjectVersionCache
from docker_manager.ui import DockerManagerWindow, Project


def test_update_check_refreshes_current_container_version(tmp_path: Path) -> None:
    application = QApplication.instance() or QApplication([])
    window = DockerManagerWindow.__new__(DockerManagerWindow)
    QMainWindow.__init__(window)
    window.paths = SimpleNamespace(config_directory=tmp_path)
    window.logger = logging.getLogger("docker_manager.test")
    window.log_view = QPlainTextEdit()
    window.cards = {}
    window.project_version_cache = ProjectVersionCache(
        tmp_path / "project-version-cache.json"
    )
    project = Project(
        name="demo",
        directory=tmp_path,
        compose_file=tmp_path / "docker-compose.yml",
        current_version="1.0.0",
    )

    DockerManagerWindow._on_check_complete(
        window,
        project,
        {
            "data": {
                "Status": "Nessun aggiornamento",
                "CurrentVersion": "2.0.0",
                "NewVersion": "2.0.0",
            }
        },
        None,
    )

    assert project.current_version == "2.0.0"
    assert project.new_version == "2.0.0"
    assert project.status == "Nessun aggiornamento"
    window.close()
    application.quit()


def test_cached_scan_does_not_enqueue_startup_version_checks(tmp_path: Path) -> None:
    application = QApplication.instance() or QApplication([])
    project_directory = tmp_path / "demo"
    project_directory.mkdir()
    compose_file = project_directory / "docker-compose.yml"
    compose_file.write_text("services: {}\n", encoding="utf-8")
    cache = ProjectVersionCache(tmp_path / "project-version-cache.json")
    cache.save(project_directory, compose_file, "Aggiornamento disponibile", "1.0", "2.0")

    window = DockerManagerWindow.__new__(DockerManagerWindow)
    QMainWindow.__init__(window)
    window.projects = {}
    window.cards = {}
    window.project_filter = "all"
    window.language = "it"
    window.paths = SimpleNamespace(config_directory=tmp_path)
    window.project_version_cache = cache
    window.project_container = QWidget()
    window.project_layout = QVBoxLayout(window.project_container)
    window.logger = logging.getLogger("docker_manager.test")
    window.log_view = QPlainTextEdit()
    window.job_queue = deque()
    window.active_jobs = {}
    window._enqueue = Mock()

    DockerManagerWindow._on_scan_complete(
        window,
        {
            "data": [
                {
                    "Name": "demo",
                    "Directory": str(project_directory),
                    "ComposeFile": str(compose_file),
                }
            ]
        },
        None,
    )

    project = window.projects[str(project_directory.resolve())]
    assert project.current_version == "1.0"
    assert project.new_version == "2.0"
    assert project.status == "Aggiornamento disponibile"
    window._enqueue.assert_not_called()
    window.close()
    application.quit()


def test_filter_chips_show_only_matching_statuses() -> None:
    projects = {
        "update": Project("update", Path("update"), Path("update.yml"), "Update available"),
        "current": Project("current", Path("current"), Path("current.yml"), "Up to date"),
    }
    cards = {key: Mock() for key in projects}
    empty_state = Mock()
    window = SimpleNamespace(
        project_filter="updates",
        projects=projects,
        cards=cards,
        filtered_empty_label=empty_state,
    )

    DockerManagerWindow._apply_project_filter(window)

    cards["update"].setVisible.assert_called_once_with(True)
    cards["current"].setVisible.assert_called_once_with(False)
    empty_state.setVisible.assert_called_once_with(False)


def test_manual_backup_displays_the_created_path(
    tmp_path: Path,
    monkeypatch,
) -> None:
    backup_path = tmp_path / "Backups" / "backup_demo_20261231_120000.zip"
    window = SimpleNamespace(
        _append_log=Mock(),
        _show_error=Mock(),
        _tr=lambda key, **values: (
            f"Backup created: {values['path']}"
            if key == "backup_created"
            else "Backup created"
        ),
    )
    information = Mock()
    monkeypatch.setattr(QMessageBox, "information", information)

    DockerManagerWindow._on_manual_backup_complete(
        window,
        Project("demo", tmp_path, tmp_path / "docker-compose.yml"),
        {"data": {"BackupPath": str(backup_path)}},
        None,
    )

    information.assert_called_once()
    assert str(backup_path) in information.call_args.args[2]
    window._show_error.assert_not_called()


def test_window_geometry_is_saved_and_restored(tmp_path: Path) -> None:
    application = QApplication.instance() or QApplication([])
    paths = SimpleNamespace(config_directory=tmp_path)
    original = DockerManagerWindow.__new__(DockerManagerWindow)
    QMainWindow.__init__(original)
    original.paths = paths
    original.logger = logging.getLogger("docker_manager.test")
    original.resize(760, 560)
    original.move(75, 90)
    original.closeEvent(QCloseEvent())

    restored = DockerManagerWindow.__new__(DockerManagerWindow)
    QMainWindow.__init__(restored)
    restored.paths = paths
    restored.logger = logging.getLogger("docker_manager.test")
    DockerManagerWindow._restore_window_geometry(restored)

    assert (restored.width(), restored.height()) == (760, 560)
    restored.close()
    application.quit()
