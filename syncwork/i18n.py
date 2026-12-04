"""Interface language.

Turkish is the source language: every user-visible string is written in Turkish
and wrapped in tr(). With English selected, tr() looks the Turkish text up in
lang_en.EN. Values stored in the database (statuses, task kinds, priorities…)
stay Turkish; they are passed through tr() only when displayed.

The choice lives in data/preferences.json (plaintext, outside the vault) so the
login screen can already use it.
"""
from __future__ import annotations

import json
from pathlib import Path

LANGUAGES = {'tr': 'Türkçe', 'en': 'English'}
DEFAULT = 'tr'
PREFERENCES = 'preferences.json'
_current = DEFAULT


def set_language(code):
    global _current
    _current = code if code in LANGUAGES else DEFAULT
    return _current


def language():
    return _current


def tr(text, **values):
    """Translate Turkish source text; `values` fill {placeholders} after translation."""
    if _current == 'en':
        from .lang_en import EN
        text = EN.get(text, text)
    return text.format(**values) if values else text


def load_language(folder):
    try:
        data = json.loads((Path(folder) / PREFERENCES).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return DEFAULT
    code = data.get('language') if isinstance(data, dict) else None
    return code if code in LANGUAGES else DEFAULT


def save_language(folder, code):
    if code not in LANGUAGES:
        raise ValueError('Desteklenmeyen dil.')
    from .storage import atomic_write
    path = Path(folder) / PREFERENCES
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    data['language'] = code
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'))
