from __future__ import annotations

import json
import logging
import os
import shutil
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QProcess, QProcessEnvironment, QSettings, Qt
from PySide6.QtGui import QCloseEvent, QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from docker_manager.engine import (
    RESULT_MARKER,
    EngineRequest,
    build_engine_command,
    find_powershell,
    parse_powershell_stderr,
)
from docker_manager.i18n import resolve_language, translate
from docker_manager.logging_setup import configure_logging
from docker_manager.paths import AppPaths
from docker_manager.project_versions import ProjectVersionCache
from docker_manager.settings import Settings, SettingsStore
from docker_manager.version_changes import classify_version_change

LOGGER = logging.getLogger("docker_manager")
READ_ONLY_MODES = {"Scan", "Current", "Check"}
STATUS_KEYS = {
    "Nessun aggiornamento": "status_no_update",
    "Up to date": "status_no_update",
    "Aggiornamento disponibile": "status_update_available",
    "Update available": "status_update_available",
    "Non verificabile": "status_unverifiable",
    "Could not verify": "status_unverifiable",
    "Container non avviato": "status_not_running",
    "Container not running": "status_not_running",
    "Verifica aggiornamenti disabilitata": "status_updates_disabled",
    "Update checks disabled": "status_updates_disabled",
    "Non verificato": "status_unknown",
    "Not checked": "status_unknown",
    "Verifica in corso": "status_checking",
    "Checking...": "status_checking",
}
UPDATE_TYPE_KEYS = {
    "ls_build": "update_ls_build",
    "patch": "update_patch",
    "minor": "update_minor",
    "major": "update_major",
    "prerelease": "update_prerelease",
    "other": "update_other",
}


def _normalized_path_key(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).expanduser().resolve()))


@dataclass
class Project:
    name: str
    directory: Path
    compose_file: Path
    status: str = "Non verificato"
    current_version: str = "N/A"
    new_version: str = "N/A"
    update_types: tuple[str, ...] = ()
    update_checks_disabled: bool = False


@dataclass
class EngineJob:
    mode: str
    project: Project | None = None
    completed: Callable[[dict[str, object] | None, str | None], None] | None = None


