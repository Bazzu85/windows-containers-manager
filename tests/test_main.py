from __future__ import annotations

import ctypes
from unittest.mock import Mock

import pytest

from docker_manager import main


def test_windows_app_user_model_id_is_set_before_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    set_app_id = Mock(return_value=0)
    shell32 = Mock(SetCurrentProcessExplicitAppUserModelID=set_app_id)
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=shell32))

    main.set_windows_app_user_model_id()

    assert set_app_id.call_args.args == ("Bazzu85.WindowsContainersManager",)
    assert set_app_id.argtypes == [ctypes.c_wchar_p]
    assert set_app_id.restype is ctypes.c_long


def test_windows_app_user_model_id_reports_api_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shell32 = Mock(SetCurrentProcessExplicitAppUserModelID=Mock(return_value=-2147024891))
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=shell32))

    with pytest.raises(OSError, match="AppUserModelID"):
        main.set_windows_app_user_model_id()
