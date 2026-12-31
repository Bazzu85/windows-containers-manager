from __future__ import annotations

import pytest

from docker_manager.version_changes import classify_version_change


@pytest.mark.parametrize(
    ("current", "available", "expected"),
    [
        ("0.25.212-ls123", "0.25.212-ls124", "ls_build"),
        ("0.25.212", "0.25.360", "patch"),
        ("0.25", "0.26", "minor"),
        ("0.25", "1.01", "major"),
        ("0.25.212-beta.1", "0.25.212", "prerelease"),
        ("unknown", "0.25.212", "other"),
    ],
)
def test_classifies_version_changes(
    current: str,
    available: str,
    expected: str,
) -> None:
    assert classify_version_change(current, available) == expected


def test_identical_or_unavailable_versions_have_no_classification() -> None:
    assert classify_version_change("0.25.212-ls123", "0.25.212-ls123") is None
    assert classify_version_change("N/A", "0.25.212") is None
