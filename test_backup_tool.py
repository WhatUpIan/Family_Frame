"""Offline recovery drills. No credentials or gallery files from the host are used."""
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch
from zipfile import ZipFile
from zipfile import ZipInfo

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi.testclient import TestClient

from pilot.media import Gallery
import test_upgrade
from test_upgrade import bearer

CLI = Path(__file__).with_name("backup_tool.py")
if CLI.exists():
    import backup_tool as tool


def database(path, sql):
    path.parent.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(sql)


def volume(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


class Backups(unittest.TestCase):
    def setUp(self):
        self.assertTrue(CLI.is_file(), "A standalone offline backup command is required")
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.work/"private source #1"
        self.dest = self.work/"isolated restore"
        self.dest.mkdir()
        self.secret = secrets.token_urlsafe(32)
        self.archive = self.work/"independent.fbackup"
        self.registry = self.source/"households-v2"/"pilot.sqlite"
        self.home = secrets.token_hex(16)
        self.album = self.registry.parent/self.home/"photos.sqlite"
        self.original = self.source/"family.sqlite"
        self.token = secrets.token_urlsafe(36)
        schema = """
            CREATE TABLE photos(id TEXT, sender TEXT, caption TEXT, jpeg BLOB);
            CREATE TABLE inbox(message TEXT);
            CREATE TABLE removed(id TEXT, jpeg BLOB);
            CREATE TABLE business_photos(id TEXT, jpeg BLOB);
            INSERT INTO photos VALUES('key', 'Private family', 'do not print', x'1234');
            INSERT INTO inbox VALUES('queued');
            INSERT INTO removed VALUES('old', x'ffff');
            INSERT INTO business_photos VALUES('approved', x'3322');
        """
        database(self.original, schema)
        database(self.album, schema)
        database(self.registry, f"""
            CREATE TABLE homes(id TEXT PRIMARY KEY);
            CREATE TABLE accounts(principal TEXT);
            CREATE TABLE devices(home TEXT REFERENCES homes(id), name TEXT);
            INSERT INTO homes VALUES('{self.home}');
            INSERT INTO accounts VALUES('private@example.invalid');
            INSERT INTO devices VALUES('{self.home}', 'Downstairs');
        """)
        (self.source/"tv-token").write_bytes(self.token.encode()+b"\n")
        (self.source/".env").write_bytes(b"DO_NOT_COPY")
        (self.source/"before-2.5").mkdir()
        (self.source/"before-2.5"/"family.sqlite").write_bytes(b"Not a live database")

    def command(self, action, *args, succeed=True, password=None):
        password = password or self.secret
        proc = subprocess.run([sys.executable, "-B", CLI, action, "--archive", self.archive,
                               "--passphrase-stdin", *args], capture_output=True,
                              input=(password + "\n").encode(), timeout=45)
        report = (proc.stdout + proc.stderr).decode()
        for hidden in [self.secret, password, self.token, self.home, self.source.name,
                       "private@example.invalid", "do not print", "Traceback"]:
            self.assertNotIn(hidden, report)
        if succeed:
            self.assertEqual(proc.returncode, 0, report)
            return json.loads(proc.stdout)
        self.assertNotEqual(proc.returncode, 0, action)
        self.assertTrue(proc.stderr)

    def export(self):
        return tool.export_volume(self.source, self.archive, self.secret)

    def test_cli_verifies_an_independent_copy_and_restores_only_active_files(self):
        before = volume(self.source)
        exported = self.command("export", "--source", self.source)
        sealed = self.archive.read_bytes()
        for value in [self.token, self.secret, self.home, "Private family", "tv-token", "family.sqlite"]:
            self.assertNotIn(value.encode(), sealed)
        self.assertEqual(exported["databases"], 3)
        self.assertEqual(exported["households"], 2)
        self.assertEqual(exported["archive_sha256"], hashlib.sha256(sealed).hexdigest())
        self.archive = self.work/"independent verified copy"
        self.archive.write_bytes(sealed)
        verified = self.command("verify")
        restored = self.command("restore", "--target", self.dest)
        self.assertEqual(exported["archive_sha256"], verified["archive_sha256"])
        self.assertEqual(exported["archive_sha256"], restored["archive_sha256"])
        self.assertEqual(exported["created_utc"], verified["created_utc"])
        self.assertEqual(before, volume(self.source))
        self.assertEqual(set(volume(self.dest)), {
            "family.sqlite", "tv-token", "households-v2/pilot.sqlite",
            f"households-v2/{self.home}/photos.sqlite"})
        self.assertEqual((self.dest/"tv-token").read_bytes(), before["tv-token"])
        for path in [self.original, self.registry, self.album]:
            target = self.dest/path.relative_to(self.source)
            with closing(sqlite3.connect(path)) as a, closing(sqlite3.connect(target)) as b:
                self.assertEqual(list(a.iterdump()), list(b.iterdump()))
        if os.name != "nt":
            for path in self.dest.rglob("*"):
                self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_online_copy_captures_committed_wal_pages_and_excludes_an_open_transaction(self):
        with closing(sqlite3.connect(self.album)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("INSERT INTO inbox VALUES('durable')")
            writer.commit()
            writer.execute("INSERT INTO inbox VALUES('not committed')")
            self.assertTrue(Path(str(self.album)+"-wal").exists())
            self.export()
            self.assertTrue(writer.in_transaction)
            writer.rollback()
        tool.restore_volume(self.archive, self.dest, self.secret)
        with closing(sqlite3.connect(self.dest/self.album.relative_to(self.source))) as db:
            self.assertEqual(db.execute("SELECT message FROM inbox ORDER BY rowid").fetchall(),
                             [("queued",), ("durable",)])

    def test_closed_wal_source_gains_no_journals_or_shared_memory(self):
        with closing(sqlite3.connect(self.album)) as writer, writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            writer.execute("INSERT INTO inbox VALUES('already checkpointed')")
        before = volume(self.source)
        self.assertFalse(Path(str(self.album)+"-wal").exists())
        self.export()
        self.assertEqual(set(volume(self.source)), set(before))
        self.assertEqual(volume(self.source), before)
        tool.restore_volume(self.archive, self.dest, self.secret)
        with closing(sqlite3.connect(self.dest/self.album.relative_to(self.source))) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM inbox").fetchone()[0], 2)

    def test_neither_aliases_nor_unsuitable_temporary_storage_write_to_the_volume(self):
        before = volume(self.source)
        self.archive = self.dest/".."/self.source.name/"unwanted"
        with self.assertRaises(tool.BackupError):
            self.export()
        self.assertEqual(volume(self.source), before)
        self.archive = self.work/"safe"
        with patch.object(tempfile, "tempdir", str(self.source)), self.assertRaises(tool.BackupError):
            self.export()
        self.assertEqual(volume(self.source), before)

    def test_wrong_secret_tamper_and_truncation_fail_before_unpacking(self):
        self.export()
        sealed = self.archive.read_bytes()
        with patch.object(ZipFile, "__init__", side_effect=AssertionError("Parsed unauthenticated bytes")):
            with self.assertRaises(tool.BackupError):
                tool.verify_archive(self.archive, self.secret + "x")
            for tampered in [sealed[:-5], sealed + b"extra", sealed[:10],
                             sealed[:90] + bytes([sealed[90] ^ 1]) + sealed[91:]]:
                self.archive.write_bytes(tampered)
                with self.assertRaises(tool.BackupError):
                    tool.restore_volume(self.archive, self.dest, self.secret)
                self.assertEqual(list(self.dest.iterdir()), [])
        self.archive.write_bytes(sealed)
        self.command("verify", succeed=False, password=self.secret + "y")

    def test_existing_or_unsafe_destinations_are_never_overwritten(self):
        self.archive.write_bytes(b"previous backup")
        self.command("export", "--source", self.source, succeed=False)
        self.assertEqual(self.archive.read_bytes(), b"previous backup")
        self.archive = self.source/"stored-on-source.fbackup"
        self.command("export", "--source", self.source, succeed=False)
        self.assertFalse(self.archive.exists())
        self.archive = self.work/"safe.fbackup"
        self.export()
        previous = self.dest/".keep"
        previous.write_bytes(b"only copy")
        self.command("restore", "--target", self.dest, succeed=False)
        self.assertEqual(volume(self.dest), {".keep": b"only copy"})
        before = volume(self.source)
        self.command("restore", "--target", self.source, succeed=False)
        self.assertEqual(volume(self.source), before)

    def test_incomplete_or_corrupt_data_cannot_be_published_as_verified(self):
        for path in [self.original, self.registry, self.album, self.source/"tv-token"]:
            raw = path.read_bytes()
            for damage in ["missing", "broken"]:
                if damage == "missing":
                    path.unlink()
                else:
                    path.write_bytes(b"broken")
                with self.subTest(file=path.name, problem=damage), self.assertRaises(tool.BackupError):
                    self.export()
                self.assertFalse(self.archive.exists())
                path.write_bytes(raw)
        with closing(sqlite3.connect(self.registry)) as db, db:
            db.execute("INSERT INTO devices VALUES('absent', 'Mismatched')")
        with self.assertRaises(tool.BackupError):
            self.export()
        self.assertFalse(self.archive.exists())

    def test_source_changes_during_copy_do_not_publish_a_mixed_snapshot(self):
        connect = sqlite3.connect
        path = self.original

        class ConcurrentReader(sqlite3.Connection):
            wrote = False

            def backup(self, *args, **kwargs):
                super().backup(*args, **kwargs)
                if not ConcurrentReader.wrote:
                    with closing(connect(path)) as other, other:
                        other.execute("UPDATE photos SET caption='changed' WHERE id='key'")
                    ConcurrentReader.wrote = True

        def open_connection(*args, **kwargs):
            return connect(*args, factory=ConcurrentReader, **kwargs)

        with patch.object(sqlite3, "connect", side_effect=open_connection), self.assertRaises(tool.BackupError):
            self.export()
        self.assertTrue(ConcurrentReader.wrote)
        self.assertFalse(self.archive.exists())

    def test_interrupted_publication_never_overwrites_a_late_file(self):
        old = self.work/"old"
        old.write_bytes(b"previous")
        method = "rename" if os.name == "nt" else "link"
        publish = getattr(os, method)

        def concurrent_link(src, dst, *args, **kwargs):
            if Path(dst) == self.archive:
                self.archive.write_bytes(old.read_bytes())
            return publish(src, dst, *args, **kwargs)

        with patch.object(os, method, side_effect=concurrent_link), self.assertRaises(tool.BackupError):
            self.export()
        self.assertEqual(self.archive.read_bytes(), b"previous")

    def test_interrupted_restore_unwinds_only_the_files_it_created(self):
        self.export()
        method = "rename" if os.name == "nt" else "link"
        publish = getattr(os, method)

        def interrupted(src, dst, *args, **kwargs):
            if Path(dst) == self.dest/"tv-token":
                (self.dest/"tv-token").write_bytes(b"created independently")
            return publish(src, dst, *args, **kwargs)

        with patch.object(os, method, side_effect=interrupted), self.assertRaises(tool.BackupError):
            tool.restore_volume(self.archive, self.dest, self.secret)
        self.assertEqual(volume(self.dest), {"tv-token": b"created independently"})
        self.assertFalse((self.dest/"households-v2").exists())

    def test_cli_rejects_password_arguments_and_weak_or_unconfirmed_input(self):
        proc = subprocess.run([sys.executable, "-B", CLI, "verify", "--archive", self.archive,
                               "--passphrase", self.secret], capture_output=True, timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn(self.secret.encode(), proc.stdout + proc.stderr)
        self.command("export", "--source", self.source, password="short", succeed=False)
        self.assertFalse(self.archive.exists())
        self.command("export", "--source", self.source, password=self.secret + "\nsecond line", succeed=False)
        self.assertFalse(self.archive.exists())

    def test_wrong_independent_receipt_stops_a_valid_but_unintended_restore(self):
        receipt = self.command("export", "--source", self.source)
        self.archive = self.work/"another.fbackup"
        second = self.command("export", "--source", self.source)
        self.assertNotEqual(receipt["archive_sha256"], second["archive_sha256"])
        self.command("verify", "--expect-sha256", second["archive_sha256"].upper())
        self.command("restore", "--target", self.dest, "--expect-sha256",
                     receipt["archive_sha256"], succeed=False)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_authenticated_archives_still_need_safe_paths_and_matching_inventory(self):
        self.export()
        sealed = self.archive.read_bytes()
        self.assertTrue(sealed.startswith(b"FRAMELEE\x01"))
        header = sealed[:37]
        key = Scrypt(salt=header[9:25], length=32, n=2**16, r=8, p=2).derive(self.secret.encode())
        plain = AESGCM(key).decrypt(header[25:], sealed[37:], header)
        with ZipFile(io.BytesIO(plain)) as saved:
            entries = {p: saved.read(p) for p in saved.namelist()}
        for case in ("path", "manifest", "token", "incomplete", "symlink"):
            changed = dict(entries)
            if case == "path":
                changed["../outside"] = b"never write this"
            elif case == "manifest":
                meta = json.loads(changed["manifest.json"])
                meta["files"]["family.sqlite"]["rows"]["photos"] += 1
                changed["manifest.json"] = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode()
            elif case == "token":
                changed["tv-token"] = secrets.token_urlsafe(36).encode()
            elif case == "incomplete":
                del changed["family.sqlite"]
            temporary = io.BytesIO()
            with ZipFile(temporary, "w") as z:
                for name, data in changed.items():
                    if case == "symlink" and name == "tv-token":
                        name = ZipInfo(name)
                        name.create_system = 3
                        name.external_attr = 0o120777 << 16
                    z.writestr(name, data)
            nonce = secrets.token_bytes(12)
            new_header = header[:25] + nonce
            self.archive.write_bytes(new_header + AESGCM(key).encrypt(nonce, temporary.getvalue(), new_header))
            with self.subTest(case=case), self.assertRaises(tool.BackupError):
                tool.restore_volume(self.archive, self.dest, self.secret)
            self.assertFalse((self.work/"outside").exists())
            self.assertEqual(list(self.dest.iterdir()), [])

    def test_restart_drill_preserves_the_original_roku_account_session_and_paired_tv(self):
        fixture = test_upgrade.InPlace()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        old = TestClient(fixture.build(), base_url="https://example.org/manage/", headers={"X-Frame":"portal"})
        self.addCleanup(old.close)
        signup = old.post("homes", headers=fixture.admin, json={"name":"Pine", "number":fixture.other})
        invite = signup.json()["code"]
        old.post("login", json={"password":invite}).raise_for_status()
        login = dict(email="pine@example.org", password=secrets.token_urlsafe(24))
        old.post("register", json=login).raise_for_status()
        original_session = old.cookies.get("ff24")
        home = old.get("account", headers=fixture.admin).json()["homes"][1]["id"]
        gallery = Gallery(fixture.root/"households-v2"/home)
        gallery.save(b"stored JPEG", "Taylor", "Original caption")
        code = old.post("pair/start").json()
        old.post("pair/approve", json={"code":code["code"], "name":"Den"}).raise_for_status()
        display = bearer(old.post("pair/poll", headers=bearer(code["secret"])).json()["token"])
        slides = old.get("slides", headers=display).json()
        tool.export_volume(fixture.root, self.archive, self.secret)
        tool.restore_volume(self.archive, self.dest, self.secret)
        with patch.dict(os.environ, FRAME_DIR=str(self.dest)):
            app = fixture.build()
            restored = TestClient(app, base_url="https://example.org/manage/", headers={"X-Frame":"portal"})
            self.addCleanup(restored.close)
            feed = restored.get("https://example.org/feed", headers=fixture.tv)
            self.assertEqual(len(feed.json()["photos"]), 100)
            self.assertEqual(restored.get("slides", headers=display).json(), slides)
            self.assertEqual(restored.get("account", headers=display).status_code, 403)
            profile = restored.get("profile", headers={"cookie":"ff24="+original_session})
            self.assertEqual(profile.json()["email"], login["email"])
            restored.post("login", json=login).raise_for_status()
            self.assertEqual(restored.get("account").json()["devices"][0]["name"], "Den")
            image = restored.get("image/" + slides["photos"][0]["id"], headers=display)
            self.assertEqual(image.content, b"stored JPEG")
            self.assertEqual(fixture.rows(self.dest), fixture.before)
