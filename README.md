# Framelee 3.0

Framelee 3.0 runs on the existing Railway service with the repository root Dockerfile, volume, domain and variables. The web app and server are 3.0. Installed Roku packages keep the Family Frame name, version and pairings. The SMS invitation template and Telnyx configuration are unchanged.

## Choose a mode

Existing frames start in **Personal**. An administrator can choose the mode during enrollment. To change it later, sign in to the individual frame and open **Frame mode** or **Business**. Administrators can select **My family** for the original frame. Each mode has a separate gallery and removed-photo list. Switching preserves both, along with the sender list, account and TV credentials.

- **Personal** accepts photos from approved numbers and displays them automatically.
- **Business** accepts single-recipient photo messages from guests. The server verifies the Telnyx signature and destination. Every photo, including one from a known sender, goes to **Review**. Refresh the queue, enlarge the photo, check permission for public use, edit or clear the caption and approve or reject. Rejection permanently discards a submission. Approval publishes it as Guest. The queue holds 50 items including downloads. New guest intake pauses at capacity or below 64 MiB free space.
- Under **Business**, upload a logo, set position, size and opacity and save the watermark. It is applied to TV copies only. Upload up to 12 promotional images with private management titles. Active promotions rotate after 1, 3, 5 or 10 photo slides. Surplus promotions play at the end. With no photos, promotions play alone. Pause, resume or delete a slide from the same panel.
- **Check every TV before opening to the public.** A disconnected or cached TV can keep showing an earlier photo until it refreshes. Switching back to Personal makes family photos available on every paired TV. Use separate frames for separate audiences. Keep all public displays private if rolling back to a release that predates Business mode.

Version 3.0 adds tables inside the existing per-frame SQLite files, leaving the 2.5 tables in place. Before deployment, create and verify a fresh volume snapshot with `upgrade.snapshot` and a unique version label. The legacy `snapshot_complete` health field refers to the 2.5 snapshot. Compare the original tables and TV token with the fresh copy after deployment. Keep independent backups as well.

## Website and dashboard

