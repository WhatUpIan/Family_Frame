# Family Frame 2.0

This build extends the original Railway service. Use the repository root Dockerfile, existing volume and existing variables. The public status page stays at /, and the management portal is at /manage/ on the same HTTPS domain. There is no new project, database migration, number purchase or installation for the original family.

## Original household

- Keep FRAME_DIR, FRAME_PASSWORD, FAMILY, TELNYX_NUMBER, TELNYX_PUBLIC_KEY, the Railway public domain and Telnyx profile unchanged. Keep a single replica and worker. Never commit personal data, access codes or personalized Roku ZIPs.
- The first successful portal startup creates a private before-portal directory in FRAME_DIR containing a checked SQLite backup of family.sqlite and a copy of tv-token. A failure disables the portal while the original worker keeps running. The folder is on the same disk and is not disaster recovery. Keep separate Railway volume backups and protect the Railway variables.
- The original TV keeps using /feed and /image, and GET /roku stays compatible. It cycles through the latest 100 photos. Older originals remain in the read-only dashboard archive. Monitor volume usage and capacity because the full archive now grows. Images already removed before this release cannot be restored by the update.
- Sign in at /manage/ with the existing private FRAME_PASSWORD. This is organizer access. Never share this password with other families. Your protected household counts as one of five. Keep managing original sender names in FAMILY. New households use separate codes and cannot delete, revoke or reset the original family.
- To disable the dashboard set FRAME_PORTAL=off and redeploy. The original app stays active and the extra households pause. Restore by removing the flag and redeploying. Do not revert to the old 100-photo pruning code after the archive grows. Do not overwrite the live database with the snapshot, which would lose later arrivals.

## Invite the next household

1. Obtain a different MMS-enabled number for each additional household. Confirm pricing first. Assign it to the existing Telnyx profile with the same /telnyx webhook. Do not replace the original number or change any existing variables.
2. On /manage/ register the new number and household name. Give the household its own private code, displayed once, via a secure channel. Registration does not buy or configure a number.
3. The household signs in at the same address, approves its own senders, then texts a test JPEG to its dedicated number. Refresh the web gallery to check delivery. A valid signed message must match the destination and approved sender. Only single-recipient messages are supported for additional families.
4. New households can download a personalized Roku ZIP from the dashboard and install it on their own TV. Each download replaces that household's previous TV credential. Installing a developer channel replaces the developer slot. Do not install a pilot ZIP on the original TV.
5. Confirm separation with one other household before adding the remaining three. A shared sender can be approved differently in each gallery. Storage for new households is under households-v2 on the existing volume. Additional households retain their latest 100 photos each.

## Operational boundaries

The new households use revocable codes and read-only TV credentials. Sign out after use. Operator access can reset household credentials. MMS is not end-to-end encrypted. Deletion does not remove previously downloaded or provider copies. Use invite-only testing with consent. No billing, public signup or automatic phone provisioning is enabled.

Run Python 3.12 with dependencies from requirements.txt. From the repository root run `python -m unittest -v test_upgrade`, then from pilot/ run `python -m unittest -v`. Tests use temporary data and simulated messages.
