import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class StorageSafety(unittest.TestCase):
    def test_reserve_includes_other_homes_not_previous_snapshots(self):
        from pilot import capacity
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            other = path / "households-v2" / "other" / "photos.sqlite"
            other.parent.mkdir(parents=True)
            old = path / "before-portal" / "family.sqlite"
            old.parent.mkdir()
            for dbfile in (path / "family.sqlite", path / "households-v2" / "pilot.sqlite", other, old):
                dbfile.write_bytes(b"x" * 100)
            for gallery in [SimpleNamespace(db=path / "family.sqlite"), SimpleNamespace(db=other)]:
                with patch.object(capacity.shutil, "disk_usage") as usage:
                    usage.return_value.free = 64 * 1024 ** 2 + 300 + 100
                    self.assertTrue(capacity.available(gallery, 50))
                    self.assertFalse(capacity.available(gallery, 51))
                    usage.side_effect = OSError("Unavailable")
                    self.assertFalse(capacity.available(gallery, 1))
