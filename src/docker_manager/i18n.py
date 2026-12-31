from __future__ import annotations

import locale
from typing import Final

TRANSLATIONS: Final[dict[str, dict[str, str]]] = {
    "en": {
        "app_title": "Docker Manager",
        "subtitle": "Manage your Docker Compose projects",
        "projects": "Projects",
        "container_directory": "Containers directory",
        "settings": "Settings",
        "refresh": "Refresh projects",
        "check_all": "Check updates",
        "update_all": "Update all available",
        "logs": "Activity log",
        "filter_projects": "Filter:",
        "filter_all": "All",
        "filter_updates": "Updates",
        "filter_not_running": "Not running",
        "filter_unverifiable": "Could not verify",
        "no_filtered_projects": "No projects match this filter.",
        "empty": "No Docker Compose projects found in this directory.",
        "choose_directory": "Choose directory",
        "excluded_directories": "Excluded directories",
        "add_excluded_directory": "Add folder",
        "remove_excluded_directory": "Remove selected",
        "language": "Language",
        "system_language": "System language",
        "log_level": "Log level",
        "save": "Save",
        "cancel": "Cancel",
        "check": "Check updates",
        "start": "Start",
        "start_detached": "Start in background",
        "stop": "Stop",
        "update": "Update",
        "backup": "Back up",
        "backup_created_title": "Backup created",
        "backup_location": "Backups are saved in {directory}.",
        "status_unknown": "Not checked",
        "status_checking": "Checking...",
        "status_no_update": "Up to date",
        "status_update_available": "Update available",
        "status_unverifiable": "Could not verify",
        "status_not_running": "Container not running",
        "current_version": "Current",
        "new_version": "Available",
        "scan_started": "Checking project updates...",
        "scan_finished": "Update check completed.",
        "scan_no_updates": "No updates are available.",
        "confirm_backup": "Create a full backup before updating {project}?",
        "confirm_update_all": "Update {count} projects with available updates?",
        "backup_all_prompt": "Create a backup before updating every selected project?",
        "continue_without_backups": "Continue and choose separately for each project?",
        "backup_failed": "Backup failed. The update was cancelled.",
        "operation_failed": "Operation failed",
        "operation_succeeded": "Operation completed.",
        "directory_error": "The selected containers directory is not available.",
        "settings_saved": "Settings saved.",
        "powershell_missing": "Windows PowerShell could not be found.",
        "docker_missing": "Docker CLI was not found. Install Docker Desktop and ensure docker is on PATH.",
        "no_selection": "No project selected.",
        "backup_created": "Backup created: {path}",
        "confirm_title": "Confirm",
        "error_title": "Error",
        "ok": "OK",
        "language_changed": "Language changed.",
    },
    "it": {
        "app_title": "Docker Manager",
        "subtitle": "Gestisci i progetti Docker Compose",
        "projects": "Progetti",
        "container_directory": "Cartella dei container",
        "settings": "Impostazioni",
        "refresh": "Aggiorna elenco",
        "check_all": "Verifica aggiornamenti",
        "update_all": "Aggiorna tutti quelli disponibili",
        "logs": "Registro attività",
        "filter_projects": "Filtra:",
        "filter_all": "Tutti",
        "filter_updates": "Da aggiornare",
        "filter_not_running": "Non avviati",
        "filter_unverifiable": "Non verificabili",
        "no_filtered_projects": "Nessun progetto corrisponde al filtro.",
        "empty": "Nessun progetto Docker Compose trovato in questa cartella.",
        "choose_directory": "Scegli cartella",
        "excluded_directories": "Cartelle escluse",
        "add_excluded_directory": "Aggiungi cartella",
        "remove_excluded_directory": "Rimuovi selezionata",
        "language": "Lingua",
        "system_language": "Lingua del sistema",
        "log_level": "Livello di log",
        "save": "Salva",
        "cancel": "Annulla",
        "check": "Verifica",
        "start": "Avvia",
        "start_detached": "Avvia in background",
        "stop": "Ferma",
        "update": "Aggiorna",
        "backup": "Backup",
        "backup_created_title": "Backup creato",
        "backup_location": "I backup sono salvati in {directory}.",
        "status_unknown": "Non verificato",
        "status_checking": "Verifica in corso...",
        "status_no_update": "Aggiornato",
        "status_update_available": "Aggiornamento disponibile",
        "status_unverifiable": "Non verificabile",
        "status_not_running": "Container non avviato",
        "current_version": "Attuale",
        "new_version": "Disponibile",
        "scan_started": "Verifica aggiornamenti in corso...",
        "scan_finished": "Verifica aggiornamenti completata.",
        "scan_no_updates": "Nessun aggiornamento disponibile.",
        "confirm_backup": "Creare un backup completo prima di aggiornare {project}?",
        "confirm_update_all": "Aggiornare {count} progetti con aggiornamenti disponibili?",
        "backup_all_prompt": "Creare un backup prima di aggiornare ogni progetto selezionato?",
        "continue_without_backups": "Continuare scegliendo separatamente per ogni progetto?",
        "backup_failed": "Backup non riuscito. Aggiornamento annullato.",
        "operation_failed": "Operazione non riuscita",
        "operation_succeeded": "Operazione completata.",
        "directory_error": "La cartella selezionata dei container non è disponibile.",
        "settings_saved": "Impostazioni salvate.",
        "powershell_missing": "Impossibile trovare Windows PowerShell.",
        "docker_missing": "Docker CLI non trovato. Installa Docker Desktop e verifica che docker sia nel PATH.",
        "no_selection": "Nessun progetto selezionato.",
        "backup_created": "Backup creato: {path}",
        "confirm_title": "Conferma",
        "error_title": "Errore",
        "ok": "OK",
        "language_changed": "Lingua aggiornata.",
    },
}


def resolve_language(
    explicit_language: str | None = None,
    system_locale: str | None = None,
) -> str:
    if explicit_language is not None:
        if explicit_language not in TRANSLATIONS:
            raise ValueError(f"Unsupported language: {explicit_language}")
        return explicit_language

    detected_locale = system_locale
    if detected_locale is None:
        detected_locale = locale.getlocale()[0] or ""
    normalized = detected_locale.replace("-", "_").split("_", maxsplit=1)[0].lower()
    return normalized if normalized in TRANSLATIONS else "en"


def translate(language: str, key: str, **values: str | int) -> str:
    try:
        template = TRANSLATIONS[language][key]
    except KeyError as error:
        raise KeyError(f"Missing translation: {language}.{key}") from error
    return template.format(**values)
