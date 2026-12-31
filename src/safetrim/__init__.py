"""safetrim: make a packaged Python app smaller, and check that it still runs.

>>> import safetrim
>>> result = safetrim.trim("dist/MyApp", "dist/MyApp-slim")   # doctest: +SKIP
>>> result.saved                                              # doctest: +SKIP
"""

__version__ = "1.1.0"

from .core import Result, restore, scan, spec_snippet, trim
from .errors import CheckError, SafetrimError, Stopped, TargetError
from .runner import Check

__all__ = ["trim", "scan", "restore", "spec_snippet", "Check", "Result", "SafetrimError", "CheckError", "TargetError", "Stopped"]