class SettingsDialog(QDialog):
    def __init__(
        self,
        settings: Settings,
        language: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.language = language
        self.disabled_update_checks = settings.disabled_update_checks
        self.setWindowTitle(translate(language, "settings"))
        self.setMinimumWidth(540)

        layout = QVBoxLayout(self)
        directory_label = QLabel(translate(language, "container_directory"))
        directory_row = QHBoxLayout()
        self.directory_input = QLineEdit(settings.containers_directory)
        self.browse_button = QPushButton(translate(language, "choose_directory"))
        self.browse_button.clicked.connect(self.choose_directory)
        directory_row.addWidget(self.directory_input, 1)
        directory_row.addWidget(self.browse_button)
        layout.addWidget(directory_label)
        layout.addLayout(directory_row)

        excluded_label = QLabel(translate(language, "excluded_directories"))
        self.excluded_list = QListWidget()
        self.excluded_list.setMaximumHeight(110)
        self.excluded_list.addItems(settings.excluded_directories)
        excluded_actions = QHBoxLayout()
        add_excluded_button = QPushButton(translate(language, "add_excluded_directory"))
        add_excluded_button.clicked.connect(self.add_excluded_directory)
        remove_excluded_button = QPushButton(translate(language, "remove_excluded_directory"))
        remove_excluded_button.clicked.connect(self.remove_excluded_directory)
        excluded_actions.addWidget(add_excluded_button)
        excluded_actions.addWidget(remove_excluded_button)
        excluded_actions.addStretch(1)
        layout.addWidget(excluded_label)
        layout.addWidget(self.excluded_list)
        layout.addLayout(excluded_actions)

        language_label = QLabel(translate(language, "language"))
        self.language_combo = QComboBox()
        self.language_combo.addItem(translate(language, "system_language"), None)
        self.language_combo.addItem("Italiano", "it")
        self.language_combo.addItem("English", "en")
        index = self.language_combo.findData(settings.language)
        self.language_combo.setCurrentIndex(max(index, 0))
        layout.addWidget(language_label)
        layout.addWidget(self.language_combo)

        log_level_label = QLabel(translate(language, "log_level"))
        self.log_level_combo = QComboBox()
        for level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            self.log_level_combo.addItem(level, level)
        self.log_level_combo.setCurrentText(settings.log_level)
        layout.addWidget(log_level_label)
        layout.addWidget(self.log_level_combo)

        backup_retention_label = QLabel(translate(language, "backup_retention"))
        backup_retention_row = QHBoxLayout()
        self.backup_retention_combo = QComboBox()
        self.backup_retention_combo.addItem(
            translate(language, "backup_retention_count"), "count"
        )
        self.backup_retention_combo.addItem(
            translate(language, "backup_retention_days"), "days"
        )
        index = self.backup_retention_combo.findData(settings.backup_retention_mode)
        self.backup_retention_combo.setCurrentIndex(max(index, 0))
        self.backup_retention_value = QSpinBox()
        self.backup_retention_value.setRange(1, 36500)
        self.backup_retention_value.setValue(settings.backup_retention_value)
        backup_retention_row.addWidget(self.backup_retention_combo)
        backup_retention_row.addWidget(self.backup_retention_value)
        layout.addWidget(backup_retention_label)
        layout.addLayout(backup_retention_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(
            translate(language, "save")
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            translate(language, "cancel")
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def choose_directory(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            translate(self.language, "choose_directory"),
            self.directory_input.text(),
        )
        if selected:
            self.directory_input.setText(selected)

    def add_excluded_directory(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            translate(self.language, "add_excluded_directory"),
            self.directory_input.text(),
        )
        if not selected:
            return
        resolved = str(Path(selected).resolve())
        existing = {
            str(Path(self.excluded_list.item(index).text()).resolve()).casefold()
            for index in range(self.excluded_list.count())
        }
        if resolved.casefold() not in existing:
            self.excluded_list.addItem(resolved)

    def remove_excluded_directory(self) -> None:
        row = self.excluded_list.currentRow()
        if row >= 0:
            self.excluded_list.takeItem(row)

    def get_settings(self) -> Settings:
        directory = self.directory_input.text().strip()
        if not directory:
            raise ValueError("The containers directory cannot be empty.")
        return Settings(
            containers_directory=str(Path(directory).resolve()),
            language=self.language_combo.currentData(),
            log_level=self.log_level_combo.currentData(),
            excluded_directories=tuple(
                self.excluded_list.item(index).text()
                for index in range(self.excluded_list.count())
            ),
            disabled_update_checks=self.disabled_update_checks,
            backup_retention_mode=self.backup_retention_combo.currentData(),
            backup_retention_value=self.backup_retention_value.value(),
        )


class ProjectCard(QFrame):
    def __init__(
        self,
        project: Project,
        language: str,
        callbacks: dict[str, Callable[[Project], None]],
        on_update_checks_toggled: Callable[[Project, bool], None],
    ) -> None:
        super().__init__()
        self.project = project
        self.language = language
        self.callbacks = callbacks
        self.on_update_checks_toggled = on_update_checks_toggled
        self.setObjectName("projectCard")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(7)
        heading = QHBoxLayout()
        self.name_label = QLabel(project.name)
        self.name_label.setObjectName("projectName")
        self.status_label = QLabel()
        self.status_label.setObjectName("statusBadge")
        heading.addWidget(self.name_label)
        heading.addStretch(1)
        heading.addWidget(self.status_label)
        layout.addLayout(heading)

        self.path_label = QLabel(str(project.directory))
        self.path_label.setObjectName("projectPath")
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.path_label)

        versions = QHBoxLayout()
        self.current_label = QLabel()
        self.new_label = QLabel()
        versions.addWidget(self.current_label)
        versions.addSpacing(20)
        versions.addWidget(self.new_label)
        versions.addStretch(1)
        layout.addLayout(versions)
        self.update_types_layout = QHBoxLayout()
        self.update_types_layout.setSpacing(6)
        self.update_type_labels: list[QLabel] = []
        layout.addLayout(self.update_types_layout)

        self.update_checks_checkbox = QCheckBox(
            translate(language, "disable_update_checks")
        )
        self.update_checks_checkbox.setChecked(project.update_checks_disabled)
        self.update_checks_checkbox.toggled.connect(
            lambda disabled: on_update_checks_toggled(project, disabled)
        )
        layout.addWidget(self.update_checks_checkbox)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self.check_button: QPushButton | None = None
        for action, key in (
            ("check", "check"),
            ("start", "start"),
            ("start_detached", "start_detached"),
            ("stop", "stop"),
            ("backup", "backup"),
            ("update", "update"),
        ):
            button = QPushButton(translate(language, key))
            button.setObjectName(
                "primaryButton" if action == "update" else "secondaryButton"
            )
            button.clicked.connect(lambda checked=False, name=action: callbacks[name](project))
            if action == "check":
                self.check_button = button
            actions.addWidget(button)
        layout.addLayout(actions)
        self.refresh()

    def refresh(self) -> None:
        status_key = STATUS_KEYS.get(self.project.status, "status_unverifiable")
        self.status_label.setText(translate(self.language, status_key))
        self.status_label.setProperty(
            "state",
            "success"
            if status_key == "status_no_update"
            else "warning"
            if status_key == "status_update_available"
            else "muted",
        )
        self.update_checks_checkbox.blockSignals(True)
        self.update_checks_checkbox.setChecked(self.project.update_checks_disabled)
        self.update_checks_checkbox.blockSignals(False)
        if self.check_button is not None:
            self.check_button.setEnabled(not self.project.update_checks_disabled)
        current = self.project.current_version
        new = self.project.new_version
        self.current_label.setText(
            f"{translate(self.language, 'current_version')}: "
            f"{'N/A' if current in ('N/A', 'Verifica in corso') else current}"
        )
        self.new_label.setText(
            f"{translate(self.language, 'new_version')}: "
            f"{'N/A' if new == 'N/A' else new}"
        )
        for label in self.update_type_labels:
            self.update_types_layout.removeWidget(label)
            label.deleteLater()
        self.update_type_labels.clear()
        for update_type in self.project.update_types:
            translation_key = UPDATE_TYPE_KEYS.get(update_type)
            if translation_key is None:
                continue
            label = QLabel(translate(self.language, translation_key))
            label.setObjectName("updateTypeChip")
            label.setProperty("updateType", update_type)
            self.update_types_layout.addWidget(label)
            self.update_type_labels.append(label)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)


class DockerManagerWindow(QMainWindow):
    def __init__(
        self,
        paths: AppPaths,
        settings: Settings,
        settings_store: SettingsStore,
        system_locale: str | None = None,
    ) -> None:
        super().__init__()
        self.paths = paths
        self.settings = settings
        self.settings_store = settings_store
        self.system_locale = system_locale
        self.language = resolve_language(settings.language, system_locale)
        self.logger = configure_logging(paths.log_file, settings.log_level)
        self.project_version_cache = ProjectVersionCache(
            paths.config_directory / "project-version-cache.json"
        )
        try:
            self.project_version_cache.load()
        except (OSError, ValueError) as error:
            self.logger.warning("Could not load project version cache: %s", error)
        self.projects: dict[str, Project] = {}
        self.cards: dict[str, ProjectCard] = {}
        self.project_filter = "all"
        self.update_type_filter = "all"
        self.filter_buttons: dict[str, QPushButton] = {}
        self.update_type_filter_buttons: dict[str, QPushButton] = {}
        self.job_queue: deque[EngineJob] = deque()
        self.active_jobs: dict[QProcess, dict[str, object]] = {}
        self.max_parallel_checks = 3
        self.max_parallel_current = 1
        self.log_view: QPlainTextEdit
        self.project_layout: QVBoxLayout
        self.project_container: QWidget
        self.directory_value: QLabel
        self.empty_label: QLabel
        self.filtered_empty_label: QLabel
        self.update_all_button: QPushButton
        self.check_all_button: QPushButton

        self.setWindowTitle(translate(self.language, "app_title"))
        self.setWindowIcon(QIcon(str(paths.icon_file)))
        self.resize(1000, 720)
        self.setMinimumSize(700, 520)
        self.setStyleSheet(self._stylesheet())
        self._build_ui()
        self._restore_window_geometry()
        self._append_log(
            logging.INFO,
            "Application started. PowerShell engine: %s",
            paths.engine_script,
        )
        self._refresh_projects()

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("centralWidget")
        self.filter_buttons = {}
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(18, 16, 18, 14)
        root_layout.setSpacing(10)

        header = QHBoxLayout()
        title_group = QVBoxLayout()
        title = QLabel(translate(self.language, "app_title"))
        title.setObjectName("appTitle")
        subtitle = QLabel(translate(self.language, "subtitle"))
        subtitle.setObjectName("subtitle")
        title_group.addWidget(title)
        title_group.addWidget(subtitle)
        header.addLayout(title_group)
        header.addStretch(1)
        settings_button = QPushButton(translate(self.language, "settings"))
        settings_button.setObjectName("secondaryButton")
        settings_button.clicked.connect(self._open_settings)
        header.addWidget(settings_button)
        root_layout.addLayout(header)

        directory_header = QHBoxLayout()
        directory_title = QLabel(translate(self.language, "container_directory"))
        directory_title.setObjectName("sectionTitle")
        self.directory_value = QLabel(self.settings.containers_directory)
        self.directory_value.setObjectName("projectPath")
        self.directory_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.directory_value.setWordWrap(True)
        refresh_button = QPushButton(translate(self.language, "refresh"))
        refresh_button.setObjectName("secondaryButton")
        refresh_button.clicked.connect(self._refresh_projects)
        directory_header.addWidget(directory_title)
        directory_header.addWidget(self.directory_value, 1)
        directory_header.addWidget(refresh_button)
        root_layout.addLayout(directory_header)

        toolbar = QHBoxLayout()
        section_title = QLabel(translate(self.language, "projects"))
        section_title.setObjectName("sectionTitle")
        toolbar.addWidget(section_title)
        toolbar.addStretch(1)
        self.check_all_button = QPushButton(translate(self.language, "check_all"))
        self.check_all_button.setObjectName("secondaryButton")
        self.check_all_button.clicked.connect(self._check_all_projects)
        self.update_all_button = QPushButton(translate(self.language, "update_all"))
        self.update_all_button.setObjectName("primaryButton")
        self.update_all_button.clicked.connect(self._update_all_projects)
        toolbar.addWidget(self.check_all_button)
        toolbar.addWidget(self.update_all_button)
        root_layout.addLayout(toolbar)

        filter_row = QHBoxLayout()
        filter_label = QLabel(self._tr("filter_projects"))
        filter_label.setObjectName("sectionTitle")
        filter_row.addWidget(filter_label)
        filter_group = QButtonGroup(self)
        filter_group.setExclusive(True)
        for name, translation_key in (
            ("all", "filter_all"),
            ("updates", "filter_updates"),
            ("not_running", "filter_not_running"),
            ("unverifiable", "filter_unverifiable"),
        ):
            button = QPushButton(self._tr(translation_key))
            button.setObjectName("filterChip")
            button.setCheckable(True)
            button.setChecked(name == self.project_filter)
            button.clicked.connect(
                lambda checked=False, selected=name: self._set_project_filter(selected)
            )
            filter_group.addButton(button)
            self.filter_buttons[name] = button
            filter_row.addWidget(button)
        filter_row.addStretch(1)
        root_layout.addLayout(filter_row)

        self.update_type_filter_container = QWidget()
        self.update_type_filter_container.setVisible(self.project_filter == "updates")
        update_type_filter_row = QHBoxLayout(self.update_type_filter_container)
        update_type_filter_row.setContentsMargins(22, 0, 0, 0)
        update_type_filter_row.setSpacing(6)
        update_type_filter_label = QLabel(self._tr("filter_update_type"))
        update_type_filter_label.setObjectName("projectPath")
        update_type_filter_row.addWidget(update_type_filter_label)
        update_type_filter_group = QButtonGroup(self)
        update_type_filter_group.setExclusive(True)
        for update_type, translation_key in (
            ("all", "filter_update_type_all"),
            ("ls_build", "update_ls_build"),
            ("patch", "update_patch"),
            ("minor", "update_minor"),
            ("major", "update_major"),
            ("prerelease", "update_prerelease"),
            ("other", "update_other"),
        ):
            button = QPushButton(self._tr(translation_key))
            button.setObjectName("filterChip")
            button.setCheckable(True)
            button.setChecked(update_type == self.update_type_filter)
            button.clicked.connect(
                lambda checked=False, selected=update_type: self._set_update_type_filter(
                    selected
                )
            )
            update_type_filter_group.addButton(button)
            self.update_type_filter_buttons[update_type] = button
            update_type_filter_row.addWidget(button)
        update_type_filter_row.addStretch(1)
        root_layout.addWidget(self.update_type_filter_container)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.project_container = QWidget()
        self.project_layout = QVBoxLayout(self.project_container)
        self.project_layout.setContentsMargins(2, 2, 8, 2)
        self.project_layout.setSpacing(8)
        self.empty_label = QLabel(translate(self.language, "empty"))
        self.empty_label.setObjectName("emptyState")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.project_layout.addWidget(self.empty_label)
        self.project_layout.addStretch(1)
        scroll.setWidget(self.project_container)
        root_layout.addWidget(scroll, 1)

        log_header = QHBoxLayout()
        log_title = QLabel(translate(self.language, "logs"))
        log_title.setObjectName("sectionTitle")
        log_header.addWidget(log_title)
        log_header.addStretch(1)
        root_layout.addLayout(log_header)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setMaximumHeight(135)
        root_layout.addWidget(self.log_view)
        self.setCentralWidget(root)

    def _stylesheet(self) -> str:
        return """
            QMainWindow { background: #111827; color: #e5e7eb; }
            QWidget { color: #e5e7eb; font-family: "Segoe UI"; }
            QWidget#centralWidget { background: #111827; }
            QLabel { background: transparent; }
            QLabel#appTitle { font-size: 25px; font-weight: 700; color: #f9fafb; }
            QLabel#subtitle, QLabel#projectPath { color: #9ca3af; font-size: 12px; }
            QLabel#sectionTitle { color: #f3f4f6; font-size: 15px; font-weight: 600; }
            QFrame#projectCard { background: #1f2937; border: 1px solid #374151; border-radius: 12px; }
            QLabel#projectName { color: #f9fafb; font-size: 16px; font-weight: 600; }
            QLabel#statusBadge { border-radius: 10px; padding: 3px 8px; font-size: 11px; font-weight: 600; }
            QLabel#statusBadge[state="success"] { color: #86efac; background: #14532d; }
            QLabel#statusBadge[state="warning"] { color: #fde68a; background: #713f12; }
            QLabel#statusBadge[state="muted"] { color: #d1d5db; background: #374151; }
            QLabel#updateTypeChip { border-radius: 9px; padding: 2px 7px; font-size: 10px; font-weight: 600; }
            QLabel#updateTypeChip[updateType="ls_build"] { color: #c4b5fd; background: #4c1d95; }
            QLabel#updateTypeChip[updateType="patch"] { color: #86efac; background: #14532d; }
            QLabel#updateTypeChip[updateType="minor"] { color: #93c5fd; background: #1e3a8a; }
            QLabel#updateTypeChip[updateType="major"] { color: #fde68a; background: #713f12; }
            QLabel#updateTypeChip[updateType="prerelease"] { color: #f9a8d4; background: #831843; }
            QLabel#updateTypeChip[updateType="other"] { color: #d1d5db; background: #374151; }
            QLabel#emptyState { color: #9ca3af; padding: 48px; }
            QPushButton { border: 0; border-radius: 8px; padding: 7px 11px; font-weight: 600; }
            QPushButton#filterChip { color: #d1d5db; background: #1f2937; border: 1px solid #374151; border-radius: 14px; padding: 5px 11px; }
            QPushButton#filterChip:hover { border-color: #60a5fa; }
            QPushButton#filterChip:checked { color: #ffffff; background: #1d4ed8; border-color: #60a5fa; }
            QPushButton#primaryButton { color: #ffffff; background: #2563eb; }
            QPushButton#primaryButton:hover { background: #1d4ed8; }
            QPushButton#secondaryButton { color: #e5e7eb; background: #374151; }
            QPushButton#secondaryButton:hover { background: #4b5563; }
            QLineEdit, QComboBox { background: #1f2937; border: 1px solid #4b5563; border-radius: 6px; padding: 8px; }
            QListWidget { background: #1f2937; border: 1px solid #4b5563; border-radius: 6px; }
            QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }
            QPlainTextEdit#logView { background: #0b1220; border: 1px solid #374151; border-radius: 8px; color: #d1d5db; font-family: Consolas; font-size: 11px; padding: 6px; }
            QDialogButtonBox QPushButton { min-width: 90px; }
        """

    def _tr(self, key: str, **values: str | int) -> str:
        return translate(self.language, key, **values)

    def _append_log(self, level: int, message: str, *args: object) -> None:
        self.logger.log(level, message, *args)
        rendered = message % args if args else message
        timestamp = datetime.now().strftime("%H:%M:%S")
        level_name = logging.getLevelName(level)
        self.log_view.appendPlainText(f"{timestamp} {level_name:<8} {rendered}")

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self.language, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            new_settings = dialog.get_settings()
            self.settings_store.save(new_settings)
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return

        language_changed = new_settings.language != self.settings.language
        self.settings = new_settings
        self.logger = configure_logging(self.paths.log_file, self.settings.log_level)
        if language_changed:
            self.language = resolve_language(new_settings.language, self.system_locale)
            self._build_ui()
            self._render_projects()
            self._append_log(logging.INFO, self._tr("language_changed"))
        else:
            self.directory_value.setText(self.settings.containers_directory)
            self._append_log(logging.INFO, self._tr("settings_saved"))
        self._refresh_projects()

    def _refresh_projects(self) -> None:
        self.directory_value.setText(self.settings.containers_directory)
        self._append_log(logging.INFO, "Scanning configured containers directory.")
        self._enqueue(EngineJob("Scan", completed=self._on_scan_complete))

    def _on_scan_complete(
        self,
        result: dict[str, object] | None,
        error: str | None,
    ) -> None:
        if error or result is None:
            self._show_error(error or self._tr("directory_error"))
            return
        data = result.get("data", [])
        if not isinstance(data, list):
            self._show_error("PowerShell engine returned an invalid project list.")
            return

        previous = self.projects
        disabled_project_keys = {
            _normalized_path_key(directory)
            for directory in self.settings.disabled_update_checks
        }
        self.projects = {}
        projects_to_load: list[Project] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            directory = Path(str(item.get("Directory", "")))
            compose_file = Path(str(item.get("ComposeFile", "")))
            project = previous.get(str(directory.resolve()))
            if project is None:
                project = Project(
                    name=str(item.get("Name", directory.name)),
                    directory=directory,
                    compose_file=compose_file,
                )
            project.update_checks_disabled = (
                _normalized_path_key(project.directory) in disabled_project_keys
            )
            if project.update_checks_disabled:
                project.status = "Verifica aggiornamenti disabilitata"
                project.current_version = "N/A"
                project.new_version = "N/A"
                project.update_types = ()
            else:
                snapshot = self.project_version_cache.get(project.directory, compose_file)
                if snapshot is None:
                    project.status = "Non verificato"
                    project.current_version = "N/A"
                    project.new_version = "N/A"
                    project.update_types = ()
                    projects_to_load.append(project)
                else:
                    project.status = snapshot.status
                    project.current_version = snapshot.current_version
                    project.new_version = snapshot.new_version
                    project.update_types = snapshot.update_types
            self.projects[str(project.directory.resolve())] = project
        self._render_projects()
        self._append_log(
            logging.INFO,
            "Project scan completed: %d project(s) found.",
            len(self.projects),
        )
        for project in projects_to_load:
            self._enqueue(
                EngineJob(
                    "Current",
                    project,
                    completed=lambda data, failure, target=project: self._on_current_complete(
                        target, data, failure
                    ),
                )
            )
        self._pump_queue()

    def _render_projects(self) -> None:
        while self.project_layout.count():
            item = self.project_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.cards.clear()
        self.empty_label = QLabel(self._tr("empty"), self.project_container)
        self.empty_label.setObjectName("emptyState")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.filtered_empty_label = QLabel(
            self._tr("no_filtered_projects"),
            self.project_container,
        )
        self.filtered_empty_label.setObjectName("emptyState")
        self.filtered_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if not self.projects:
            self.project_layout.addWidget(self.empty_label)
        else:
            for key, project in self.projects.items():
                card = ProjectCard(
                    project,
                    self.language,
                    {
                        "check": self._check_project,
                        "start": lambda item: self._run_operation(item, "Up"),
                        "start_detached": lambda item: self._run_operation(item, "Detached"),
                        "stop": lambda item: self._run_operation(item, "Stop"),
                        "backup": self._backup_project,
                        "update": self._update_project,
                    },
                    self._set_project_update_checks_disabled,
                )
                self.cards[key] = card
                self.project_layout.addWidget(card)
            self.project_layout.addWidget(self.filtered_empty_label)
        self.project_layout.addStretch(1)
        self._apply_project_filter()

    def _set_project_filter(self, selected_filter: str) -> None:
        self.project_filter = selected_filter
        if selected_filter != "updates":
            self.update_type_filter = "all"
        for update_type, button in self.update_type_filter_buttons.items():
            button.setChecked(update_type == self.update_type_filter)
        self._apply_project_filter()

    def _set_update_type_filter(self, selected_filter: str) -> None:
        self.update_type_filter = selected_filter
        self._apply_project_filter()

    def _apply_project_filter(self) -> None:
        self.update_type_filter_container.setVisible(self.project_filter == "updates")
        visible_count = 0
        for key, project in self.projects.items():
            card = self.cards.get(key)
            if card is None:
                continue
            if self.project_filter == "all":
                visible = True
            elif self.project_filter == "updates":
                visible = (
                    STATUS_KEYS.get(project.status) == "status_update_available"
                    and (
                        self.update_type_filter == "all"
                        or self.update_type_filter in project.update_types
                    )
                )
            elif self.project_filter == "not_running":
                visible = STATUS_KEYS.get(project.status) == "status_not_running"
            else:
                visible = STATUS_KEYS.get(project.status) == "status_unverifiable"
            card.setVisible(visible)
            visible_count += int(visible)
        if self.projects:
            self.filtered_empty_label.setVisible(visible_count == 0)

    def _on_current_complete(
        self,
        project: Project,
        result: dict[str, object] | None,
        error: str | None,
    ) -> None:
        if error:
            self._append_log(logging.WARNING, "%s: %s", project.name, error)
            return
        data = result.get("data") if result else None
        if isinstance(data, dict):
            project.status = str(data.get("Status", project.status))
            project.current_version = str(data.get("CurrentVersion", "N/A"))
            project.new_version = str(data.get("NewVersion", "N/A"))
            self._set_project_update_types(project, data)
            self._persist_project_version(project)
            self._refresh_card(project)

    def _set_project_update_checks_disabled(
        self,
        project: Project,
        disabled: bool,
    ) -> None:
        if project.update_checks_disabled == disabled:
            return

        disabled_directories = {
            _normalized_path_key(directory): str(
                Path(directory).expanduser().resolve()
            )
            for directory in self.settings.disabled_update_checks
        }
        project_key = _normalized_path_key(project.directory)
        if disabled:
            disabled_directories[project_key] = str(project.directory.resolve())
        else:
            disabled_directories.pop(project_key, None)
        new_settings = replace(
            self.settings,
            disabled_update_checks=tuple(
                sorted(disabled_directories.values(), key=os.path.normcase)
            ),
        )
        try:
            self.settings_store.save(new_settings)
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            self._refresh_card(project)
            return

        self.settings = new_settings
        project.update_checks_disabled = disabled
        project.status = (
            "Verifica aggiornamenti disabilitata" if disabled else "Non verificato"
        )
        project.current_version = "N/A"
        project.new_version = "N/A"
        project.update_types = ()
        self._persist_project_version(project)
        self._refresh_card(project)

    def _check_project(self, project: Project) -> None:
        if project.update_checks_disabled:
            return
        project.status = "Verifica in corso"
        self._refresh_card(project)
        self._enqueue(
            EngineJob(
                "Check",
                project,
                completed=lambda result, error: self._on_check_complete(
                    project, result, error
                ),
            )
        )
        self._append_log(logging.INFO, "Checking updates for %s.", project.name)

    def _check_all_projects(self) -> None:
        self._check_projects(tuple(self.projects.values()), None)

    def _check_projects(
        self,
        projects: tuple[Project, ...],
        completed: Callable[[], None] | None,
    ) -> None:
        projects = tuple(
            project for project in projects if not project.update_checks_disabled
        )
        if not projects:
            if completed:
                completed()
            return
        remaining = len(projects)

        def on_complete(project: Project, result: dict[str, object] | None, error: str | None) -> None:
            nonlocal remaining
            self._on_check_complete(project, result, error)
            remaining -= 1
            if remaining == 0 and completed:
                completed()

        self._append_log(logging.INFO, self._tr("scan_started"))
        for project in projects:
            project.status = "Verifica in corso"
            self._refresh_card(project)
            self._enqueue(
                EngineJob(
                    "Check",
                    project,
                    completed=lambda result, error, target=project: on_complete(
                        target, result, error
                    ),
                )
            )

    def _on_check_complete(
        self,
        project: Project,
        result: dict[str, object] | None,
        error: str | None,
    ) -> None:
        if project.update_checks_disabled:
            return
        if error:
            project.status = "Non verificabile"
            project.new_version = "N/A"
            project.update_types = ()
            self._append_log(logging.ERROR, "Update check failed for %s: %s", project.name, error)
        else:
            data = result.get("data") if result else None
            if not isinstance(data, dict):
                project.status = "Non verificabile"
                project.update_types = ()
                self._append_log(logging.ERROR, "Invalid update result for %s.", project.name)
            else:
                project.status = str(data.get("Status", "Non verificabile"))
                project.current_version = str(data.get("CurrentVersion", "N/A"))
                project.new_version = str(data.get("NewVersion", "N/A"))
                self._set_project_update_types(project, data)
                self._append_log(
                    logging.INFO,
                    "Update check for %s: %s.",
                    project.name,
                    project.status,
                )
        self._persist_project_version(project)
        self._refresh_card(project)

    def _backup_project(self, project: Project) -> None:
        self._append_log(logging.INFO, "Starting manual backup for %s.", project.name)
        self._enqueue(
            EngineJob(
                "Backup",
                project,
                completed=lambda result, error: self._on_manual_backup_complete(
                    project, result, error
                ),
            )
        )

    def _on_manual_backup_complete(
        self,
        project: Project,
        result: dict[str, object] | None,
        error: str | None,
    ) -> None:
        data = result.get("data") if result else None
        backup_path = data.get("BackupPath") if isinstance(data, dict) else None
        if error or not isinstance(backup_path, str) or not backup_path:
            message = error or "The PowerShell engine did not return a backup path."
            self._append_log(
                logging.ERROR,
                "Manual backup failed for %s: %s",
                project.name,
                message,
            )
            self._show_error(f"{self._tr('operation_failed')}: {message}")
            return

        self._append_log(
            logging.INFO,
            self._tr("backup_created", path=backup_path),
        )
        QMessageBox.information(
            self,
            self._tr("backup_created_title"),
            f"{self._tr('backup_created', path=backup_path)}\n"
            f"{self._tr('backup_location', directory=str(Path(backup_path).parent))}",
        )

    def _update_project(self, project: Project) -> None:
        answer = QMessageBox.question(
            self,
            self._tr("confirm_title"),
            self._tr("confirm_backup", project=project.name),
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return
        self._run_update_sequence(project, answer == QMessageBox.StandardButton.Yes)

    def _update_all_projects(self) -> None:
        if not self.projects:
            self._show_error(self._tr("no_selection"))
            return
        self._check_projects(
            tuple(self.projects.values()),
            self._confirm_update_all,
        )

    def _confirm_update_all(self) -> None:
        selected = [
            project
            for project in self.projects.values()
            if project.status in ("Aggiornamento disponibile", "Update available")
        ]
        if not selected:
            QMessageBox.information(self, self._tr("app_title"), self._tr("scan_no_updates"))
            return
        answer = QMessageBox.question(
            self,
            self._tr("confirm_title"),
            self._tr("confirm_update_all", count=len(selected)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        backup_answer = QMessageBox.question(
            self,
            self._tr("confirm_title"),
            self._tr("backup_all_prompt"),
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if backup_answer == QMessageBox.StandardButton.Cancel:
            return
        ask_each = backup_answer == QMessageBox.StandardButton.No
        self._run_update_batch(selected, 0, backup_all=not ask_each, ask_each=ask_each)

    def _run_update_batch(
        self,
        projects: list[Project],
        index: int,
        backup_all: bool,
        ask_each: bool,
    ) -> None:
        if index >= len(projects):
            self._append_log(logging.INFO, self._tr("scan_finished"))
            return
        project = projects[index]
        backup = backup_all
        if ask_each:
            answer = QMessageBox.question(
                self,
                self._tr("confirm_title"),
                self._tr("confirm_backup", project=project.name),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                return
            backup = answer == QMessageBox.StandardButton.Yes

        self._run_update_sequence(
            project,
            backup,
            completed=lambda: self._run_update_batch(
                projects, index + 1, backup_all, ask_each
            ),
        )

    def _run_update_sequence(
        self,
        project: Project,
        backup: bool,
        completed: Callable[[], None] | None = None,
    ) -> None:
        def run_update() -> None:
            self._enqueue(
                EngineJob(
                    "Update",
                    project,
                    completed=lambda result, error: self._on_update_complete(
                        project, result, error, completed
                    ),
                )
            )

        if not backup:
            run_update()
            return

        self._enqueue(
            EngineJob(
                "Backup",
                project,
                completed=lambda result, error: self._on_backup_complete(
                    project, result, error, run_update, completed
                ),
            )
        )

    def _on_backup_complete(
        self,
        project: Project,
        result: dict[str, object] | None,
        error: str | None,
        run_update: Callable[[], None],
        completed: Callable[[], None] | None,
    ) -> None:
        if error:
            self._append_log(logging.ERROR, "Backup failed for %s: %s", project.name, error)
            self._show_error(self._tr("backup_failed"))
            if completed:
                completed()
            return
        data = result.get("data") if result else None
        if isinstance(data, dict) and data.get("BackupPath"):
            self._append_log(
                logging.INFO,
                self._tr("backup_created", path=str(data["BackupPath"])),
            )
        run_update()

    def _on_update_complete(
        self,
        project: Project,
        result: dict[str, object] | None,
        error: str | None,
        completed: Callable[[], None] | None,
    ) -> None:
        if error:
            self._append_log(logging.ERROR, "Update failed for %s: %s", project.name, error)
            self._show_error(f"{self._tr('operation_failed')}: {error}")
        else:
            data = result.get("data") if result else None
            if isinstance(data, dict):
                project.status = str(data.get("Status", project.status))
                project.current_version = str(data.get("CurrentVersion", project.current_version))
                project.new_version = str(data.get("NewVersion", project.new_version))
                self._set_project_update_types(project, data)
                self._refresh_card(project)
            self._append_log(logging.INFO, "%s: %s", project.name, self._tr("operation_succeeded"))
            self._persist_project_version(project)
        self._refresh_card(project)
        if completed:
            completed()

    def _run_operation(self, project: Project, mode: str) -> None:
        self._enqueue(
            EngineJob(
                mode,
                project,
                completed=lambda result, error: self._on_operation_complete(
                    project, mode, result, error
                ),
            )
        )

    def _on_operation_complete(
        self,
        project: Project,
        mode: str,
        result: dict[str, object] | None,
        error: str | None,
    ) -> None:
        if error:
            self._append_log(logging.ERROR, "%s failed for %s: %s", mode, project.name, error)
            self._show_error(f"{self._tr('operation_failed')}: {error}")
            return
        data = result.get("data") if result else None
        if isinstance(data, dict):
            project.status = str(data.get("Status", project.status))
            project.current_version = str(data.get("CurrentVersion", project.current_version))
            project.new_version = str(data.get("NewVersion", project.new_version))
            self._set_project_update_types(project, data)
            self._persist_project_version(project)
            self._refresh_card(project)
        self._append_log(logging.INFO, "%s completed for %s.", mode, project.name)

    def _set_project_update_types(
        self,
        project: Project,
        data: dict[str, object],
    ) -> None:
        version_changes = data.get("VersionChanges", [])
        if not isinstance(version_changes, list):
            self._append_log(
                logging.WARNING,
                "Invalid version changes returned for %s.",
                project.name,
            )
            project.update_types = (
                ("other",)
                if STATUS_KEYS.get(project.status) == "status_update_available"
                else ()
            )
            return

        update_types = []
        for change in version_changes:
            if (
                not isinstance(change, dict)
                or not isinstance(change.get("CurrentVersion"), str)
                or not isinstance(change.get("NewVersion"), str)
            ):
                self._append_log(
                    logging.WARNING,
                    "Invalid version change returned for %s.",
                    project.name,
                )
                project.update_types = (
                    ("other",)
                    if STATUS_KEYS.get(project.status) == "status_update_available"
                    else ()
                )
                return
            update_type = classify_version_change(
                change["CurrentVersion"],
                change["NewVersion"],
            )
            if update_type is not None:
                update_types.append(update_type)
        if not update_types and STATUS_KEYS.get(project.status) == "status_update_available":
            update_types.append("other")
        project.update_types = tuple(dict.fromkeys(update_types))

    def _refresh_card(self, project: Project) -> None:
        card = self.cards.get(str(project.directory.resolve()))
        if card:
            card.refresh()
            self._apply_project_filter()

    def _persist_project_version(self, project: Project) -> None:
        try:
            self.project_version_cache.save(
                project.directory,
                project.compose_file,
                project.status,
                project.current_version,
                project.new_version,
                project.update_types,
            )
        except (OSError, ValueError) as error:
            self._append_log(
                logging.WARNING,
                "Could not save cached versions for %s: %s",
                project.name,
                error,
            )

    def _restore_window_geometry(self) -> None:
        settings = QSettings(
            str(self.paths.config_directory / "window.ini"),
            QSettings.Format.IniFormat,
        )
        geometry = settings.value("window/geometry")
        if geometry is not None and not self.restoreGeometry(geometry):
            self.logger.warning("Could not restore saved window geometry.")

    def closeEvent(self, event: QCloseEvent) -> None:
        settings = QSettings(
            str(self.paths.config_directory / "window.ini"),
            QSettings.Format.IniFormat,
        )
        settings.setValue("window/geometry", self.saveGeometry())
        settings.sync()
        if settings.status() != QSettings.Status.NoError:
            self.logger.error("Could not save window geometry.")
        super().closeEvent(event)

    def _enqueue(self, job: EngineJob) -> None:
        self.job_queue.append(job)
        self._pump_queue()

    def _pump_queue(self) -> None:
        if not self.job_queue:
            return
        active_modes = [str(context["mode"]) for context in self.active_jobs.values()]
        next_job = self.job_queue[0]
        if next_job.mode in READ_ONLY_MODES:
            if any(mode not in READ_ONLY_MODES for mode in active_modes):
                return
            if (
                next_job.mode == "Current"
                and active_modes.count("Current") >= self.max_parallel_current
            ):
                return
            if len(active_modes) >= self.max_parallel_checks:
                return
        elif next_job.mode == "Stop" and self._can_stop_active_project(next_job):
            pass
        elif active_modes:
            return
        self.job_queue.popleft()
        self._start_job(next_job)
        self._pump_queue()

    def _can_stop_active_project(self, job: EngineJob) -> bool:
        if job.project is None or not self.active_jobs:
            return False
        for context in self.active_jobs.values():
            active_job = context.get("job")
            if (
                not isinstance(active_job, EngineJob)
                or active_job.mode != "Up"
                or active_job.project is None
                or active_job.project.directory.resolve() != job.project.directory.resolve()
            ):
                return False
        return True

    def _start_job(self, job: EngineJob) -> None:
        if (
            job.mode == "Check"
            and job.project is not None
            and job.project.update_checks_disabled
        ):
            if job.completed:
                job.completed(None, None)
            return
        try:
            powershell = find_powershell()
            project_directory = job.project.directory if job.project else None
            request = EngineRequest(
                mode=job.mode,
                containers_directory=Path(self.settings.containers_directory),
                app_directory=self.paths.app_directory,
                project_directory=project_directory,
                excluded_directories=tuple(
                    Path(directory)
                    for directory in self.settings.excluded_directories
                ),
                backup_retention_mode=self.settings.backup_retention_mode,
                backup_retention_value=self.settings.backup_retention_value,
            )
            arguments = build_engine_command(powershell, self.paths.engine_script, request)
        except (FileNotFoundError, ValueError) as error:
            if job.completed:
                job.completed(None, str(error))
            self._pump_queue()
            return

        if job.mode in {"Backup", "Up", "Detached", "Stop", "Update"} and not shutil.which("docker.exe"):
            if job.completed:
                job.completed(None, self._tr("docker_missing"))
            self._pump_queue()
            return

        process = QProcess(self)
        environment = QProcessEnvironment.systemEnvironment()
        process.setProcessEnvironment(environment)
        process.setWorkingDirectory(str(self.paths.app_directory))
        process.setProgram(arguments[0])
        process.setArguments(arguments[1:])
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        context: dict[str, object] = {
            "mode": job.mode,
            "job": job,
            "stdout": "",
            "stderr": "",
            "stdout_pending": "",
            "stderr_pending": "",
        }
        self.active_jobs[process] = context
        process.readyReadStandardOutput.connect(
            lambda target=process: self._read_process_output(target, "stdout")
        )
        process.readyReadStandardError.connect(
            lambda target=process: self._read_process_output(target, "stderr")
        )
        process.finished.connect(
            lambda exit_code, exit_status, target=process: self._on_process_finished(
                target, exit_code, exit_status
            )
        )
        process.errorOccurred.connect(
            lambda error, target=process: self._on_process_error(target, error)
        )
        self._append_log(logging.INFO, "Starting %s for %s.", job.mode, self._job_name(job))
        self.logger.debug(
            "Launching PowerShell operation %s for %s.",
            job.mode,
            self._job_name(job),
        )
        process.start()

    def _on_process_error(self, process: QProcess, error: QProcess.ProcessError) -> None:
        if error != QProcess.ProcessError.FailedToStart:
            return
        context = self.active_jobs.pop(process, None)
        if context is None:
            return
        job = context["job"]
        message = process.errorString()
        self._append_log(logging.ERROR, "Could not start PowerShell: %s", message)
        if isinstance(job, EngineJob) and job.completed:
            job.completed(None, message)
        process.deleteLater()
        self._pump_queue()

    def _read_process_output(self, process: QProcess, stream: str) -> None:
        context = self.active_jobs.get(process)
        if context is None:
            return
        chunk = (
            bytes(process.readAllStandardOutput())
            if stream == "stdout"
            else bytes(process.readAllStandardError())
        ).decode("utf-8", errors="replace")
        if not chunk:
            return
        context[stream] = str(context[stream]) + chunk
        if stream == "stderr":
            return
        pending_key = f"{stream}_pending"
        pending = str(context[pending_key]) + chunk
        lines = pending.splitlines(keepends=True)
        context[pending_key] = ""
        if lines and not lines[-1].endswith(("\n", "\r")):
            context[pending_key] = lines.pop()
        for line in lines:
            self._display_process_line(line.rstrip("\r\n"), stream)

    def _display_process_line(self, line: str, stream: str) -> None:
        if not line or line.startswith(RESULT_MARKER):
            return
        level = logging.WARNING if stream == "stderr" else logging.INFO
        self._append_log(level, "%s", line)

    def _on_process_finished(
        self,
        process: QProcess,
        exit_code: int,
        exit_status: QProcess.ExitStatus,
    ) -> None:
        self._read_process_output(process, "stdout")
        self._read_process_output(process, "stderr")
        context = self.active_jobs.pop(process, None)
        if context is None:
            process.deleteLater()
            return
        for stream in ("stdout", "stderr"):
            if stream == "stderr":
                continue
            pending = str(context[f"{stream}_pending"])
            if pending:
                self._display_process_line(pending, stream)
        stdout = str(context["stdout"])
        stderr = str(context["stderr"])
        stderr_messages = parse_powershell_stderr(stderr)
        for message in stderr_messages:
            self._display_process_line(message, "stderr")
        job = context["job"]
        result: dict[str, object] | None = None
        error: str | None = None
        try:
            for line in reversed(stdout.splitlines()):
                if line.startswith(RESULT_MARKER):
                    value = json.loads(line[len(RESULT_MARKER) :])
                    if isinstance(value, dict):
                        result = value
                    break
            if result is None:
                error = "\n".join(stderr_messages) or f"PowerShell engine exited with code {exit_code}."
            elif not result.get("ok"):
                error = str(result.get("error", "PowerShell operation failed."))
            elif exit_code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
                error = "\n".join(stderr_messages) or f"PowerShell engine exited with code {exit_code}."
        except (json.JSONDecodeError, TypeError) as exception:
            error = f"Invalid PowerShell engine response: {exception}"

        if error:
            self._append_log(logging.ERROR, "%s", error)
        if isinstance(job, EngineJob) and job.completed:
            job.completed(result, error)
        process.deleteLater()
        self._pump_queue()

    @staticmethod
    def _job_name(job: EngineJob) -> str:
        return job.project.name if job.project else "container directory"

    def _show_error(self, message: str) -> None:
        QMessageBox.critical(self, self._tr("error_title"), message)


