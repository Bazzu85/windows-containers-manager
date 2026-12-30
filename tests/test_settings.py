import json
from pathlib import Path

import pytest

from docker_manager.settings import Settings, SettingsStore


def test_missing_settings_default_to_app_directory(tmp_path: Path) -> None:
    settings = SettingsStore(tmp_path / "config" / "settings.json", tmp_path).load()

    assert settings.containers_directory == str(tmp_path.resolve())
    assert settings.language is None
    assert settings.log_level == "INFO"


def test_settings_round_trip_and_language_override(tmp_path: Path) -> None:
    settings_file = tmp_path / "config" / "settings.json"
    store = SettingsStore(settings_file, tmp_path)
    expected = Settings(str(tmp_path), language="it", log_level="DEBUG")

    store.save(expected)

    assert store.load() == expected
    assert json.loads(settings_file.read_text(encoding="utf-8"))["language"] == "it"


def test_invalid_containers_directory_is_rejected(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json", tmp_path)

    with pytest.raises(ValueError, match="does not exist"):
        store.save(Settings(str(tmp_path / "missing")))
