from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QLocale
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from docker_manager.i18n import resolve_language, translate
from docker_manager.logging_setup import configure_logging
from docker_manager.paths import ensure_app_directories, resolve_app_paths
from docker_manager.settings import SettingsStore
from docker_manager.ui import DockerManagerWindow


def main() -> int:
    paths = resolve_app_paths()
    try:
        ensure_app_directories(paths)
        settings_store = SettingsStore(paths.settings_file, paths.app_directory)
        settings = settings_store.load()
        logger = configure_logging(paths.log_file, settings.log_level)
    except (OSError, ValueError) as error:
        language = resolve_language(system_locale=QLocale.system().name())
        app = QApplication(sys.argv)
        QMessageBox.critical(
            None,
            translate(language, "error_title"),
            str(error),
        )
        return 1

    logger.info("Starting Docker Manager.")
    application = QApplication(sys.argv)
    application.setApplicationName("Docker Manager")
    application.setFont(QFont("Segoe UI", 10))
    language = resolve_language(settings.language, QLocale.system().name())
    try:
        window = DockerManagerWindow(
            paths,
            settings,
            settings_store,
            system_locale=QLocale.system().name(),
        )
    except (OSError, ValueError) as error:
        logger.exception("Application startup failed.")
        QMessageBox.critical(
            None,
            translate(language, "error_title"),
            str(error),
        )
        return 1
    window.show()
    return application.exec()


if __name__ == "__main__":
    logging.captureWarnings(True)
    raise SystemExit(main())
