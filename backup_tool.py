"""Offline export, verification and restore for the integrated Framelee volume.

No web app import, login, network client, scheduled work or production defaults.
See docs/backup-restore.md for operator procedures and the versioned file format.
"""
import argparse
from contextlib import ExitStack, closing, contextmanager, suppress
from datetime import datetime, timezone
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import warnings
from zipfile import BadZipFile, ZipFile, ZIP_STORED

from cryptography.exceptions import InvalidTag, UnsupportedAlgorithm
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"FRAMELEE\x01"
SALT, NONCE, TAG = 16, 12, 16
BLOCK = 1024 * 1024
LIMIT = 63 * 1024**3  # Below the single-message limit for GCM.
REGISTRY = "households-v2/pilot.sqlite"
REQUIRED = {"tv-token", "family.sqlite", REGISTRY}
GALLERY = re.compile(r"households-v2/([a-f0-9]{32})/photos[.]sqlite")
STAMP = "%Y-%m-%dT%H:%M:%SZ"


class BackupError(Exception):
    """Only fixed, operator-safe diagnostics belong here."""


@contextmanager
def _safe_errors():
    try:
        yield
    except InvalidTag:
        raise BackupError("Archive authentication failed. Check the passphrase and file.") from None
    except sqlite3.Error:
        raise BackupError("SQLite could not read or verify every database. Check the volume and retry.") from None
    except OSError:
        raise BackupError("File operation failed. Check locations, space and permissions.") from None
    except (BadZipFile, ValueError, TypeError, KeyError, OverflowError, RecursionError, EOFError):
        raise BackupError("Unsupported or damaged backup data.") from None
    except (UnsupportedAlgorithm, MemoryError):
        raise BackupError("Encryption support or memory is unavailable.") from None


def _directory(path):
    normalized = Path(os.path.abspath(path))
    if not path.is_dir() or path.resolve(strict=True) != normalized or path.is_symlink() or path.is_junction():
        raise BackupError("Use an existing directory without links or junctions.")
    return normalized


def _file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or path.is_junction() or info.st_nlink != 1:
        raise BackupError("Expected a regular, unlinked data file.")
    return info


def _inventory(root):
    portal = _directory(root/"households-v2")
    names = set(REQUIRED)
    for entry in portal.iterdir():
        if entry.is_dir():
            _directory(entry)
            name = f"households-v2/{entry.name}/photos.sqlite"
            if not GALLERY.fullmatch(name):
                raise BackupError("Unrecognized household folder. Review the volume layout.")
            names.add(name)
    expected = {root/name for name in names if name.endswith(".sqlite")}
    found = set(root.glob("*.sqlite")) | set(portal.rglob("*.sqlite"))
    if expected != found:
        raise BackupError("Missing or unexpected active database. Review the volume layout.")
    result = {}
    for name in sorted(names):
        info = _file(root/name)
        sidecars = set()
        if name.endswith(".sqlite"):
            for ext in ("-wal", "-shm", "-journal"):
                path = root/(name + ext)
                if os.path.lexists(path):
                    _file(path)
                    sidecars.add(ext)
            if ("-wal" in sidecars) != ("-shm" in sidecars):
                raise BackupError("Incomplete SQLite WAL files. Check the source and retry.")
        result[name] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, sidecars)
    return result


def _token(path):
    with path.open("rb") as source:
        data = source.read(4097)
    if len(data) > 4096 or not re.fullmatch(rb"[!-~]{40,}", data.strip()):
        raise BackupError("The original TV credential is missing or malformed.")
    return data


