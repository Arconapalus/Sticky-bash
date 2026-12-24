"""Locale helpers for the UTF-8 terminal and child shell."""

from __future__ import annotations

import locale
from typing import Final

_UTF8_CANDIDATES: Final = (
    "C.UTF-8",
    "C.utf8",
    "en_US.UTF-8",
    "UTF-8",
)


def _uses_utf8() -> bool:
    try:
        codeset = locale.nl_langinfo(locale.CODESET)
    except (AttributeError, ValueError):
        codeset = locale.getpreferredencoding(False)
    return "utf" in codeset.lower()


def find_utf8_locale() -> str:
    """Return an installed UTF-8 locale, preferring C.UTF-8."""

    saved = locale.setlocale(locale.LC_CTYPE)
    try:
        for candidate in _UTF8_CANDIDATES:
            try:
                locale.setlocale(locale.LC_CTYPE, candidate)
            except locale.Error:
                continue
            return candidate
    finally:
        try:
            locale.setlocale(locale.LC_CTYPE, saved)
        except locale.Error:
            pass
    # If the platform exposes no compiled UTF-8 locale, still avoid sending
    # the child an explicit plain-C locale.  Python itself uses UTF-8 mode on
    # modern POSIX systems.
    return "C.UTF-8"


def activate_utf8_locale() -> None:
    """Activate a UTF-8 locale for curses, even if the launcher inherited C."""

    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    if _uses_utf8():
        return
    candidate = find_utf8_locale()
    try:
        locale.setlocale(locale.LC_ALL, candidate)
    except locale.Error:
        pass
