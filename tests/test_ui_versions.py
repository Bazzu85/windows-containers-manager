from __future__ import annotations

import logging
import os
from collections import deque
from dataclasses import replace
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
from docker_manager.settings import Settings
from docker_manager.ui import (
    DockerManagerWindow,
    EngineJob,
    Project,
    ProjectCard,
    SettingsDialog,
)


def test_settings_dialog_returns_selected_backup_retention(tmp_path: Path) -> None:
    application = QApplication.instance() or QApplication([])
    dialog = SettingsDialog(Settings(str(tmp_path)), "en")
    dialog.backup_retention_combo.setCurrentIndex(
        dialog.backup_retention_combo.findData("count")
    )
    dialog.backup_retention_value.setValue(7)

    settings = dialog.get_settings()

    assert settings.backup_retention_mode == "count"
    assert settings.backup_retention_value == 7
    dialog.close()
    application.quit()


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
                "VersionChanges": [],
            }
        },
        None,
    )

    assert project.current_version == "2.0.0"
    assert project.new_version == "2.0.0"
    assert project.update_types == ()
    assert project.status == "Nessun aggiornamento"
    window.close()
    application.quit()


def test_project_card_shows_a_chip_for_each_update_type(tmp_path: Path) -> None:
    application = QApplication.instance() or QApplication([])
    project = Project(
        "demo",
        tmp_path,
        tmp_path / "docker-compose.yml",
        update_types=("ls_build", "patch"),
    )
    callbacks = {
        action: Mock()
        for action in (
            "check",
            "start",
            "start_detached",
            "stop",
            "backup",
            "update",
        )
    }
    card = ProjectCard(project, "it", callbacks, Mock())

    assert [label.text() for label in card.update_type_labels] == [
        "Build LS",
        "Patch",
    ]
    assert [label.property("updateType") for label in card.update_type_labels] == [
        "ls_build",
        "patch",
    ]
    card.close()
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
    window.settings = Settings(str(tmp_path))
    window.paths = SimpleNamespace(config_directory=tmp_path)
    window.project_version_cache = cache
    window.project_container = QWidget()
    window.project_layout = QVBoxLayout(window.project_container)
    window.update_type_filter_container = QWidget()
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
    assert project.update_types == ()
    window._enqueue.assert_not_called()
    window.close()
    application.quit()


def test_disabled_project_skips_startup_version_checks(tmp_path: Path) -> None:
    application = QApplication.instance() or QApplication([])
    project_directory = tmp_path / "demo"
    project_directory.mkdir()
    compose_file = project_directory / "docker-compose.yml"
    compose_file.write_text("services: {}\n", encoding="utf-8")

    window = DockerManagerWindow.__new__(DockerManagerWindow)
    QMainWindow.__init__(window)
    window.projects = {}
    window.cards = {}
    window.project_filter = "all"
    window.language = "it"
    window.settings = Settings(
        str(tmp_path),
        disabled_update_checks=(str(project_directory),),
    )
    window.paths = SimpleNamespace(config_directory=tmp_path)
    window.project_version_cache = ProjectVersionCache(
        tmp_path / "project-version-cache.json"
    )
    window._render_projects = Mock()
    window._append_log = Mock()
    window._enqueue = Mock()
    window._pump_queue = Mock()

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
    assert project.update_checks_disabled
    assert project.status == "Verifica aggiornamenti disabilitata"
    window._enqueue.assert_not_called()
    window.close()
    application.quit()


def test_disabling_project_checks_persists_and_invalidates_cached_status(
    tmp_path: Path,
) -> None:
    project_directory = tmp_path / "demo"
    project_directory.mkdir()
    project = Project(
        name="demo",
        directory=project_directory,
        compose_file=project_directory / "docker-compose.yml",
        status="Aggiornamento disponibile",
        current_version="1.0",
        new_version="2.0",
    )
    original_settings = Settings(str(tmp_path))
    settings_store = Mock()
    window = SimpleNamespace(
        settings=original_settings,
        settings_store=settings_store,
        _show_error=Mock(),
        _refresh_card=Mock(),
        _persist_project_version=Mock(),
    )

    DockerManagerWindow._set_project_update_checks_disabled(window, project, True)

    saved_settings = settings_store.save.call_args.args[0]
    assert saved_settings == replace(
        original_settings,
        disabled_update_checks=(str(project_directory.resolve()),),
    )
    assert project.update_checks_disabled
    assert project.current_version == "N/A"
    assert project.new_version == "N/A"
    assert project.status == "Verifica aggiornamenti disabilitata"
    window._persist_project_version.assert_called_once_with(project)
    window._show_error.assert_not_called()


