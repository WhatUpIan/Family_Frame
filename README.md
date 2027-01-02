# Framelee 4.1

Framelee 4.1 runs on the existing Railway service with the repository root Dockerfile, volume, domain and variables. Installed Roku packages keep the Family Frame name, version and pairings. The SMS invitation template and Telnyx configuration are unchanged. The pilot remains invitation-only, with five frames including the original household.

## Start here

Visit [Framelee](https://framelee.com/) for the sample slideshow, [Personal](https://framelee.com/personal), [Business](https://framelee.com/business), [device setup](https://framelee.com/devices), [access requests](https://framelee.com/access) and [help](https://framelee.com/help). The demo starts with sample images. Visitors can preview a local picture and caption in their browser or customize a sample promotion. These previews stay on the visitor’s device. Sign in at [the dashboard](https://framelee.com/manage/).

Try the [public slide designer](https://framelee.com/designer) without a login. Start with eight examples or a blank slide, choose a template, edit your message and download a 1920 × 1080 PNG before leaving. Drafts stay in the browser. Invited Business owners can choose Upload artwork in their dashboard to put a saved image on a schedule.

- Families can manage senders, upload from the web, organize albums, download selected photos, restore removed pictures, choose screen settings and preview slides.
- Businesses can create printable cards, delegate reviews, schedule promotions and protect public screens. See the [Business guide](docs/business-tools.md).
- Administrators can review access requests, follow up on support tickets, issue private links, check storage, review [monthly photo usage](docs/usage.md) and run a bounded database check. Keep a [verified independent backup](docs/backup-restore.md) and rehearse recovery before relying on the service for commercial use.

## Administrator dashboard

Sign in to [Manage](https://framelee.com/manage/) as the organizer. **Overview** summarizes accounts, TVs, incoming work and spending. Open **Customers** to check a specific household, record a private note, help an owner sign in or pause a single TV. **Costs** compares two months of usage, estimates and recorded expenses. **Activity** lists administrative actions. **Setup** retains enrollment and number assignment. See the [operator guide](docs/admin.md) and [monthly cost guide](docs/costs.md). Billing remains off.

## One plan per household

**Billing is off.** Every paired player uses the same household on the server. There’s no checkout, subscription renewal, card collection, trial clock or payment integration. The [public comparison](https://framelee.com/plans) and dashboard use one catalog.

| Plan | Proposed paired TVs | Proposed active photos | Starting plan for |
| --- | ---: | ---: | --- |
| Free | 1 | 50 | New Personal households |
| Family Plus | 5 | 1,000 | Existing Personal households |
| Business | 3 | 2,500 | Existing and new Business households |

- Existing households, including the original family and unactivated invitations, keep permanent complimentary access through plan, login and mode changes. New Business access is complimentary during the pilot.
- Open **Your plan** to check usage. The photo count covers both galleries and excludes expired guests, removed photos, pending reviews, logos and promotions. The TV count includes paired records across platforms. A downloaded legacy package can be shared or unused, so the dashboard distinguishes those connections from pairings.
- **Administrator → Household plans → Change plan** lets an administrator assign a complimentary plan. Check the frame name and number, select a plan and confirm. Cancel leaves the plan untouched. On a conflict, review the refreshed plan before trying again.
- These amounts are comparisons only. Crossing them does not change delivery, playback or pairing. Existing storage, permissions, moderation and safety rules still apply. A plan never selects a gallery or releases an audience lock.

## Choose a mode

The original family keeps its saved mode. New frames default to **Personal**. An administrator can choose the mode during enrollment. To change it later, sign in to the individual frame and open **Frame mode** or **Business**. Administrators can select **My family** for the original frame. Each mode has a separate gallery and removed-photo list. Switching preserves both, along with the sender list, account and TV credentials.

- **Personal** accepts phone messages from approved numbers. Owners can also upload files in the dashboard. Photos enter the library automatically. An album or favorites filter narrows the set shown on a TV.
- **Business** accepts single-recipient photo messages from guests. The server verifies the Telnyx signature and destination. Every photo, including one from a known sender, goes to **Review**. Refresh the queue, enlarge the photo, check permission for public use, edit or clear the caption and approve or reject. Rejection permanently discards a submission. Approval publishes it as Guest. The queue holds 50 items including downloads. New guest intake pauses at capacity or if there’s too little space to keep a snapshot and a 64 MiB reserve.
- Under **Business**, upload a logo, set position, size and opacity and save the watermark. It is applied to TV copies only. Upload up to 12 promotional images with private management titles. Active promotions rotate after 1, 3, 5 or 10 photo slides. Surplus promotions play at the end. With no photos, promotions play alone. Pause, resume or delete a slide from the same panel.
- **Check every TV before opening to the public.** New Business pairings are locked to Business. Previously paired TVs keep following the active mode until you assign a lock. Set every public TV to **Business only** before switching to Personal. Follow and Personal-only TVs can display family pictures. Check the physical screen after any change. Turn off public screens before rolling back to a release without these controls.

Version 4.1 adds five registry tables and one table per gallery to the family sharing release. Before deployment, create and verify a fresh volume snapshot with `release_check.py` and a unique version label. The legacy `snapshot_complete` health field refers to the 2.5 snapshot. Compare the original records, saved media and TV token with the fresh copy after deployment. Review any normal background activity separately. Keep independent backups as well. Follow the [release checks](docs/release.md) and [web roadmap](docs/website-roadmap.md).

## Website and dashboard

- Share [Framelee](https://framelee.com/) and the [dashboard](https://framelee.com/manage/). The production website, copied codes, Messages and Telnyx invitations, and Roku downloads use these addresses. An invitation or pairing code belongs in the URL fragment and should only be shared privately.
- Keep both domains active. Railway may populate `RAILWAY_PUBLIC_DOMAIN` with either one. Old links, installed TVs and the Telnyx webhook still use the Railway hostname. A browser may need to sign in separately on each domain. Do not reset accounts or issue replacement credentials for this change.
- A TV running an older package receives the new QR destination the next time it requests a pairing code. Paired TVs need no reinstall. Roku 2.5 build 2 recognizes the previous production server in the TV registry without rewriting it. If the production hostname ever changes, review both `pilot/links.py` and the exact server match in `GalleryScene.brs`. Other deployments use their own host.
- Browsers requesting HTML at `/` see the public website when the portal is enabled. The default JSON status response and `/health` remain available for monitoring.
- At `/manage/`, select **My family** if signed in as an administrator. **Photos** shows the latest photo, archive, removed photos and paired TV names. The dashboard reports pairing status. The Roku controls the current slide locally.
- **Add photos** opens the frame number and message composer. In Personal mode it also accepts files from a picker or drag and drop. Images are prepared for display. Download retrieves the saved JPEG. Retain the camera originals separately. The gallery updates in the background and skips active editors.
- Choose **Select** to gather up to 100 Personal photos into one ZIP. The stored images must fit the 40 MiB batch limit. Optional captions travel in a JSON file. For larger collections, download smaller batches.
- **Senders → Manage** opens instructions for an approved phone. Draft a message in your own Messages app or copy it. Renaming changes the label on future submissions. Removal stops new submissions from that number and keeps existing photos. Use **Add photos → Save frame contact** for a vCard containing the frame number.
- Choose **Save Framelee to your phone** below the signed-in dashboard for a home-screen shortcut. The sign-in QR points to the public dashboard with no credentials. A shortcut needs an internet connection. There is no offline photo cache.
- **Albums** can contain up to 100 photos. Arrange them in order, use Favorites, or show the latest 100 from the full archive. A removed photo can be restored in its original mode. Moving it to Removed does not reclaim storage. The optional `FRAME_PERSONAL_UPLOAD_MB` limit defaults to 1024 MiB per household for Personal web uploads. Web uploads also reserve disk space for a local snapshot plus a safety margin.
- **TVs & slideshow** shows each connection's last request, mode lock, playlist and daily quiet hours. The time zone belongs to the screen. Pause all provides a black slide on the next successful refresh. Locally paused or disconnected TVs can keep a previous photo. The classic player can retain a list if only a later photo changed. Visually confirm playback, especially before using a public space. A browser preview does not send a TV check-in.
- The website uses locally hosted illustration photos generated for Framelee. Only `pilot/brand/` is served as a static directory. Keep private files and household media out of that directory. DM Sans is distributed under the [SIL Open Font License](pilot/brand/DM-Sans-LICENSE.txt).

Run `python -m unittest -v` in the root and again in `pilot/`. Exercise the main website flows using the [optional headless browser test](qa/README.md). The root suite includes web route and restart tests with temporary households, saved sessions, a pending invitation, a TV credential and archived photos.

## Text invitations

Under **Access & support**, filter requests, review the supplied details and save private notes. Public submissions cannot create a frame. Confirm the recipient independently. **Prepare invitation** opens the enrollment form with a manual, single-use link. Check the mode and number assignment before confirming. Copy the link and share it privately. This flow sends nothing automatically and adds no sender. Deleting an inbox entry leaves its associated household alone. A maximum of 500 entries are stored across open and closed requests. Review and remove unneeded contact details regularly.

In Administrator, enter a household name, a dedicated photo number or assignment method, and the contact's name and US cellphone. Check the cellphone carefully. It grants immediate sender approval in this household. A new invitation grants access to that household, including existing photos. Only send with permission.

- My Messages app prepares a private invitation. Open Messages on a phone, review the recipient and send. If the device omits the body, paste Copy invitation. The organizer sends this text and the assigned photo number is inside it. The dashboard cannot confirm delivery of a manual draft.
- Telnyx SMS sends from the assigned photo number. Outbound SMS is disabled by default. Verify sender registration, campaign approval where required, account permissions and recipient opt-in first. Set TELNYX_INVITES_ENABLED=true in Railway alongside TELNYX_API_KEY and TELNYX_MESSAGING_PROFILE_ID and deploy. This switch does not establish compliance. The administrator confirms consent and the destination for each send. Telnyx fees may apply. No texts are sent by deployment.
- Automatic texts require a matching number in the configured profile. Signed message.finalized events update delivery status. Accepted does not mean delivered. Unknown results are never retried automatically. Check Telnyx before reissuing. STOP blocks new invites to that cellphone and START or UNSTOP clears the block on receipt of a signed inbound event. Automatic sends are limited to three per cellphone per day and spaced at least one minute apart.
- An unregistered household can use Invite by text or Reissue invitation. This invalidates the prior link and pending web sessions. It keeps images, TV pairings and the assigned number. Changing the contact replaces an unchanged approval created by the previous invitation. For an active family, manage approved senders from their dashboard. An administrator can hold and restore owner sign-in without disconnecting TVs.

The activation URL carries a random single-use secret in the fragment. The server records its digest and a 48-hour expiration. Opening a link does not consume it. Setting the password does. Do not publish screenshots of links. Existing codes stay valid until claimed or replaced.

## Sign in and guide a new household

At /manage/ enter FRAME_PASSWORD or a private household invitation. The eight TV digits belong on the confirmation screen after sign-in. The organizer can copy an invitation from enrollment and send it privately. A household can follow the setup checklist to create an email login, approve a mobile sender, send a test photo and pair a Roku. The checklist uses live account data and disappears on completion.

Email starts as a login identifier. Save the one-time recovery key when setting a password. Recovery rotates the key and revokes web sessions. Account settings let a registered owner change a password, replace the recovery key or sign out other browsers without disconnecting TVs. A household invitation retires when claimed. A sign-in hold ends owner browser sessions and blocks owner sign-in, activation and recovery until restored. Staff access and TV pairings stay in place. The original family-only invitation can be reissued independently. The administrator retains the Railway password. Changing FRAME_PASSWORD resets the optional administrator email login and sessions. Secure HttpOnly web sessions last up to 12 hours or 30 days with Remember me. Use HTTPS and sign out on shared devices.

For a registered additional household, an organizer can open **Customers → Help owner sign in** after confirming the owner’s identity. The organizer must be signed in with an administrator session, supply the administrator credential and match the owner’s login email. Share the temporary recovery code privately through a verified channel. It expires in 15 minutes. The owner uses **Forgot password?** with that email, the temporary code and a new password. Issuing a code keeps the login and TVs active. Redeeming it replaces the recovery key and signs out existing owner web sessions. A sign-in hold invalidates outstanding temporary recovery codes.

Email recovery is disabled by default. To configure a trusted transactional provider, use private Railway variables `FRAME_EMAIL_RECOVERY=true`, `FRAME_SMTP_HOST`, `FRAME_SMTP_USER`, `FRAME_SMTP_PASSWORD` and `FRAME_SMTP_FROM`. `FRAME_SMTP_PORT` defaults to 465 with implicit TLS. Port 587 requires STARTTLS. A signed-in owner must confirm their password and verify the login address in that browser before requesting email recovery. Codes expire after 15 minutes. Keep the saved recovery key. Never place SMTP credentials in source control.

## Automatic Telnyx number assignment

Under Administrator, open Spare Telnyx numbers. Reserve unassigned US MMS numbers already on your Family Frame profile. These are manually confirmed by the organizer. Enrollment automatically picks a spare inside the same database transaction that creates the household. The original number and existing household numbers are excluded. Empty inventory stops automatic enrollment. Manual enrollment remains available.

For live discovery, set TELNYX_API_KEY and TELNYX_MESSAGING_PROFILE_ID privately in Railway. Use a dedicated profile whose unused numbers are all intended for this pilot. Select Automatic · Telnyx profile at enrollment. The server reads the enabled profile, checks its v2 webhook against https://YOUR-RAILWAY-DOMAIN/telnyx and lists US numbers supporting domestic two-way MMS. It checks up to 500 numbers. It never orders, releases or reconfigures Telnyx numbers. The public webhook verification key is separate from the private API key. Never paste private keys in GitHub or chat.

## Pairing and dashboards

Use /manage/ on the existing public domain. The administrator can switch to My family, issue a separate family-only code, enroll additional households, monitor incoming queues and gallery sizes, or pause and restore an additional household’s owner sign-in. The family dashboard controls senders, TV pairing, individual disconnection, slideshow defaults and gallery removal or restoration. Removal moves the photo into a recoverable table in the same database. Gallery size counts active JPEG bytes only. Pairing codes expire after ten minutes. The TV polls with a separate high-entropy secret and stores its read-only credential locally. Remote control settings may override dashboard defaults until the next change. Older personalized ZIPs continue to work independently.

Before enabling 2.5 the integrated service snapshots the original and pilot SQLite files and original TV token into FRAME_DIR/before-2.5. It checks integrity and record counts before publishing the directory. Check /manage/health for snapshot_complete. This is a one-time on-volume snapshot, so keep independent backups. If the portal fails to start, check Railway storage and logs before making any changes. Leave existing data in place.

## Original household

- Keep FRAME_DIR, FRAME_PASSWORD, FAMILY, TELNYX_NUMBER, TELNYX_PUBLIC_KEY, the Railway public domain and Telnyx profile unchanged. Keep a single replica and worker. Never commit personal data, access codes or personalized Roku ZIPs.
- The first successful portal startup creates a private before-portal directory in FRAME_DIR containing a checked SQLite backup of family.sqlite and a copy of tv-token. A failure disables the portal while the original worker keeps running. The folder is on the same disk and is not disaster recovery. Keep separate Railway volume backups and protect the Railway variables.
- The original TV keeps using /feed and /image, and GET /roku stays compatible. By default it cycles through the latest 100 photos. An assigned playlist can narrow the selection. Older originals remain in the dashboard archive. Monitor volume usage and capacity because the full archive now grows. Images already removed before this release cannot be restored by the update.
- Sign in at /manage/ with the existing private FRAME_PASSWORD. This is organizer access. Never share this password with other families. Your protected household counts as one of five. The dashboard saves original sender changes as overrides to FAMILY. If the portal is disabled, the original FAMILY variable alone applies. New households use separate codes and cannot delete, revoke or reset the original family.
- To disable the dashboard set FRAME_PORTAL=off and redeploy. The original app stays active and the extra households pause. Restore by removing the flag and redeploying. Do not revert to the old 100-photo pruning code after the archive grows. Do not overwrite the live database with the snapshot, which would lose later arrivals.

## Invite the next household

1. Obtain a different MMS-enabled number for each additional household. Confirm pricing first. Assign it to the existing Telnyx profile with the same /telnyx webhook. Do not replace the original number or change any existing variables.
2. On /manage/ register the new number and household name. Use a private invitation as described above. Registration does not buy or configure a number.
3. The household signs in at the same address, approves its own senders, then texts a test JPEG to its dedicated number. Refresh the web gallery to check delivery. A valid signed message must match the destination and approved sender. Only single-recipient messages are supported for additional families.
4. Download /manage/tv.zip and install it intact using the Roku developer installer. This replaces the sideloaded channel. The ZIP contains the public server address and no credentials. Open it, scan the QR or enter the eight digits at /manage/, sign in with the family code and confirm the matching TV. The administrator can pair the original household via My family. Only approve codes on a TV you control.
5. Confirm separation with a second household before filling the remaining places. A shared sender can be approved differently in each gallery. Storage for new households is under households-v2 on the existing volume. All galleries keep their archive. Monitor disk space as photos accumulate.

## Operational boundaries

The new households use revocable codes and read-only TV credentials. Sign out after use. Organizers can issue temporary recovery codes for verified owners. Only household controls can disconnect a paired TV. MMS is not end-to-end encrypted. Deletion does not remove previously downloaded or provider copies. Use invite-only testing with consent. No billing, public signup or automatic phone provisioning is enabled.

Run Python 3.12 with dependencies from requirements.txt. From the repository root run `python -m unittest -v test_upgrade`, then from pilot/ run `python -m unittest -v`. Tests use temporary data and simulated messages.

## Roku 2.5

The original household downloads FamilyFrame-2.5.zip from /roku using the existing family login. Keep the ZIP private. Upload it intact through the TV's local developer installer and choose Replace or Install. Do not delete the Railway volume or reset access. The old installation keeps working with /feed and /image. The fallback /roku?classic=true builds the original TV package with the same token and server. Use /manage/tv.zip for QR pairing. No personalized download is needed for a new TV.

Press Up to open the settings panel. Use Up and Down for the row and Left and Right for values. OK saves settings to that Roku, Back cancels. Down outside the menu recalls captions. OK or Play pauses, Left and Right browse. Settings include seven frame styles, three surrounds, three caption settings plus manual recall, and slide times of 10, 15, 30 and 60 seconds.

Each frame now touches all four screen edges. Portraits share one outer frame in Pair portraits. Choose Fill and crop if you want the image to cover the entire opening.

On supported TVs, select Family Frame under Settings > Theme > Screensavers. Preview, set it as the screensaver, then choose a wait time. Idle mode uses saved settings, hides setup messages and fades visible captions. Anyone near the TV can see the photos when it idles. Press Home to exit. The slideshow continues making network requests while active. To prevent scheduled shutdown, check Settings > System > Power > Auto power savings and the sleep timer. Roku controls idle activation and power.

Smart fit preserves the whole photo unless less than 9% would be cropped. Whole photo never crops. Fill and crop is explicit center cropping. Pair portraits groups consecutive portrait candidates in the latest 100 pictures, keeping intervening landscapes as individual slides. A leftover portrait is shown by itself. Captions fade after four seconds by default.

The authenticated /slides and /slide/{id} endpoints compute the slideshow without editing the photos table. Rendered JPEGs are cached in bounded memory. These endpoints also exist within /manage for additional households. The classic ZIP remains in channel.zip. Version 2.5 is generated from pilot/roku for both download routes. Run python -m unittest -v from this root and again inside pilot/.