@contextmanager
def _reader(path, *, snapshot=False):
    # An immutable connection is appropriate only for a finished private copy.
    # The live reader must account for committed pages still in the WAL.
    suffix = "?mode=ro&immutable=1" if snapshot else "?mode=ro"
    with closing(sqlite3.connect(path.as_uri() + suffix, uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        yield db


def _counts(db, name):
    tables = [t for t, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")]
    required = {"homes", "accounts", "devices"} if name == REGISTRY else {"photos", "inbox"}
    if not required.issubset(tables):
        raise BackupError("A database lacks required Framelee tables.")
    result = {}
    for table in tables:
        quoted = '"' + table.replace('"', '""') + '"'
        result[table] = db.execute("SELECT count(*) FROM " + quoted).fetchone()[0]
    return result


def _snapshot(root, stage):
    inventory = _inventory(root)
    token = _token(root/"tv-token")
    if sum(v[2] for v in inventory.values()) >= LIMIT:
        raise BackupError("Volume exceeds the size supported by this archive version.")
    with ExitStack() as stack:
        sources = {}
        for name in inventory:
            if not name.endswith(".sqlite"):
                continue
            path = root/name
            with path.open("rb") as f:
                wal_mode = f.read(20)[18:] == b"\x02\x02"
            if wal_mode and "-wal" not in inventory[name][-1]:
                # A cleanly closed WAL database has no companion files. Even mode=ro
                # may create them. Let SQLite open a private copy in that case only.
                work = stack.enter_context(tempfile.TemporaryDirectory(dir=stage))
                path = shutil.copyfile(path, Path(work)/"checkpoint.sqlite")
            sources[name] = stack.enter_context(_reader(path))

        def versions():
            return [db.execute("PRAGMA data_version").fetchone() for db in sources.values()]

        def progress(status, remaining, total):
            if time.monotonic() > deadline:
                raise BackupError("SQLite backup timed out. Retry during a quiet period.")

        before = versions()
        for name, db in sources.items():
            path = stage/name
            path.parent.mkdir(parents=True, exist_ok=True)
            deadline = time.monotonic() + 900
            with closing(sqlite3.connect(path)) as dest:
                db.backup(dest, pages=256, progress=progress, sleep=.05)
                if _counts(db, name) != _counts(dest, name):
                    raise BackupError("Row counts changed. Retry during a quiet period.")
        if versions() != before or inventory != _inventory(root) or token != _token(root/"tv-token"):
            raise BackupError("Volume changed during the copy. Retry during a quiet period.")
    (stage/"tv-token").write_bytes(token)


def _manifest(root, created):
    files = {}
    _token(root/"tv-token")
    for name in _inventory(root):
        path = root/name
        with path.open("rb") as f:
            files[name] = {"size": path.stat().st_size, "sha256": hashlib.file_digest(f, "sha256").hexdigest()}
        if name.endswith(".sqlite"):
            with _reader(path, snapshot=True) as db:
                if (db.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",) or
                        db.execute("PRAGMA foreign_key_check").fetchone() is not None):
                    raise BackupError("SQLite integrity or foreign-key checks failed.")
                files[name]["rows"] = _counts(db, name)
                if name == REGISTRY:
                    registered = {k for k, in db.execute("SELECT id FROM homes")}
    galleries = {m[1] for name in files if (m := GALLERY.fullmatch(name))}
    if registered != galleries:
        raise BackupError("Registered households and gallery files do not match.")
    return dict(version=1, created_utc=created, files=files)


def _canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _check_secret(secret):
    if len(secret.strip()) < 16 or len(secret) > 1024 or re.search(r"[\0\r\n]", secret):
        raise BackupError("Use one passphrase of 16 to 1024 characters.")


def _cipher(secret, header, tag=None):
    _check_secret(secret)
    salt = header[len(MAGIC):len(MAGIC)+SALT]
    key = Scrypt(salt=salt, length=32, n=2**16, r=8, p=2).derive(secret.encode("utf-8"))
    aes = Cipher(algorithms.AES(key), modes.GCM(header[-NONCE:], tag))
    stream = aes.encryptor() if tag is None else aes.decryptor()
    stream.authenticate_additional_data(header)
    return stream


def _seal(stage, archive, secret, created):
    manifest = _manifest(stage, created)
    header = MAGIC + secrets.token_bytes(SALT + NONCE)
    cipher = _cipher(secret, header)

    # zipfile supports non-seekable writers. Only ciphertext reaches the output directory.
    class Writer:
        def write(self, chunk):
            if out.tell() + len(chunk) + TAG > LIMIT:
                raise BackupError("Archive exceeds the supported size.")
            out.write(cipher.update(chunk))
            return len(chunk)

        def flush(self):
            out.flush()

    with archive.open("xb") as out:
        archive.chmod(0o600)
        out.write(header)
        with ZipFile(Writer(), "w", compression=ZIP_STORED) as packed:
            packed.writestr("manifest.json", _canonical(manifest))
            for name in manifest["files"]:
                packed.write(stage/name, name)
        out.write(cipher.finalize())
        out.write(cipher.tag)
        out.flush()
        os.fsync(out.fileno())


def _authenticate(archive, secret, clear):
    with archive.open("rb") as f:
        length = os.fstat(f.fileno()).st_size
        header = f.read(len(MAGIC) + SALT + NONCE)
        if not header.startswith(MAGIC) or not len(header) + TAG < length <= LIMIT:
            raise BackupError("Unsupported or incomplete archive.")
        f.seek(-TAG, os.SEEK_END)
        tag = f.read(TAG)
        cipher = _cipher(secret, header, tag)
        digest = hashlib.sha256(header)
        f.seek(len(header))
        remaining = length - len(header) - TAG
        while remaining:
            payload = f.read(min(remaining, BLOCK))
            if not payload:
                raise BackupError("The archive was truncated.")
            digest.update(payload)
            clear.write(cipher.update(payload))
            remaining -= len(payload)
        clear.write(cipher.finalize())
        if f.read(TAG + 1) != tag:
            raise BackupError("The archive changed while it was being read.")
        digest.update(tag)
        clear.seek(0)
        return digest.hexdigest()


def _unpack(clear, stage):
    with ZipFile(clear) as packed:
        names = set(packed.namelist())
        if not REQUIRED | {"manifest.json"} <= names or len(names) != len(packed.infolist()):
            raise BackupError("The archive contains missing or duplicate entries.")
        for entry in packed.infolist():
            name = entry.filename
            if (stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG) or
                    entry.orig_filename != name or entry.compress_type != ZIP_STORED or
                    entry.compress_size != entry.file_size or entry.flag_bits & 1 or
                    not (name in REQUIRED or name == "manifest.json" or GALLERY.fullmatch(name))):
                raise BackupError("The archive contains an unsupported entry.")
        if packed.getinfo("manifest.json").file_size > BLOCK:
            raise BackupError("Invalid inventory size.")
        raw = packed.read("manifest.json")
        created = json.loads(raw)["created_utc"]
        if datetime.strptime(created, STAMP).strftime(STAMP) != created:
            raise BackupError("Invalid backup date.")
        for name in names - {"manifest.json"}:
            path = stage/name
            path.parent.mkdir(parents=True, exist_ok=True)
            with packed.open(name) as src, path.open("xb") as dst:
                path.chmod(0o600)
                shutil.copyfileobj(src, dst, BLOCK)
                dst.flush()
                os.fsync(dst.fileno())
    manifest = _manifest(stage, created)
    if _canonical(manifest) != raw:
        raise BackupError("Backup file hashes, sizes or table counts do not match.")
    return manifest


def _publish_new(source, destination):
    # No replacement, even if a file appears after the initial preflight.
    # Windows rename refuses an existing path. POSIX rename would overwrite it.
    if os.name == "nt":
        os.rename(source, destination)
    else:
        os.link(source, destination)


def _publish_restore(stage, target, names):
    if set(target.iterdir()) != {stage}:
        raise BackupError("The restore directory has changed. Nothing was published.")
    dirs, files = {}, {}
    try:
        for name in sorted(names, key=lambda value: (value == "tv-token", value)):
            if name.startswith("households-v2/"):
                folder = target/"households-v2"
                if folder not in dirs:
                    folder.mkdir(mode=0o700)
                    dirs[folder] = folder.lstat()
                if GALLERY.fullmatch(name):
                    folder = (target/name).parent
                    folder.mkdir(mode=0o700)
                    dirs[folder] = folder.lstat()
            original = (stage/name).lstat()
            _publish_new(stage/name, target/name)
            files[target/name] = original
    except BaseException:
        # Only unwind files created by this invocation. Leave any replacements in place.
        for path, original in reversed(files.items()):
            with suppress(OSError):
                current = path.lstat()
                if os.path.samestat(current, original) and current.st_mtime_ns == original.st_mtime_ns:
                    path.unlink()
        for folder, original in reversed(dirs.items()):
            with suppress(OSError):
                if os.path.samestat(folder.lstat(), original):
                    folder.rmdir()
        raise


def _verify(archive, secret, target=None, expect_sha256=None):
    _file(archive)
    with tempfile.TemporaryFile() as clear:
        digest = _authenticate(archive, secret, clear)
        if expect_sha256 is not None and expect_sha256.lower() != digest:
            raise BackupError("Archive SHA-256 differs from the expected export receipt.")
        # Nothing parses the ZIP or writes into a restore target until GCM has finalized.
        with tempfile.TemporaryDirectory(dir=target, prefix=".framelee-check-") as directory:
            stage = Path(directory)
            meta = _unpack(clear, stage)
            if target is not None:
                _publish_restore(stage, target, meta["files"])
    return dict(created_utc=meta["created_utc"], archive_sha256=digest,
                databases=len(meta["files"])-1, households=len(meta["files"])-2)


def export_volume(source, archive, secret):
    with _safe_errors():
        _check_secret(secret)
        root = _directory(Path(source))
        archive = Path(archive)
        archive = _directory(archive.parent)/archive.name
        if root in archive.parents or os.path.lexists(archive):
            raise BackupError("Choose a new archive path outside the live volume.")
        if Path(tempfile.gettempdir()).resolve().is_relative_to(root):
            raise BackupError("Choose a private temporary directory outside the live volume.")
        created = datetime.now(timezone.utc).strftime(STAMP)
        with tempfile.TemporaryDirectory(dir=archive.parent, prefix=".framelee-export-") as output:
            sealed = Path(output)/"sealed"
            with tempfile.TemporaryDirectory(prefix=".framelee-snapshot-") as work:
                stage = Path(work)
                _snapshot(root, stage)
                _seal(stage, sealed, secret, created)
            result = _verify(sealed, secret)
            _publish_new(sealed, archive)
        return result


def verify_archive(archive, secret, expect_sha256=None):
    with _safe_errors():
        return _verify(Path(archive), secret, expect_sha256=expect_sha256)


def restore_volume(archive, target, secret, expect_sha256=None):
    with _safe_errors():
        target = _directory(Path(target))
        if any(target.iterdir()):
            raise BackupError("Restore requires an empty directory. No existing data will be overwritten.")
        return _verify(Path(archive), secret, target, expect_sha256)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes unknown arguments, including an accidental pasted secret.
        self.exit(2, "Invalid arguments. Run backup_tool.py --help. Never pass secrets as arguments.\n")


def _password(args):
    if args.passphrase_stdin:
        if sys.stdin.isatty():
            raise BackupError("Use a protected pipe or omit --passphrase-stdin for a hidden prompt.")
        return sys.stdin.buffer.read(4099).decode("utf-8").removesuffix("\n").removesuffix("\r")
    if not sys.stdin.isatty():
        raise BackupError("Use a terminal or a protected pipe with --passphrase-stdin.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        phrase = getpass.getpass("Backup passphrase: ")
        if args.action == "export" and phrase != getpass.getpass("Confirm passphrase: "):
            raise BackupError("Passphrases did not match.")
        return phrase


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    options = parser.add_subparsers(dest="action", required=True)
    for action, purpose in [("export", "Create and verify a new encrypted backup"),
                            ("verify", "Authenticate the archive and check its contents"),
                            ("restore", "Validate and restore into an existing empty directory")]:
        command = options.add_parser(action, help=purpose, allow_abbrev=False)
        command.add_argument("--archive", type=Path, required=True)
        command.add_argument("--passphrase-stdin", action="store_true", help="Read a single UTF-8 line from a pipe")
        if action == "export":
            command.add_argument("--source", type=Path, required=True, help="Integrated FRAME_DIR")
        else:
            command.add_argument("--expect-sha256", help="Require the matching archive digest from an export receipt")
        if action == "restore":
            command.add_argument("--target", type=Path, required=True, help="Existing empty directory")
    args = parser.parse_args(argv)
    try:
        phrase = _password(args)
        if args.action == "export":
            result = export_volume(args.source, args.archive, phrase)
        elif args.action == "restore":
            result = restore_volume(args.archive, args.target, phrase, args.expect_sha256)
        else:
            result = verify_archive(args.archive, phrase, args.expect_sha256)
        print(json.dumps(dict(operation=args.action, verified=True, **result), sort_keys=True))
        return 0
    except BackupError as error:
        print(str(error), file=sys.stderr)
    except (KeyboardInterrupt, EOFError, getpass.GetPassWarning, UnicodeError):
        print("Cancelled or unable to read a protected passphrase.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