- Share [Framelee](https://framelee.com/) and the [dashboard](https://framelee.com/manage/). The production website, copied codes, Messages and Telnyx invitations, and Roku downloads use these addresses. An invitation or pairing code belongs in the URL fragment and should only be shared privately.
- Keep both domains active. Railway may populate `RAILWAY_PUBLIC_DOMAIN` with either one. Old links, installed TVs and the Telnyx webhook still use the Railway hostname. A browser may need to sign in separately on each domain. Do not reset accounts or issue replacement credentials for this change.
- A TV running an older package receives the new QR destination the next time it requests a pairing code. Paired TVs need no reinstall. Roku 2.5 build 2 recognizes the previous production server in the TV registry without rewriting it. If the production hostname ever changes, review both `pilot/links.py` and the exact server match in `GalleryScene.brs`. Other deployments use their own host.
- Browsers requesting HTML at `/` see the public website when the portal is enabled. The default JSON status response and `/health` remain available for monitoring.
- At `/manage/`, select **My family** if signed in as an administrator. **Photos** shows the latest photo, archive, removed photos and paired TV names. The dashboard reports pairing status. The Roku controls the current slide locally.
- **Add photos** opens the household’s number and a link to compose a message. Attach photos on an approved phone, send them and select **Refresh**. **Senders** manages approvals. **TVs & slideshow** handles pairing and settings.
- The website uses locally hosted illustration photos generated for Framelee. Only `pilot/brand/` is served as a static directory. Keep private files and household media out of that directory. DM Sans is distributed under the [SIL Open Font License](pilot/brand/DM-Sans-LICENSE.txt).

Run `python -m unittest -v` in the root and again in `pilot/`. The root suite includes web route and restart tests with temporary households, saved sessions, a pending invitation, a TV credential and archived photos.

## Text invitations

In Administrator, enter a household name, a dedicated photo number or assignment method, and the contact's name and US cellphone. Check the cellphone carefully. It grants immediate sender approval in this household. A new invitation grants access to that household, including existing photos. Only send with permission.

- My Messages app prepares a private invitation. Open Messages on a phone, review the recipient and send. If the device omits the body, paste Copy invitation. The organizer sends this text and the assigned photo number is inside it. The dashboard cannot confirm delivery of a manual draft.
- Telnyx SMS sends from the assigned photo number. Outbound SMS is disabled by default. Verify sender registration, campaign approval where required, account permissions and recipient opt-in first. Set TELNYX_INVITES_ENABLED=true in Railway alongside TELNYX_API_KEY and TELNYX_MESSAGING_PROFILE_ID and deploy. This switch does not establish compliance. The administrator confirms consent and the destination for each send. Telnyx fees may apply. No texts are sent by deployment.
- Automatic texts require a matching number in the configured profile. Signed message.finalized events update delivery status. Accepted does not mean delivered. Unknown results are never retried automatically. Check Telnyx before reissuing. STOP blocks new invites to that cellphone and START or UNSTOP clears the block on receipt of a signed inbound event. Automatic sends are limited to three per cellphone per day and spaced at least one minute apart.
- An unregistered household can use Invite by text or Reissue invitation. This invalidates the prior link and pending web sessions. It keeps images, TV pairings and the assigned number. Changing the contact replaces an unchanged approval created by the previous invitation. For an active family, manage approved senders from their dashboard. Reset access is a separate action that disconnects TVs.

The activation URL carries a random single-use secret in the fragment. The server records its digest and a 48-hour expiration. Opening a link does not consume it. Setting the password does. Do not publish screenshots of links. Existing codes stay valid until claimed or replaced.

## Sign in and guide a new household

At /manage/ enter FRAME_PASSWORD or a private household invitation. The eight TV digits belong on the confirmation screen after sign-in. The organizer can copy an invitation from enrollment and send it privately. A household can follow the setup checklist to create an email login, approve a mobile sender, send a test photo and pair a Roku. The checklist uses live account data and disappears on completion.

Email is a login identifier. There is no email delivery or verification service. Save the one-time recovery key when setting a password. Forgot password requires this key and the email. Recovery rotates the key and revokes web sessions. A household invitation retires when claimed. Reset access invalidates the household login and TV access. The original family-only invitation can be reissued independently. The administrator retains the Railway password. Changing FRAME_PASSWORD resets the optional administrator email login and sessions. Secure HttpOnly web sessions last up to 12 hours or 30 days with Remember me. Use HTTPS and sign out on shared devices.

## Automatic Telnyx number assignment

Under Administrator, open Spare Telnyx numbers. Reserve unassigned US MMS numbers already on your Family Frame profile. These are manually confirmed by the organizer. Enrollment automatically picks a spare inside the same database transaction that creates the household. The original number and existing household numbers are excluded. Empty inventory stops automatic enrollment. Manual enrollment remains available.

For live discovery, set TELNYX_API_KEY and TELNYX_MESSAGING_PROFILE_ID privately in Railway. Use a dedicated profile whose unused numbers are all intended for this pilot. Select Automatic · Telnyx profile at enrollment. The server reads the enabled profile, checks its v2 webhook against https://YOUR-RAILWAY-DOMAIN/telnyx and lists US numbers supporting domestic two-way MMS. It checks up to 500 numbers. It never orders, releases or reconfigures Telnyx numbers. The public webhook verification key is separate from the private API key. Never paste private keys in GitHub or chat.

## Pairing and dashboards

Use /manage/ on the existing public domain. The administrator can switch to My family, issue a separate family-only code, enroll additional households, monitor incoming queues and gallery sizes, or reset an additional household's access. The family dashboard controls senders, TV pairing, individual disconnection, slideshow defaults and gallery removal or restoration. Removal moves the photo into a recoverable table in the same database. Gallery size counts active JPEG bytes only. Pairing codes expire after ten minutes. The TV polls with a separate high-entropy secret and stores its read-only credential locally. Remote control settings may override dashboard defaults until the next change. Older personalized ZIPs continue to work independently.

Before enabling 2.5 the integrated service snapshots the original and pilot SQLite files and original TV token into FRAME_DIR/before-2.5. It checks integrity and record counts before publishing the directory. Check /manage/health for snapshot_complete. This is a one-time on-volume snapshot, so keep independent backups. If the portal fails to start, check Railway storage and logs before making any changes. Leave existing data in place.

## Original household

- Keep FRAME_DIR, FRAME_PASSWORD, FAMILY, TELNYX_NUMBER, TELNYX_PUBLIC_KEY, the Railway public domain and Telnyx profile unchanged. Keep a single replica and worker. Never commit personal data, access codes or personalized Roku ZIPs.
- The first successful portal startup creates a private before-portal directory in FRAME_DIR containing a checked SQLite backup of family.sqlite and a copy of tv-token. A failure disables the portal while the original worker keeps running. The folder is on the same disk and is not disaster recovery. Keep separate Railway volume backups and protect the Railway variables.
- The original TV keeps using /feed and /image, and GET /roku stays compatible. It cycles through the latest 100 photos. Older originals remain in the dashboard archive. Monitor volume usage and capacity because the full archive now grows. Images already removed before this release cannot be restored by the update.
- Sign in at /manage/ with the existing private FRAME_PASSWORD. This is organizer access. Never share this password with other families. Your protected household counts as one of five. The dashboard saves original sender changes as overrides to FAMILY. If the portal is disabled, the original FAMILY variable alone applies. New households use separate codes and cannot delete, revoke or reset the original family.
- To disable the dashboard set FRAME_PORTAL=off and redeploy. The original app stays active and the extra households pause. Restore by removing the flag and redeploying. Do not revert to the old 100-photo pruning code after the archive grows. Do not overwrite the live database with the snapshot, which would lose later arrivals.

## Invite the next household

1. Obtain a different MMS-enabled number for each additional household. Confirm pricing first. Assign it to the existing Telnyx profile with the same /telnyx webhook. Do not replace the original number or change any existing variables.
2. On /manage/ register the new number and household name. Use a private invitation as described above. Registration does not buy or configure a number.
3. The household signs in at the same address, approves its own senders, then texts a test JPEG to its dedicated number. Refresh the web gallery to check delivery. A valid signed message must match the destination and approved sender. Only single-recipient messages are supported for additional families.
4. Download /manage/tv.zip and install it intact using the Roku developer installer. This replaces the sideloaded channel. The ZIP contains the public server address and no credentials. Open it, scan the QR or enter the eight digits at /manage/, sign in with the family code and confirm the matching TV. The administrator can pair the original household via My family. Only approve codes on a TV you control.
5. Confirm separation with one other household before adding the remaining three. A shared sender can be approved differently in each gallery. Storage for new households is under households-v2 on the existing volume. All galleries keep their archive. Monitor disk space as photos accumulate.

## Operational boundaries

The new households use revocable codes and read-only TV credentials. Sign out after use. Operator access can reset household credentials. MMS is not end-to-end encrypted. Deletion does not remove previously downloaded or provider copies. Use invite-only testing with consent. No billing, public signup or automatic phone provisioning is enabled.

Run Python 3.12 with dependencies from requirements.txt. From the repository root run `python -m unittest -v test_upgrade`, then from pilot/ run `python -m unittest -v`. Tests use temporary data and simulated messages.

## Roku 2.5

The original household downloads FamilyFrame-2.5.zip from /roku using the existing family login. Keep the ZIP private. Upload it intact through the TV's local developer installer and choose Replace or Install. Do not delete the Railway volume or reset access. The old installation keeps working with /feed and /image. The fallback /roku?classic=true builds the original TV package with the same token and server. Use /manage/tv.zip for QR pairing. No personalized download is needed for a new TV.

Press Up to open the settings panel. Use Up and Down for the row and Left and Right for values. OK saves settings to that Roku, Back cancels. Down outside the menu recalls captions. OK or Play pauses, Left and Right browse. Settings include seven frame styles, three surrounds, three caption settings plus manual recall, and slide times of 10, 15, 30 and 60 seconds.

Each frame now touches all four screen edges. Portraits share one outer frame in Pair portraits. Choose Fill and crop if you want the image to cover the entire opening.

On supported TVs, select Family Frame under Settings > Theme > Screensavers. Preview, set it as the screensaver, then choose a wait time. Idle mode uses saved settings, hides setup messages and fades visible captions. Anyone near the TV can see the photos when it idles. Press Home to exit. The slideshow continues making network requests while active. To prevent scheduled shutdown, check Settings > System > Power > Auto power savings and the sleep timer. Roku controls idle activation and power.

Smart fit preserves the whole photo unless less than 9% would be cropped. Whole photo never crops. Fill and crop is explicit center cropping. Pair portraits groups consecutive portrait candidates in the latest 100 pictures, keeping intervening landscapes as individual slides. A leftover portrait is shown by itself. Captions fade after four seconds by default.

The authenticated /slides and /slide/{id} endpoints compute the slideshow without editing the photos table. Rendered JPEGs are cached in bounded memory. These endpoints also exist within /manage for additional households. The classic ZIP remains in channel.zip. Version 2.5 is generated from pilot/roku for both download routes. Run python -m unittest -v from this root and again inside pilot/.
