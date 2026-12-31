import json
from pathlib import Path

import pytest

from docker_manager.settings import Settings, SettingsStore


def test_missing_settings_default_to_app_directory(tmp_path: Path) -> None:
    settings = SettingsStore(tmp_path / "config" / "settings.json", tmp_path).load()

    assert settings.containers_directory == str(tmp_path.resolve())
    assert settings.language is None
    assert settings.log_level == "INFO"
    assert settings.excluded_directories == ()
    assert settings.disabled_update_checks == ()
    assert settings.backup_retention_mode == "days"
    assert settings.backup_retention_value == 30


def test_settings_round_trip_and_language_override(tmp_path: Path) -> None:
    settings_file = tmp_path / "config" / "settings.json"
    store = SettingsStore(settings_file, tmp_path)
    excluded_directory = tmp_path / "ignored"
    expected = Settings(
        str(tmp_path),
        language="it",
        log_level="DEBUG",
        excluded_directories=(str(excluded_directory),),
        disabled_update_checks=(str(tmp_path / "ignored-updates"),),
        backup_retention_mode="count",
        backup_retention_value=7,
    )

    store.save(expected)

    assert store.load() == expected
    assert json.loads(settings_file.read_text(encoding="utf-8"))["language"] == "it"
    assert json.loads(settings_file.read_text(encoding="utf-8"))["excluded_directories"] == [
        str(excluded_directory.resolve())
    ]
    assert json.loads(settings_file.read_text(encoding="utf-8"))[
        "disabled_update_checks"
    ] == [str((tmp_path / "ignored-updates").resolve())]
    assert json.loads(settings_file.read_text(encoding="utf-8"))[
        "backup_retention_mode"
    ] == "count"
    assert json.loads(settings_file.read_text(encoding="utf-8"))[
        "backup_retention_value"
    ] == 7


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("backup_retention_mode", "weeks"),
        ("backup_retention_value", 0),
        ("backup_retention_value", True),
        ("backup_retention_value", 36501),
    ],
)
def test_invalid_backup_retention_settings_are_rejected(
    tmp_path: Path,
    setting: str,
    value: object,
) -> None:
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(
        json.dumps({"containers_directory": str(tmp_path), setting: value}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=setting):
        SettingsStore(settings_file, tmp_path).load()


def test_invalid_containers_directory_is_rejected(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json", tmp_path)

    with pytest.raises(ValueError, match="does not exist"):
        store.save(Settings(str(tmp_path / "missing")))


def test_invalid_excluded_directory_setting_is_rejected(tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(
        json.dumps(
            {
                "containers_directory": str(tmp_path),
                "excluded_directories": ["   "],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="excluded_directories"):
        SettingsStore(settings_file, tmp_path).load()


def test_invalid_disabled_update_checks_setting_is_rejected(tmp_path: Path) -> None:
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(
        json.dumps(
            {
                "containers_directory": str(tmp_path),
                "disabled_update_checks": ["   "],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="disabled_update_checks"):
        SettingsStore(settings_file, tmp_path).load()
