"""Add the portal without moving, replacing or issuing new credentials for the original household."""
import logging
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

LOG = logging.getLogger("uvicorn.error")


def protect(root, token):
    source = root / "family.sqlite"
    target = root / "before-portal"
    if target.exists():
        if not (target / "family.sqlite").is_file() or not (target / "tv-token").is_file():
            raise RuntimeError("Incomplete snapshot")
        return
    if shutil.disk_usage(root).free < source.stat().st_size + 64 * 1024**2:
        raise RuntimeError("Insufficient snapshot space")
    stage = Path(tempfile.mkdtemp(prefix=".preflight-", dir=root))
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, \
             closing(sqlite3.connect(stage / "family.sqlite")) as dest:
            src.backup(dest)
            if dest.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RuntimeError("Snapshot damaged")
            for table in ("photos", "inbox"):
                query = "SELECT count(*) FROM " + table
                if src.execute(query).fetchone() != dest.execute(query).fetchone():
                    raise RuntimeError("Snapshot mismatch")
        shutil.copyfile(root / "tv-token", stage / "tv-token")
        if (stage / "tv-token").read_text().strip() != token:
            raise RuntimeError("Snapshot token mismatch")
        stage.rename(target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def snapshot(root, token, version):
    target = root / ("before-"+version)
    if target.is_dir():
        if not (target / "complete").is_file():
            raise RuntimeError("Incomplete snapshot")
        return
    sources = [root / "family.sqlite", *(root / "households-v2").rglob("*.sqlite")]
    if shutil.disk_usage(root).free < sum(s.stat().st_size for s in sources) + 64 * 1024**2:
        raise RuntimeError("Insufficient snapshot space")
    stage = Path(tempfile.mkdtemp(prefix=".snapshot-", dir=root))
    try:
        for source in sources:
            path = stage / source.relative_to(root)
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True)) as src, \
                 closing(sqlite3.connect(path)) as dest:
                src.backup(dest)
                if dest.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise RuntimeError("Snapshot integrity check failed")
                for table in ("photos","inbox","homes","senders","removed","devices","accounts","overrides","styles","spare_numbers","original_owner"):
                    if src.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                        sql = "SELECT count(*) FROM " + table
                        if src.execute(sql).fetchone() != dest.execute(sql).fetchone():
                            raise RuntimeError("Snapshot row count mismatch")
        if (root / "tv-token").read_text().strip() != token:
            raise RuntimeError("TV token mismatch")
        shutil.copy(root / "tv-token", stage / "tv-token")
        (stage / "complete").touch()
        stage.rename(target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def attach(app, root, password):
    if os.getenv("FRAME_PORTAL", "on") == "off":
        return
    try:
        from pilot.app import build
        root = root.resolve()
        original = app.state.gallery
        directory = root / "households-v2"
        # Even an original-only registry holds credentials and sender removals.
        established = directory.exists() or (root / "before-2.5" / "complete").is_file()
        if established and not (directory / "pilot.sqlite").is_file():
            raise RuntimeError("Missing household registry")
        protect(root, original.config["token"])
        snapshot(root, original.config["token"], "2.5")
        directory.mkdir(mode=0o700, exist_ok=True)
        portal = build(original=original, storage=directory, password=password)
        app.mount("/manage", portal)
        app.state.portal = portal
        LOG.info("Family Frame portal ready. Original gallery retained.")
    except Exception as exc:
        app.state.portal_failed = True
        LOG.error("Portal unavailable (%s). Original TV reads continue. Check storage.", type(exc).__name__)
