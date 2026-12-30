import pytest

from docker_manager.i18n import resolve_language


@pytest.mark.parametrize(
    ("system_locale", "expected"),
    [("it-IT", "it"), ("en_US", "en"), ("fr-FR", "en"), ("", "en")],
)
def test_system_language_detection_and_fallback(
    system_locale: str,
    expected: str,
) -> None:
    assert resolve_language(system_locale=system_locale) == expected


def test_explicit_language_overrides_system_language() -> None:
    assert resolve_language("it", "en-US") == "it"


def test_unsupported_explicit_language_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported language"):
        resolve_language("fr", "it-IT")


def test_all_supported_languages_have_the_same_translation_keys() -> None:
    from docker_manager.i18n import TRANSLATIONS

    assert set(TRANSLATIONS["it"]) == set(TRANSLATIONS["en"])
