"""Compatibility entry point: ``uvicorn main:app``.

B10 moved the application assembly and all HTTP routes into
:mod:`qsmith.app`; this module deliberately keeps no business logic.
"""

from qsmith.app import app

__all__ = ["app"]
