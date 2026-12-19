"""Small interface translation catalog for WikiPin.

Supported interface languages are declared here; translated strings live in
UTF-8 JSON files under ``locales/`` keyed by the English source text.  Any
missing translation falls back to the English source string.
"""
import json
import os
import re

BASE = os.path.dirname(os.path.abspath(__file__))
LOCALES_DIR = os.path.join(BASE, "locales")

LANGUAGES = [
    {"code": "en", "label": "English", "native": "English"},
    {"code": "fr", "label": "French", "native": "Français"},
    {"code": "es", "label": "Spanish", "native": "Español"},
    {"code": "ar", "label": "Arabic", "native": "العربية"},
    {"code": "ha", "label": "Hausa", "native": "Hausa"},
    {"code": "ig", "label": "Igbo", "native": "Igbo"},
    {"code": "yo", "label": "Yoruba", "native": "Yorùbá"},
]
LANGUAGE_CODES = {item["code"] for item in LANGUAGES}
LANGUAGE_NAMES = {item["code"]: item["label"] for item in LANGUAGES}
RTL_LANGUAGES = {"ar", "fa", "he", "ur"}

_DEFAULT_RAW = os.environ.get("DEFAULT_UI_LANGUAGE", "en").strip().lower()
DEFAULT_LANGUAGE = _DEFAULT_RAW if _DEFAULT_RAW in LANGUAGE_CODES else "en"


def _load_translations():
    translations = {}
    for code in sorted(LANGUAGE_CODES):
        if code == "en":
            continue
        path = os.path.join(LOCALES_DIR, f"{code}.json")
        if not os.path.exists(path):
            translations[code] = {}
            continue
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        translations[code] = data if isinstance(data, dict) else {}
    return translations


TRANSLATIONS = _load_translations()
_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def resolve_language(value):
    """Return a supported interface language code, or None."""
    code = (value or "").strip().lower().replace("_", "-")
    if code in LANGUAGE_CODES:
        return code
    base = code.split("-", 1)[0]
    if base in LANGUAGE_CODES:
        return base
    return None


def current_language(session_data):
    """Pick the saved interface language, falling back to the default."""
    return resolve_language((session_data or {}).get("ui_language")) or DEFAULT_LANGUAGE


def is_rtl(code):
    return code in RTL_LANGUAGES


def translate(text, language=None, **variables):
    """Translate an English source string and fill ``{name}`` placeholders."""
    language = resolve_language(language) or DEFAULT_LANGUAGE
    translated = TRANSLATIONS.get(language, {}).get(text, text)
    if variables:
        def replace(match):
            key = match.group(1)
            if key in variables:
                return str(variables[key])
            return match.group(0)

        translated = _PLACEHOLDER_RE.sub(replace, translated)
    return translated


def js_catalog(language=None):
    """Return the flat key/value catalog embedded in pages for app.js."""
    language = resolve_language(language) or DEFAULT_LANGUAGE
    return dict(TRANSLATIONS.get(language, {}))
