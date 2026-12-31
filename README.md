# Docker Manager

A Windows desktop application for managing Docker Compose projects. The application provides a modern bilingual interface and uses the existing PowerShell engine for Docker operations.

## Features

- Discover Compose projects in the configured containers directory.
- Check current and remote image versions and identify available updates. Resolved versions are cached by immutable image ID, while update checks read the version from the image actually running in each container.
- Classify available updates with project-card chips: LinuxServer build-only changes, patch, minor, major, pre-release, or other.
- Disable update checks individually for selected projects from their project card; the setting is preserved between application runs.
- Filter projects by update availability, stopped state, or verification status.
- Run `docker compose up`, `docker compose up -d`, stop a running stack, or execute the update sequence (`pull`, `up -d`, and `docker image prune -f`).
- Create full ZIP backups containing project files and exported named volumes. The backup process checks shared-volume usage and restores previously running containers.
- Configure backup retention to keep the latest number of backups or backups from the latest number of days (default: 30 days).
- Choose Italian or English, or follow the Windows system language. Unsupported system languages fall back to English.
- Write rotating application logs with configurable `DEBUG`, `INFO`, `WARNING`, `ERROR`, and `CRITICAL` levels.

## Requirements

- Windows 10 or later.
- Docker Desktop with the Docker CLI, Compose, and Buildx available on `PATH`.
- Windows PowerShell 5.1 or later.

The packaged executable includes the PowerShell engine script, but it does not bundle Docker Desktop or PowerShell.

## Running from source

Install [uv](https://docs.astral.sh/uv/) and run:

```powershell
uv sync --group dev
uv run docker-manager
```

The existing text interface is also available for compatibility:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\docker-manager.ps1
```

## Configuration and data

The application is designed for portable use from a writable directory. It creates these directories beside the application:

- `config\settings.json` — container directory, excluded directories, projects with update checks disabled, backup retention, optional language override, and log level.
- `config\version-cache.json` — image versions resolved from immutable Docker image IDs, reused on later application starts.
- `config\project-version-cache.json` — last displayed project versions, reused at startup until the Compose file changes.
- `config\window.ini` — last window position and size.
- `logs\docker-manager.log` — rotating application and operation log.
- `Backups\` — ZIP backups created before updates or manually from each project card.

The initial container directory is the application directory. The scanner examines its immediate subdirectories for `docker-compose.yml`; the application's `config` and `logs` directories are explicitly excluded. Additional folders can be excluded in the application settings. Excluded paths are stored in `config\settings.json`.

When an image version can be resolved from its metadata or source, the PowerShell engine caches it by Docker image ID in `config\version-cache.json`. Update checks still read the version from the image actually used by each container and return it to the GUI.

Backups are stored beside the application in `Backups\` (for the packaged app, next to `DockerManager.exe`) as `backup_<project>_<timestamp>.zip`. After each successful backup, the count policy keeps the configured number of latest backups separately for each project/container; backups from other projects do not affect that count. The days policy deletes backups older than the configured age. The GUI displays the full path after a manual backup.

If no language override is saved, the application follows the Windows system language when it is Italian or English and otherwise uses English. Choosing a language in settings saves an override; selecting the system-language option clears it.

## Build

Run the build script from PowerShell:

```powershell
.\build.ps1
```

The executable is written to `dist\DockerManager.exe`. Build dependencies and the lock file are managed by uv.
The PowerShell script is also copied to `dist\docker-manager.ps1` so it can be launched from a terminal:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\dist\docker-manager.ps1
```

The themed icon in `assets\docker-manager.ico` is embedded in the executable and used by the GUI windows; its editable vector source is `assets\docker-manager.svg`.

## Tests

Run the focused test suite with:

```powershell
uv run pytest
```

The scan-mode integration test uses Windows PowerShell but does not call Docker.
