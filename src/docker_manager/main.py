from __future__ import annotations

import ctypes
import logging
import sys

from PySide6.QtCore import QLocale
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from docker_manager.i18n import resolve_language, translate
from docker_manager.logging_setup import configure_logging
from docker_manager.paths import ensure_app_directories, resolve_app_paths
from docker_manager.settings import SettingsStore
from docker_manager.ui import DockerManagerWindow


def set_windows_app_user_model_id() -> None:
    if sys.platform != "win32":
        return

    set_app_id = ctypes.WinDLL(
        "shell32",
        use_last_error=True,
    ).SetCurrentProcessExplicitAppUserModelID
    set_app_id.argtypes = [ctypes.c_wchar_p]
    set_app_id.restype = ctypes.c_long
    result = set_app_id("Bazzu85.WindowsContainersManager")
    if result != 0:
        raise OSError(
            f"Could not set Windows AppUserModelID (HRESULT 0x{result & 0xFFFFFFFF:08X})."
        )


def ensure_windows_taskbar_button(window_handle: int) -> None:
    if sys.platform != "win32":
        return

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    get_window_long = user32.GetWindowLongPtrW
    get_window_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
    get_window_long.restype = ctypes.c_ssize_t
    set_window_long = user32.SetWindowLongPtrW
    set_window_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    set_window_long.restype = ctypes.c_ssize_t
    set_window_pos = user32.SetWindowPos
    set_window_pos.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    set_window_pos.restype = ctypes.c_int

    extended_style_index = -20
    app_window_style = 0x00040000
    tool_window_style = 0x00000080
    ctypes.set_last_error(0)
    current_style = get_window_long(window_handle, extended_style_index)
    if current_style == 0 and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    updated_style = (current_style | app_window_style) & ~tool_window_style
    ctypes.set_last_error(0)
    previous_style = set_window_long(window_handle, extended_style_index, updated_style)
    if previous_style == 0 and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    if not set_window_pos(window_handle, None, 0, 0, 0, 0, 0x0027):
        raise ctypes.WinError(ctypes.get_last_error())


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
    try:
        set_windows_app_user_model_id()
    except (AttributeError, OSError) as error:
        logger.warning("Could not set Windows taskbar identity: %s", error)
    application = QApplication(sys.argv)
    application.setApplicationName("Docker Manager")
    application.setFont(QFont("Segoe UI", 10))
    application.setWindowIcon(QIcon(str(paths.icon_file)))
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
    window.setWindowIcon(application.windowIcon())
    try:
        ensure_windows_taskbar_button(int(window.winId()))
    except (AttributeError, OSError) as error:
        logger.warning("Could not force the Docker Manager taskbar button: %s", error)
    return application.exec()


if __name__ == "__main__":
    logging.captureWarnings(True)
    raise SystemExit(main())
