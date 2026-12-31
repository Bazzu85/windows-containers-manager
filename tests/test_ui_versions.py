from __future__ import annotations

import logging
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMainWindow, QPlainTextEdit

from docker_manager.ui import DockerManagerWindow, Project


def test_update_check_refreshes_current_container_version(tmp_path: Path) -> None:
    application = QApplication.instance() or QApplication([])
    window = DockerManagerWindow.__new__(DockerManagerWindow)
    QMainWindow.__init__(window)
    window.logger = logging.getLogger("docker_manager.test")
    window.log_view = QPlainTextEdit()
    window.cards = {}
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