def test_disabled_project_is_excluded_from_manual_and_bulk_checks(
    tmp_path: Path,
) -> None:
    disabled_project = Project(
        "disabled",
        tmp_path / "disabled",
        tmp_path / "disabled" / "docker-compose.yml",
        update_checks_disabled=True,
    )
    enabled_project = Project(
        "enabled",
        tmp_path / "enabled",
        tmp_path / "enabled" / "docker-compose.yml",
    )
    window = SimpleNamespace(
        _refresh_card=Mock(),
        _enqueue=Mock(),
        _append_log=Mock(),
        _tr=lambda key: key,
    )

    DockerManagerWindow._check_project(window, disabled_project)
    DockerManagerWindow._check_projects(
        window,
        (disabled_project, enabled_project),
        None,
    )

    assert window._enqueue.call_count == 1
    job = window._enqueue.call_args.args[0]
    assert isinstance(job, EngineJob)
    assert job.mode == "Check"
    assert job.project is enabled_project


def test_queued_update_check_is_skipped_if_disabled_before_start(
    tmp_path: Path,
) -> None:
    project = Project(
        "demo",
        tmp_path / "demo",
        tmp_path / "demo" / "docker-compose.yml",
        status="Verifica aggiornamenti disabilitata",
        update_checks_disabled=True,
    )
    completed = Mock()

    DockerManagerWindow._start_job(
        SimpleNamespace(),
        EngineJob("Check", project, completed),
    )
    DockerManagerWindow._on_check_complete(
        SimpleNamespace(),
        project,
        {"data": {"Status": "Aggiornamento disponibile"}},
        None,
    )

    completed.assert_called_once_with(None, None)
    assert project.status == "Verifica aggiornamenti disabilitata"


def test_filter_chips_show_only_matching_statuses() -> None:
    projects = {
        "update": Project(
            "update",
            Path("update"),
            Path("update.yml"),
            "Update available",
            update_types=("patch",),
        ),
        "current": Project("current", Path("current"), Path("current.yml"), "Up to date"),
    }
    cards = {key: Mock() for key in projects}
    empty_state = Mock()
    window = SimpleNamespace(
        project_filter="updates",
        projects=projects,
        cards=cards,
        filtered_empty_label=empty_state,
        update_type_filter="all",
        update_type_filter_container=Mock(),
    )

    DockerManagerWindow._apply_project_filter(window)

    cards["update"].setVisible.assert_called_once_with(True)
    cards["current"].setVisible.assert_called_once_with(False)
    empty_state.setVisible.assert_called_once_with(False)
    window.update_type_filter_container.setVisible.assert_called_once_with(True)


def test_update_type_filter_shows_only_projects_with_matching_changes() -> None:
    projects = {
        "patch": Project(
            "patch",
            Path("patch"),
            Path("patch.yml"),
            "Update available",
            update_types=("patch",),
        ),
        "major": Project(
            "major",
            Path("major"),
            Path("major.yml"),
            "Update available",
            update_types=("major",),
        ),
        "current": Project(
            "current",
            Path("current"),
            Path("current.yml"),
            "Up to date",
            update_types=("patch",),
        ),
    }
    cards = {key: Mock() for key in projects}
    window = SimpleNamespace(
        project_filter="updates",
        update_type_filter="major",
        projects=projects,
        cards=cards,
        filtered_empty_label=Mock(),
        update_type_filter_container=Mock(),
    )

    DockerManagerWindow._apply_project_filter(window)

    cards["patch"].setVisible.assert_called_once_with(False)
    cards["major"].setVisible.assert_called_once_with(True)
    cards["current"].setVisible.assert_called_once_with(False)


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
