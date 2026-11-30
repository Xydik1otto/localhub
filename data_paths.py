"""Shared storage location, resolved before application modules are imported."""
import os
from pathlib import Path

DATA = Path(os.environ.get("LOCALHUB_DATA_DIR") or Path.home() / "localhub" / "data").expanduser().resolve()
