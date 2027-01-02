# Framelee support and Appstore moderation

## Review incoming reports

Check the administrator inbox under **Privacy and removal** and the support mailbox while the service is available. The [report and deletion form](https://framelee.com/contact?topic=privacy) works without signing in. The Fire TV help screen links to it. The form creates a case and a reference. It cannot erase a gallery or establish someone's identity.

1. Assign an operator and mark the case **Reviewing**. Triage safety reports promptly. If there is immediate danger or suspected child exploitation, restrict access, escalate to the appropriate safety or legal contact and follow applicable reporting and preservation requirements. Do not ask for copies of harmful images. Keep records private and minimal.
2. Establish the affected frame, mode, time and content with the organizer. Avoid revealing a family's membership or whether an account exists. Do not request passwords, TV codes, keys, private URLs or sensitive records. Use the [content rules](https://framelee.com/terms) when deciding.
3. For a Personal frame, remove reported content from rotation and remove the sender from the approved list as appropriate. Review related captions, prior submissions and queued deliveries. Removing a sender alone leaves older photos intact.
4. For a Business frame, reviewers may reject a pending photo. Owners can **Block guest** on a pending submission or on a removed photo when a sender record is available. To block a published guest, remove their photo first. Blocking cancels that guest's queued downloads, discards pending submissions and moves their published posts to Removed photos. They cannot be restored while blocked. The block applies to that Business frame. Older submissions without sender records must be reviewed individually. Disable an offending promotion or remove a logo separately.
5. For ongoing abuse, an administrator can pause a specific paired display from Customers. The household owner can remove staff access or disconnect a TV. A sign-in hold only stops owner access and leaves existing TV playback, staff access and incoming messages active. Escalate account restrictions and appeals for independent review. Check the affected screen preview and refresh the TV. An offline screen can retain its last image. Record the action, retention decision and outcome in the private case. Follow up with the requester without identifying other users.

## Check Family TV sharing in Personal mode

1. Establish the family, mode, affected photo or caption and type of screen. Earlier Amazon-only permission remains limited to Amazon. Stopping store sharing leaves the saved photo available on private players. If all playback must stop, remove it from rotation and verify the affected screen separately. An offline screen can retain a previously loaded image.
2. Each person agrees once per family and current rules version. Each TV pairs separately. An owner can finish the agreement on the dashboard or request it on one named, eligible Amazon preview for up to two minutes. If a prompt is unexpected, cancel it and verify the selected TV directly. Never accept for another person. A pairing or saved agreement alone grants no photos.
3. Under **Family TV sharing**, owners can use **Review photos** only with permission for the selected images and captions and no known objection. A name or missing sender record cannot establish permission. **Manage sharing** lets owners stop their own selections. Sharing a new upload is a separate choice for that batch. An edit or removal may invalidate a previous choice. Refresh the screen preview and check the current selection before advising on a new review.
4. An owner can invite a specific approved member to review selected photos. The owner delivers the one-use link or QR privately and matches six digits directly with that person before any preview opens. A link lasts up to 24 hours, with up to 10 minutes to match and 30 minutes for review within that deadline. For an incorrect recipient or exposed link, choose **End invitation** immediately. Never collect links, QR images, matching codes or session details in a support case.
5. A contributor can decline or withdraw items. Only that same active member can authorize those selections again. The owner can offer a fresh invitation for a withdrawal. Future photos from an approved number require separate owner confirmation and member permission. Turning off future permission alone preserves earlier selections. Re-adding a sender with the same name or number does not transfer a previous review.
6. For a departed member, disputed identity, expired handoff or changed mode, use verified privacy support. Establish authority independently before acting. Preserve prior objections, stop the affected content where authorized and record the scope so that a later restore cannot revive it. Do not reset the family or ask anyone to agree again to resolve a complaint.

## Check text commands and Business permissions

- The optional `FRAMELEE AGREE` command applies to future Amazon-only messages for that number, frame and mode. Send the command by itself. Personal sender approval still applies. Business guest photos require separate approval by an editor who has accepted the applicable rules.
- `FRAMELEE OFF` sent by itself to the same frame in that mode stops store sharing linked to that sender, including linked Family TV selections and future permission. A later opt-in cannot restore withdrawn items. Neither command sends a reply. These commands are separate from carrier opt-outs.
- Business guest moderation, caption edits, promotions and logos retain their existing controls. Editors cannot extend a sender's grant. Use the specific TV preview to check visibility.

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
