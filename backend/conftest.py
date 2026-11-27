import sys
from pathlib import Path

# Make ``app`` importable regardless of the directory from which pytest is run.
BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
