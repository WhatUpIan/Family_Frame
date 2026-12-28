"""A delayed commit during MMS ingestion must not interrupt a slideshow."""
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from pilot import media, slides


class ConcurrentIntake(unittest.TestCase):
    def test_poll_survives_a_slow_photo_commit(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        gallery = media.Gallery(folder)
        gallery.save(b"still","Ana","Before")
        waiting = threading.Event()
        def feed():
            waiting.set()
            return slides.listing(gallery,False,screen="legacy")
        with ThreadPoolExecutor(max_workers=1) as pool, closing(gallery.connect()) as writer:
            writer.execute("BEGIN EXCLUSIVE")
            writer.execute("INSERT INTO photos VALUES(?,?,?,?)", ("1"*48,"Ren","After",b"next"))
            result = pool.submit(feed)
            self.assertTrue(waiting.wait(1))
            # Model a journal flush on a busy disk that exceeds the old 2s wait.
            threading.Event().wait(2.2)
            writer.commit()
            self.assertEqual([p["caption"] for p in result.result(timeout=5)["photos"]],["After","Before"])
