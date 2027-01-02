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

## Framelee 4.2 from 4.1

Rehearse both paths in `qa/rehearse_admin.py` and check the [messaging guide](messaging.md). Preserve the existing profile, credentials and mounted volume. Leave the legacy invitation switch off. No campaign or number changes are part of this deployment.

1. On 4.1, create and check a fresh snapshot using `--create --service --telnyx`. Verify all prior records before releasing the new commit.
2. On 4.2, compare with the same label using `--service --telnyx --costs`. Expect only the three new registry tables `sms_settings`, `sms_subscriptions` and `sms_history`. Confirm the initial pause, zero attempts, zero reservations, no subscriptions and billing off. The probe rejects any released sending path.
3. Confirm both domains, the public SMS notice, restricted administrator endpoints, dashboard assets and Roku setup link. Do not post test webhooks or send texts to production. On a code rollback confirm the old invitation switch remains off and retain the volume.

## Framelee 4.1 from the family sharing release

1. Run `python -B qa/rehearse_admin.py` against the previous production revision `1061c4692041a47984c24739bc37db4d8070a089`. Also run the earlier two upgrade rehearsals and `python -B qa/admin_smoke.py --chrome` as described in [QA](../qa/README.md).
2. Before deploying, create a checked snapshot using a unique label and `--create --service --telnyx`. Require a successful comparison and verify capacity. Stop on any unexplained difference.
3. After deploying, run `python release_check.py before-release-YYYYMMDD-HHMMSS --service --telnyx --costs` with the same label. This checks customer coverage, plan protection, active restrictions and both cost months. The optional provider checks make read-only requests and report aggregate status. They leave the dashboard’s saved provider values untouched.
4. Expect five additional registry tables (`admin_history`, `cost_months`, `cost_provider`, `customer_notes`, `owner_holds`) and one `screen_admin_pause` table per household including the original. With two households this adds seven tables. Require the previous data and original TV credential to match, no newly applied customer restrictions, edition `4.1` and billing disabled. Follow the narrow check-in exception above only if needed.
5. Verify both public domains, the www redirect, the canonical Roku setup URL and the current dashboard assets. Confirm signed-out requests cannot read customer records, history or costs. Avoid changing live customers to test controls.

For rollback, leave all tables and new arrivals on the current volume. Earlier code ignores holds and administrator TV pauses. Check any active restrictions before a code rollback. Never restore a pre-release snapshot over a volume that may contain newer photos, accounts or pairings.

## Family TV sharing rollout from 4.0 (historical)

1. Run both [migration rehearsals and browser suites](../qa/README.md) on the candidate. Check the private Roku and Fire TV players, the original 1.0.1 Amazon preview and the updated preview on synthetic data. Verify cached images, a two-photo composition, an owner-authorized TV agreement and withdrawal with independent review. Keep the server commit separate from private packages and signing material.
2. Before publishing, check free volume space and run `python release_check.py before-family-YYYYMMDD-HHMMSS --create --service --telnyx` inside the existing production service. Substitute a fresh timestamp. Save the aggregate receipt and deployed commit privately. Proceed only after the snapshot matches exactly.
3. Release the reviewed server commit with the same volume and variables. Monitor startup and both health routes. Run `python release_check.py before-family-YYYYMMDD-HHMMSS --service --telnyx` with the same label. Apply the check-in guidance above if necessary. Compare household, photo, pairing, login, plan, billing and messaging counts with the earlier receipt. No existing photo gains permission on upgrade.
4. A standard 4.0 registry gains six tables, `family_owner_epochs`, `family_member_epochs`, `family_config`, `family_pairs`, `family_screens` and `family_tv_requests`. Every gallery, including the original, gains nine tables, `family_agreements`, `family_decisions`, `family_revisions`, `family_optouts`, `family_reviews`, `family_review_items`, `family_future`, `family_jobs` and `family_sources`. Expect `6 + 9 × households` additions on an unmodified 4.0 volume. Investigate deviations. The new triggers also protect withdrawals and invalidate stale selections when an older server writes to the volume.
5. Both builds report edition `4.0`. Verify the deployed revision and check both public addresses for the updated help, `/manage/family.js`, `/manage/family.css`, `/manage/family-review` and `/manage/family-review.js`. A signed-out request to `/manage/family` must return 401. Never use a customer invitation, accept an agreement, share a photo or pair a household TV for a release check. Update only the existing private US Amazon test after the server passes.

### Rolling back family sharing

Keep the current volume, new tables, views and triggers intact. A code rollback to the exact 4.0 baseline keeps existing pairings and eligible Amazon-only content. Family-only selections disappear from store players until the compatible server returns. Family controls and reviews are unavailable in 4.0. A pending remote request cannot finish there. For a planned rollback, ask owners to cancel outstanding requests when possible. Check the affected screens and [privacy cases](privacy-operations.md) before reopening access. After rolling forward, verify the current permissions and have owners request a fresh review for changed selections. Never restore an older snapshot over later withdrawals or arrivals.

## Original Framelee 4.0 rollout from 3.1

1. Run `python -B qa/rehearse_plans.py` from a checkout containing the prior production commit. The current rehearsal also checks the family sharing tables. The three-table count below applies to the original 4.0 release alone.
2. The first start adds `plan_migration`, `household_plans`, `plan_changes` and a trigger protecting the original household keys and complimentary flags. The migration reads saved gallery modes. No per-gallery plan schema, new environment variables or billing configuration are needed.
3. For an upgrade from the previous 3.1 release, expect three additional tables. Verify `edition` is `4.0`, `billing_enabled` is `false` and `plans`, `grandfathered` and `households` match on the first release. Future enrollments increase the household and plan counts only. The comparison checks every old record and requires protection for each prior household on the initial migration.
4. Check the two public hosts, the plan comparison, dashboard assets, unauthenticated denial and the original TV render. Never create a real pairing to check plan counts. The administrator view and My family view must agree on the original plan. The operator report prints aggregate counts.
5. If a plan or measurement is unavailable, keep existing photo and TV traffic running. The database health check alone cannot verify household coverage. Missing assignments or inconsistent grant histories pause new enrollments and plan changes. Check volume health and compare with the last verified snapshot. Never delete a migration marker or recreate missing rows from the current mode. A code rollback to the pre-plan Appstore-compatible service leaves the additional tables in place. Pause new enrollments during such a rollback. Investigate any unrecorded households individually before rolling forward.

For releases with Appstore pairing, check the [privacy and moderation procedure](privacy-operations.md). Verify that private players still read their existing galleries and the Appstore application receives the channel marker. A version predating the Appstore permissions cannot enforce those permissions. Do not roll back to one with active Appstore devices.

## If a gallery is unavailable

When an established gallery or registry is missing at startup, the service refuses to initialize a blank replacement. If the original gallery can still run while the portal cannot start, the original TV can keep reading its photos. The integrated health route reports HTTP 503. Affected signed messaging callbacks also return 503 to signal a temporary failure. Retry delivery depends on the provider. Check provider logs after recovery. Original inbound delivery requires successfully loaded sender overrides.

If a gallery goes offline while the server is already running, the administrator overview marks that household unavailable and hides its management controls. Check the volume and Service health before retrying. Keep the missing database and related files intact and avoid issuing replacement access codes.
