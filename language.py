"""Interface language and locally stored operator preference. Project data stays independent."""
import itertools
import json
import locale
from pathlib import Path
import re
import sys
import tempfile
from functools import lru_cache
from string import Formatter

from lang_shell import ROWS as SHELL
from lang_frames import ROWS as FRAMES
from lang_scanner import ROWS as SCANNER
from lang_work import ROWS as WORK
from lang_imaging import ROWS as IMAGING

LANGUAGES = {"pl": "Polski", "en": "English", "de": "Deutsch", "es": "Español",
             "nl": "Nederlands", "fr": "Français"}
_INDEX = {code: index for index, code in enumerate(LANGUAGES)}
_language = "pl"


def current_language():
    return _language


def set_language(code):
    global _language
    if code not in LANGUAGES:
        raise ValueError(f"Unknown language: {code}")
    _language = code


def system_language():
    if sys.platform == "win32":
        import ctypes
        tag = ctypes.create_unicode_buffer(85)
        if ctypes.windll.kernel32.GetUserDefaultLocaleName(tag, len(tag)):
            return normalize(tag.value)
    if sys.platform == "darwin":
        import plistlib
        import subprocess
        try:
            result = subprocess.run(["/usr/bin/defaults", "export", "NSGlobalDomain", "-"],
                                    check=True, capture_output=True, timeout=3)
            for tag in plistlib.loads(result.stdout).get("AppleLanguages", []):
                code = tag.lower().replace("_", "-").split("-")[0]
                if code in LANGUAGES:
                    return code
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            pass
    return normalize(locale.getlocale()[0])


def normalize(tag):
    code = (tag or "").lower().replace("_", "-").split("-")[0]
    return code if code in LANGUAGES else "pl"


def load_preference(storage):
    try:
        code = json.loads((Path(storage) / "language.json").read_text(encoding="utf-8"))["language"]
        if code not in LANGUAGES:
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError):
        code = system_language()
    set_language(code)


def save_preference(storage, code):
    if code not in LANGUAGES:
        raise ValueError(f"Unknown language: {code}")
    path = Path(storage) / "language.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as handle:
            tmp = Path(handle.name)
            json.dump({"language": code}, handle)
        tmp.replace(path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
    set_language(code)


@lru_cache(maxsize=1)
def _catalog():
    catalog = {}
    for row in itertools.chain(SHELL, FRAMES, SCANNER, WORK, IMAGING):
        catalog.setdefault(row[0], row)
    return catalog


def tr(key, **values):
    row = _catalog().get(key)
    value = row[_INDEX[_language]] if row is not None else key
    return value.format(**values) if values else value


@lru_cache(maxsize=1)
def _patterns():
    entries = []
    for key in _catalog():
        if "{" not in key:
            continue
        parts = []
        names = set()
        fixed = 0
        for literal, name, _, _ in Formatter().parse(key):
            parts.append(re.escape(literal))
            fixed += len(literal)
            if name is not None:
                if not name.isidentifier():
                    break
                parts.append(f"(?P={name})" if name in names else f"(?P<{name}>.*?)")
                names.add(name)
        else:
            if names and fixed:
                entries.append((fixed, re.compile("".join(parts), re.DOTALL), key))
    return [(pattern, key) for _, pattern, key in sorted(entries, key=lambda x: -x[0])]


def translate_message(value):
    """Translate application diagnostics from local or remote backends, preserving embedded names/paths."""
    message = str(value)
    if _language == "pl" or not message:
        return message
    if message in _catalog():
        return tr(message)
    for pattern, key in _patterns():
        match = pattern.fullmatch(message)
        if match:
            fields = match.groupdict()
            for field in ("error", "reason", "exc", "detail"):
                if field in fields and fields[field] and fields[field] != message:
                    fields[field] = translate_message(fields[field])
            return tr(key, **fields)
    return message

