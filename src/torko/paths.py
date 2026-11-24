"""The folders of the repository. Every module reads its file paths from here, not from its own place on disk."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]   # src/torko/paths.py -> the repository root
