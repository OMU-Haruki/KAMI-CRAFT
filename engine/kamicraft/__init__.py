"""KAMI-CRAFT: turn a 3D model into a full-color papercraft template (PDF)."""

from .errors import KamiError
from .pipeline import Result, run
from .settings import Settings

__all__ = ["KamiError", "Result", "Settings", "run"]
__version__ = "0.1.0"
