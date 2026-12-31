from pathlib import Path

from docker_manager.paths import (
    ensure_app_directories,
    resolve_app_paths,
    resolve_containers_directory,
)


def test_app_directories_are_created_beside_application(tmp_path: Path) -> None:
    paths = resolve_app_paths(tmp_path)

    ensure_app_directories(paths)

    assert paths.config_directory.is_dir()
    assert paths.logs_directory.is_dir()
    assert paths.backups_directory.is_dir()
    assert paths.settings_file.parent == tmp_path / "config"


def test_repository_icon_is_available_to_the_gui() -> None:
    repository_root = Path(__file__).resolve().parents[1]
    paths = resolve_app_paths(repository_root)

    assert paths.icon_file == repository_root / "assets" / "docker-manager.ico"
    assert paths.icon_file.is_file()


def test_configured_containers_directory_is_validated(tmp_path: Path) -> None:
    containers = tmp_path / "containers"
    containers.mkdir()

    assert resolve_containers_directory(str(containers), tmp_path) == containers.resolve()
