# Checking a Framelee web release

Use one production service with its existing mounted volume and original Railway variables. The comparison tool runs inside the application image. It reads the integrated gallery, registered household files, registry and original TV credential. It prints counts only.

## Rehearse on disposable data

1. Run the root and standalone pilot test suites. Run the [isolated browser test](../qa/README.md) and the [independent restore exercise](backup-restore.md).
2. Confirm the build includes all new templates, scripts, styles, image assets, timezone data and operator tools. Keep private deployments, local backups and customized Roku packages outside the build.
3. Keep the previous known working application revision available. Check both galleries and existing screens before deciding whether a code rollback would be appropriate. A prior release may ignore screen restrictions or schedule information.

## Create a new verified snapshot

Choose a quiet period. Check volume space in **Administrator → Service health**. Leave a reserve for pending photo downloads. Use a new label for every attempt. For a source release with `release_check.py` installed, run the following command in the application directory with a unique label.

```sh
python release_check.py before-release-YYYYMMDD-HHMMSS --create
```

The flag invokes `upgrade.snapshot` and then compares the completed copy against the live files. It refuses an existing destination. The command never uploads or restores a snapshot. Keep the snapshot inside the private volume. A local copy cannot protect against loss of the volume. Keep separately verified [independent backups](backup-restore.md).

The 3.0 image shipped before this CLI existed. For that first upgrade, use its existing `upgrade.snapshot` with a fresh version label. Confirm the completion marker and exact original TV credential bytes, then check the matching file inventory, integrity, foreign keys, table layouts, row identities and actual values of each source and snapshot database before releasing.

## Verify after the deployment

Use the same label as before the release. Omit `--create`.

```sh
python release_check.py before-release-YYYYMMDD-HHMMSS --service
```

- The comparison requires every old table layout and record, including stored JPEGs, to match. A release may add new tables. Tables without row numbers are compared in primary key order.
- If an existing TV is playing, first try the exact check above. If it reports a difference, a second comparison with `--allow-checkins` permits only a later integer timestamp on an otherwise identical screen status row. The `advanced_checkins` count reports each such difference. Changes to screen IDs, platform labels, credentials, other data or the set of records still stop the comparison. This option cannot be used to create a snapshot.
- The local service check reads both health routes, administrator frame status and the original gallery. It decodes all of the original household's active images and the images available to the original TV. It checks a full-size rendered slide if there is one. It avoids recording a test playback check-in.
- When the Telnyx inventory integration is configured, add `--telnyx` to verify the profile and number discovery. This check reads provider settings. It never sends a message or changes a number.
- Confirm both hostnames serve the expected version. Check the redirect from www, the login page, public help, static assets and the public Roku package’s destination. Confirm an unsigned request cannot access a household. Have someone at a TV verify the actual image before public use.

The files are backed up one database at a time. A real check-in, login, support request, approval or incoming photo can change records between readings. Investigate differences privately before deciding whether to stop or roll back. Preserve later arrivals. Do not overwrite live data or rotate credentials as a diagnostic step. A completed marker alone does not verify the contents.

For releases with Appstore pairing, check the [privacy and moderation procedure](privacy-operations.md). Verify that private players still read their existing galleries and the Appstore application receives the channel marker. A version predating the Appstore permissions cannot enforce those permissions. Do not roll back to one with active Appstore devices.

## If a gallery is unavailable

When an established gallery or registry is missing at startup, the service refuses to initialize a blank replacement. If the original gallery can still run while the portal cannot start, the original TV can keep reading its photos. The integrated health route reports HTTP 503. Affected signed messaging callbacks also return 503 to signal a temporary failure. Retry delivery depends on the provider. Check provider logs after recovery. Original inbound delivery requires successfully loaded sender overrides.

If a gallery goes offline while the server is already running, the administrator overview marks that household unavailable and hides its management controls. Check the volume and Service health before retrying. Keep the missing database and related files intact and avoid issuing replacement access codes.
