"""Reserve space for a verified snapshot of all live galleries before a web upload."""
import shutil
from pathlib import Path

RESERVE = 64 * 1024**2


def live_bytes(root):
    root = Path(root)
    files = [root / "family.sqlite", *(root / "households-v2").rglob("*.sqlite")]
    if (root / "pilot.sqlite").is_file():  # Standalone development install.
        files = root.rglob("*.sqlite")
    return sum(source.stat().st_size for source in files if source.is_file())


def available(gallery, incoming_bytes):
    try:
        db = gallery.db
        root = db.parent if db.name == "family.sqlite" else db.parent.parent
        if root.name == "households-v2":
            root = root.parent
        return shutil.disk_usage(root).free >= RESERVE + live_bytes(root) + 2 * incoming_bytes
    except OSError:
        return False
