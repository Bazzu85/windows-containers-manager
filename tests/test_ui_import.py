def test_ui_module_imports() -> None:
    import docker_manager.ui

    assert docker_manager.ui.DockerManagerWindow
