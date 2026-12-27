"""Exceptions raised by safetrim, and notes attached to a result.

Both read as plain English. ``code`` names the case, for programs that show their own text (such as the window).
"""

from __future__ import annotations


class SafetrimError(Exception):
    """Base class. The message is written for the person running the tool."""

    def __init__(self, message: str = "", code: str = "", detail: str = ""):
        super().__init__(message)
        self.code = code
        self.detail = detail  # the command, output or path the message is about


class TargetError(SafetrimError):
    """The folder cannot be trimmed (missing, unsupported layout, output in the way, ...)."""


class CheckError(SafetrimError):
    """A check fails on the untouched copy, does not depend on it, or gives different results per run."""


class Stopped(SafetrimError):
    """The caller asked to stop. Nothing is left behind."""

    def __init__(self) -> None:
        super().__init__("stopped, nothing was left behind", "stopped")


class Note(str):
    """A remark in :attr:`Result.notes`: a string that also knows its ``code`` and ``detail``."""

    code: str
    detail: str

    def __new__(cls, text: str, code: str = "", detail: str = "") -> "Note":
        self = super().__new__(cls, text)
        self.code, self.detail = code, detail
        return self
