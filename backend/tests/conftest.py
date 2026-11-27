import os
import tempfile
from pathlib import Path

import pytest

# Keep any accidental app import out of the working tree's default database.
if not os.environ.get("PODRIFT_DB"):
    _dir = tempfile.mkdtemp(prefix="podrift-pytest-")
    os.environ["PODRIFT_DB"] = str(Path(_dir) / "pytest.db")
