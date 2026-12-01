"""Load UI copy from a resource file, in the selected interface language.

The interface language (``ui_language``) is independent of the translation
languages: it only decides which ``assets/i18n`` file backs :func:`tr`.
Chinese is always loaded as the fallback, so a missing English string shows
the Chinese copy instead of crashing the UI.
"""
from __future__ import annotations

import json
from pathlib import Path

_I18N_DIR = Path(__file__).resolve().parents[2] / "assets" / "i18n"
_FILES = {"zh": "zh_CN.json", "en": "en.json"}
_FALLBACK = json.loads((_I18N_DIR / "zh_CN.json").read_text(encoding="utf-8"))
_STRINGS = _FALLBACK
_LANGUAGE = "zh"


def set_language(language: str) -> str:
    """Switch the interface language; unknown codes fall back to Chinese."""
    global _STRINGS, _LANGUAGE
    code = language if language in _FILES else "zh"
    if code == "zh":
        _STRINGS = _FALLBACK
    else:
        try:
            _STRINGS = json.loads((_I18N_DIR / _FILES[code]).read_text(encoding="utf-8"))
        except OSError:
            _STRINGS = _FALLBACK
            code = "zh"
    _LANGUAGE = code
    return code


def language() -> str:
    """Currently loaded interface language (``zh`` or ``en``)."""
    return _LANGUAGE


def tr(key: str, **values) -> str:
    template = _STRINGS.get(key, _FALLBACK.get(key))
    if template is None:
        raise KeyError(key)
    return template.format(**values) if values else template
