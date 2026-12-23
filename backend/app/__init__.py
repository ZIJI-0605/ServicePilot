"""ServicePilot backend application package."""

__version__ = "2.0.0"

# Local, git-ignored wheels for PostgreSQL drivers can be vendored in .deps when
# the host has restricted package installation. A normal virtualenv does not
# need this block.
from pathlib import Path as _Path
import sys as _sys

_deps = _Path(__file__).resolve().parents[2] / ".deps"
if _deps.exists() and str(_deps) not in _sys.path:
    _sys.path.insert(0, str(_deps))
