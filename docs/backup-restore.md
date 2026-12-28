# Encrypted backups and recovery

Use `backup_tool.py` from an operator terminal with Python 3.12 or later and the project's pinned dependencies. It runs on demand, has no web route and makes no network requests. No scheduled export, transfer or notification is configured.

**A fresh backup is ready for recovery when a copy held outside the service has passed verification, the passphrase is recoverable separately and an isolated restore has succeeded.** Keep older verified copies until the replacement passes the same checks.

## Prepare

- Use a trusted operator account. Keep the source, working space and destination private. Close other writers to the restore directory.
- Choose a unique random backup passphrase of 16–1024 characters. Store it separately from the archive in an approved credential store. The tool cannot recover a lost passphrase.
- Make the archive's parent directory in advance. Choose a new filename outside the live volume. A different folder on the same disk still shares the same failure risk.
- Use a protected, encrypted local disk for temporary storage. The application needs private plaintext working copies during verification. Set `TMPDIR` on Linux or `TEMP` and `TMP` on Windows to an existing private folder outside the source. Avoid shared or synchronized scratch folders.
- Allow roughly twice the live database size for temporary files, plus an archive of about the live size. Allow another full copy at a restore destination, plus space for startup snapshots. The version 1 envelope supports up to 63 GiB including overhead. Use a local filesystem supporting hard links on Linux or ordinary same-volume moves on Windows.
- Save a separate protected record of the application version, volume mount and required service settings. Keep original values for `FRAME_PASSWORD`, `FAMILY`, `TELNYX_NUMBER`, `TELNYX_PUBLIC_KEY` and any applicable provider, portal and domain settings. Keep tokens and provider secrets out of receipts and logs.

## Export

The following examples assume the integrated application data is mounted at `/data`. Substitute existing private paths for the example folders. Use a new dated filename for each export.

```sh
python backup_tool.py export --source /data --archive /secure/exports/framelee-20261228T0730Z.fbackup
```

At a terminal, enter the hidden passphrase twice for export. Verification and restore ask once. For a noninteractive operator session, add `--passphrase-stdin` and supply one UTF-8 line through a protected pipe or file descriptor, then close the pipe. Never put the passphrase on a command line, in shell history or in an application environment variable.

The tool opens SQLite databases read-only and makes [SQLite online backups](https://www.sqlite.org/backup.html). It includes committed WAL data and excludes uncommitted transactions. If a WAL database is cleanly closed, the tool uses a private working copy so SQLite can create any needed companion files there. It checks row counts, the active file set, the original TV credential and [SQLite data versions](https://www.sqlite.org/pragma.html#pragma_data_version) for changes across the copy. The databases do not share a transaction. Choose a quiet period for a consistent export. Retry after uploads and frame edits settle if a change is detected.

The tool reopens, authenticates, unpacks and verifies the new archive in temporary storage before publishing the requested filename. Existing files are never overwritten. Success returns exit code 0 and a JSON receipt with `verified`, `created_utc`, `archive_sha256`, `households`, `databases` and the operation. Keep the receipt and source revision separately. Check the household count against the expected total, including the original family. A nonzero exit means the operation did not complete successfully.

## Verify a separate copy

Transfer only the encrypted archive to approved independent storage using your existing secure process. Retrieve a separate copy on a trusted machine. Use the archive SHA-256 from the original receipt. The example below reads that public digest into a shell variable.

```sh
read -r digest
python backup_tool.py verify --archive /recovery/framelee-20261228T0730Z.fbackup --expect-sha256 "$digest"
```

Compare the creation time, digest and household count with the original receipt. The optional `--expect-sha256` check catches selection of a different valid export. Verification always checks the passphrase, authentication tag, exact archive inventory, file sizes, SHA-256 hashes, table counts, SQLite integrity, foreign keys and registry membership.

## Rehearse recovery

Use a new, empty, private directory on an isolated volume. Keep it away from the running service and all external integrations. Reuse the digest from the verification step.

```sh
mkdir -m 700 /recovery/drill-20261228
python backup_tool.py restore --archive /recovery/framelee-20261228T0730Z.fbackup --target /recovery/drill-20261228 --expect-sha256 "$digest"
```

Restore requires an existing empty directory. It authenticates the entire file before reading the ZIP, verifies every staged file, then publishes each file without replacing existing content. It publishes the original TV credential last. A crash during publication can leave a partial directory. Keep that directory offline and retry in a fresh empty directory. Never merge it into the live mount.

Run the application-level restart rehearsal with generated data from the repository root.

```sh
python -m unittest -v test_backup_tool
```

This exercise creates a disposable original family, another household, an account, a signed-in session, a paired display and stored media. It exports and restores the volume, rebuilds the app against the restored files, and checks access, gallery bytes and the original Roku feed without starting network workers. Record the drill date, result and recovered application revision. A synthetic rehearsal is separate from verifying your own independently stored copy.

## Before any live recovery

1. Keep the current volume intact and the proposed recovery volume isolated. Preserve any newer records separately. Confirm the correct recovery point with the service owner.
2. Review changes after the backup, including removed photos, disabled displays, revoked logins, expired invitations, SMS opt-outs, moderated business content and queued media. A restored copy can bring back earlier permissions and queue entries. Keep outbound provider access and public traffic disabled during review.
3. Align the application revision and private environment with the selected export. Check the original Roku token, household counts, account and display access, album membership and approved business material in isolation. Startup can create fresh on-volume compatibility snapshots.
4. A volume switch, re-enabling provider access and deploying the service are separate operator decisions. The CLI does none of these. If validation fails, keep the current volume active and investigate with the restored copy offline.

## Contents and compatibility

The archive contains `family.sqlite`, the exact bytes of `tv-token`, `households-v2/pilot.sqlite` and one `households-v2/<id>/photos.sqlite` per registered household. Each database includes all its tables and media, including accounts, recovery verifiers, invitations, sessions, pairings, removed photos and pending queues. Treat restored files as live private data. Historical `before-*` snapshots, unrelated files, deployment variables and provider configuration are outside the archive. An incomplete or unrecognized integrated database layout stops export for review.

The version 1 file starts with the ASCII bytes `FRAMELEE`, a one-byte version, a fresh 16-byte salt and a fresh 12-byte nonce. The complete header is authenticated. The pinned library derives a 32-byte key from the UTF-8 passphrase with [scrypt](https://cryptography.io/en/latest/hazmat/primitives/key-derivation-functions/#scrypt) using N = 65,536, r = 8 and p = 2. [AES-256-GCM](https://cryptography.io/en/latest/hazmat/primitives/symmetric-encryption/#cryptography.hazmat.primitives.ciphers.modes.GCM) encrypts a stored ZIP containing the files and `manifest.json`. A full 16-byte authentication tag follows the ciphertext. Keep the matching CLI and dependencies with the recovery instructions.

Authentication or digest failure means the selected file and passphrase have not been validated. Check the independent receipt, retrieve a known-good copy and retry. For storage, locking or layout errors, inspect the mounted paths, available space and source completeness. Preserve the original files and the previous verified backup while investigating.
