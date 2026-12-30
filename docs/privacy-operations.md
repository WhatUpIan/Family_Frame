# Framelee support and Appstore moderation

## Review incoming reports

Check the administrator inbox under **Privacy and removal** and the support mailbox while the service is available. The [report and deletion form](https://framelee.com/contact?topic=privacy) works without signing in. The Fire TV help screen links to it. The form creates a case and a reference. It cannot erase a gallery or establish someone's identity.

1. Assign an operator and mark the case **Reviewing**. Triage safety reports promptly. If there is immediate danger or suspected child exploitation, restrict access, escalate to the appropriate safety or legal contact and follow applicable reporting and preservation requirements. Do not ask for copies of harmful images. Keep records private and minimal.
2. Establish the affected frame, mode, time and content with the organizer. Avoid revealing a family's membership or whether an account exists. Do not request passwords, TV codes, keys, private URLs or sensitive records. Use the [content rules](https://framelee.com/terms) when deciding.
3. For a Personal frame, remove reported content from rotation and remove the sender from the approved list as appropriate. Review related captions, prior submissions and queued deliveries. Removing a sender alone leaves older photos intact.
4. For a Business frame, reviewers may reject a pending photo. Owners can **Block guest** on a pending submission or on a removed photo when a sender record is available. To block a published guest, remove their photo first. Blocking cancels that guest's queued downloads, discards pending submissions and moves their published posts to Removed photos. They cannot be restored while blocked. The block applies to that Business frame. Older submissions without sender records must be reviewed individually. Disable an offending promotion or remove a logo separately.
5. For ongoing abuse, pause affected displays, remove staff access or disconnect affected TVs where authorized. Escalate account restrictions and appeals for independent review. Check the affected screen preview and refresh the TV. An offline screen can retain its last image. Record the action, retention decision and outcome in the private case. Follow up with the requester without identifying other users.

## Check sharing permissions

- The private players retain their existing access. Appstore devices require acceptance at pairing and receive only eligible contributions. There is no automatic transfer of the earlier gallery.
- To agree, read the terms and text `FRAMELEE AGREE` by itself before sending separate messages. Personal sender approval still applies. Business guest photos require approval by an editor who has also accepted. The sender's opt-in applies to future messages for this number, frame and mode.
- `FRAMELEE OFF` sent in that mode withdraws Appstore sharing of the sender's texted photos. Granting permission again cannot restore previous items. Neither command sends a reply. Honor requests involving a previous mode through support. These commands are separate from carrier opt-outs.
- For new web uploads, guest approvals, caption changes, promotional images and logos, the applicable checkbox must be selected before the contribution. Editors cannot extend a sender's grant. A change without agreement can remove an item from the Appstore playlist. Use the specific TV preview to check visibility.

## Verify and fulfill a deletion

First verify control through a trusted, independent channel associated with the account. Confirm ownership, shared interests, the precise scope, any necessary preservation and the requested outcome. The reference, name, supplied email or screenshot alone is insufficient. For removal from playback, move the photo to Removed photos. This is reversible. For **permanent deletion**, complete the remaining steps.

The offline tool handles a verified, activated secondary household with one owner, or one already removed photo from such a household. The support case must be a privacy request in Reviewing with the same email as that account. Verify the case content and the identifiers independently. The tool cannot decide whether a particular report authorizes deletion. Stop if there is a conflict or a legal hold.

1. Coordinate a maintenance window. Quiesce writes and preserve a verified, access-controlled [backup](backup-restore.md). Take an up-to-date offline source. Use a separate empty, private target on encrypted storage with space for a complete copy. Do not use the active mount, a shared folder or a synced directory as the target.
2. Run **one** of these examples from the integrated project. Replace the placeholders with the approved 32-hex household identifier, ten-character uppercase case reference and, when relevant, the 48-hex stable photo ID. Never pass a customer credential. Supply `--verified` only after completing verification.

```sh
python -m pilot.privacy_ops --source /private/source --target /private/empty \
  --home HOME_ID --reference CASE_REF --verified --removed-photo PHOTO_ID

python -m pilot.privacy_ops --source /private/source --target /private/empty \
  --home HOME_ID --reference CASE_REF --verified --remove-account
```

3. The tool creates a replacement volume. The source is unchanged. On any error, keep the service's original data secure and do not deploy the output. For success, independently check the scope, gallery inventories, unaffected accounts, pairings, original TV credential and integrity on an isolated copy. The account option removes that household, gallery, phone mapping, login and recovery records, sessions, invitations, paired TVs and associated inquiries. It does not cancel provider services or erase other households. Existing carrier opt-outs are retained.
4. Keep writes paused through cutover. If new data has arrived, rebuild from the latest verified source. Mount only the verified output, restart the service to clear cached images and check both health routes, the affected scope and unaffected households. Prevent a removed number from being reassigned before provider routing and any outstanding deliveries have been reconciled.
5. Address associated support mail, vendor records, temporary copies, obsolete volumes and backups. Restrict and retire superseded copies consistent with necessary retention. Keep a separate, minimal deletion record so a future restore cannot republish deleted data. Reapply completed removals before returning any restored copy to service. Communicate the result and explain any exceptions. A prepared copy alone does not complete a request.

For the original frame, shared administration, guests, nonactivated accounts, disputed ownership, or a narrower request, escalate to a supervised, scoped removal. Verify the appropriate contact, separate the person's data from other people's records, agree on owner continuity, and verify the replacement privately before cutover. Apply the same backup, processor, restoration and follow-up steps. Never delete a shared frame to satisfy a single person's request.

## Sample-only Appstore reviewer

Use the service operator CLI only. The review login can pair a temporary screen at `/review`. It has no household role, messaging number or gallery controls. The paired TV has access to three bundled sample photos for at most one day. A login lasts at most 90 days. The login and sample screen are separate from Business staff accounts.

- Check availability with `python -m pilot.store_review status`.
- For a new review window, generate a fresh random 32-byte code in a private credential store. Only its lowercase SHA-256 verifier over the exact UTF-8 access string belongs in `python -m pilot.store_review provision --verifier HEX --days 90`. Provisioning refuses replacement.
- Share credentials only in the review team's private access field when authorized. Never add them to listing text, public files, logs or issue trackers.
- At the end of review, `python -m pilot.store_review revoke` disables that credential and removes its pending approvals and sample sessions. Check status before issuing another. This never replaces household sign-ins or private TV credentials.
