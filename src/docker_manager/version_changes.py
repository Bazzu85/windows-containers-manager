from __future__ import annotations

import re

_VERSION_PATTERN = re.compile(
    r"^v?(?P<core>\d+(?:\.\d+)*)(?:-ls(?P<ls>\d+))?(?:[-+](?P<suffix>.+))?$",
    re.IGNORECASE,
)
_PRERELEASE_PATTERN = re.compile(
    r"(^|[.-])(alpha|beta|rc|pre|preview|dev|nightly)([.-]|\d|$)",
    re.IGNORECASE,
)


def classify_version_change(current: str, available: str) -> str | None:
    current = current.strip()
    available = available.strip()
    if (
        not current
        or not available
        or current == available
        or current == "N/A"
        or available == "N/A"
    ):
        return None

    current_match = _VERSION_PATTERN.fullmatch(current)
    available_match = _VERSION_PATTERN.fullmatch(available)
    if current_match is None or available_match is None:
        return "other"

    current_parts = tuple(int(part) for part in current_match["core"].split("."))
    available_parts = tuple(int(part) for part in available_match["core"].split("."))
    for index in range(max(len(current_parts), len(available_parts))):
        current_part = current_parts[index] if index < len(current_parts) else 0
        available_part = available_parts[index] if index < len(available_parts) else 0
        if current_part != available_part:
            return ("major", "minor", "patch")[min(index, 2)]

    current_suffix = current_match["suffix"] or ""
    available_suffix = available_match["suffix"] or ""
    if current_suffix != available_suffix:
        if _PRERELEASE_PATTERN.search(current_suffix) or _PRERELEASE_PATTERN.search(
            available_suffix
        ):
            return "prerelease"
        return "other"

    if current_match["ls"] != available_match["ls"]:
        return "ls_build"
    return None
