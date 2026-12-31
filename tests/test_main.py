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


def test_taskbar_button_is_forced_with_a_native_app_window_style(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_window_long = Mock(return_value=0x100)
    set_window_long = Mock(return_value=0x100)
    set_window_pos = Mock(return_value=1)
    user32 = Mock(
        GetWindowLongPtrW=get_window_long,
        SetWindowLongPtrW=set_window_long,
        SetWindowPos=set_window_pos,
    )
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=user32))

    main.ensure_windows_taskbar_button(1234)

    style = set_window_long.call_args.args[2]
    assert style & 0x00040000
    assert not style & 0x00000080
    assert set_window_pos.call_args.args[-1] == 0x0027
