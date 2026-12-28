# Framelee Business and service health

Use the frame owner’s dashboard for public displays, guest cards and staff access. A reviewer can work through pending guest photos on one frame. Only an administrator can see service health.

## Open a public display

**Business setup** opens when you activate a Business account. On later visits, expand it below the dashboard tabs. You can use each shortcut independently and collapse the guide at any time. If your frame is in Personal mode, choose **Frame mode** and switch to **Business** first. An administrator managing the original frame starts from **My family**.

1. Keep the TV out of public view. Choose **Check TV settings**. Pair a TV if needed, then open **Settings** for each public screen under **TVs & slideshow**. Set **Playback mode** to **Business only** and save. Check older Roku packages too. **Follow this frame** follows the selected mode. **Personal only** can show family photos in Personal mode. **Business only** goes dark when the frame switches to Personal.
2. Choose **View guest card**. Confirm the assigned photo number and download the PNG or print a 4 × 6 inch card. Scan it on a phone and check the recipient before putting it out.
3. Send a test photo and choose **Review photos**. Check the photo and caption before approval. You can also choose **Make a slide** to create a promotion without waiting for a guest submission.
4. Choose **Preview slides** to see the current rotation. To preview a particular TV, select **Preview** on its card under **TVs & slideshow**.
5. Check each physical TV after it refreshes. A browser preview cannot confirm what the TV currently shows. A paused or offline player can keep a previously downloaded image on screen. For immediate privacy, turn off or cover the display. **Pause all TVs** affects connected screens on their next refresh.

The QR code opens the phone’s messaging app with the photo number. Guests attach a photo, optionally add a caption and send it directly to that number. They need no account. Scanning alone sends nothing. The printed number is public, so take down the cards before ending the event or changing the frame’s use.

## Review guest photos

- Open **Review** to see incoming photos. The visible review queue checks for changes about every eight seconds. **Refresh queue** checks immediately. New arrivals preserve a caption in progress and an enlarged photo. Unsaved edits are local to this page.
- Enlarge each photo, check permission for public display and remove private details from the caption. **Approve** publishes the photo as Guest. **Reject** permanently discards the pending submission. The first reviewer to decide a photo settles it.
- The inbox holds 50 pending items, including downloads in progress. Group messages are excluded. Low storage or a full queue can prevent new submissions from entering the queue. Review pending items, check storage and ask for a resend once capacity returns.
- **Business → Guest photo lifetime** defaults to **Keep until removed**. Changes apply to new approvals and restores in the current dashboard. They leave existing deadlines unchanged. The server stops serving an expired photo to TVs at its deadline. The worker moves it to Business **Removed photos** on a later pass. Removed photos still use storage.

## Restore a guest photo

1. Open **Photos → Removed photos**. Use the thumbnails to find the image, then choose **Review**. Check the larger image and caption, especially if multiple submissions have no caption. **Cancel** leaves the photo in Removed photos.
2. Read the lifetime in the confirmation. **Restore to TV** makes the photo eligible for immediate public display without another approval. The current guest lifetime starts again at restore time. **Keep until removed** sets no deadline.
3. If another dashboard changed the lifetime, refresh the gallery and review the photo again. Older clients retain their previous restore behavior and can return a guest photo indefinitely. Use the current dashboard for time-limited events.

Personal and Business galleries, including removed photos, stay separate. Switching to Personal ends staff sessions. Returning to Business restores the Business gallery and lets existing reviewers sign in again.

## Give a teammate review access

1. In **Business → Staff reviewers**, enter a distinct name and select **Create private link**. Copy the invitation before closing the panel. Share the link privately with that person. Framelee sends no text or email for this step.
2. The reviewer opens the single-use link within 24 hours in a separate browser or device, chooses a password of at least 12 characters and saves the assigned username. For later shifts, use the reviewer address shown in the panel. On an integrated installation the path is `/manage/staff/`.
3. Reviewers can inspect pending photos, edit public captions and approve or reject submissions. They cannot browse the gallery, retrieve already reviewed photos, change settings or invite other reviewers.
4. Use **Sign out** after a shift, especially on shared devices. A reviewer session lasts up to eight hours. Signing in again ends that reviewer’s earlier session. A dashboard login in the same browser blocks reviewer access.
5. For a lost link, forgotten password or departing teammate, choose **Revoke**. This invalidates the invitation, credentials and current session. A connected review page clears on its next authorization check. Create a fresh invitation if access is still needed.

Each frame supports 20 reviewer records including unused and expired invitations. Revoke unused entries to free space. Resetting an enrolled household’s access clears its reviewer accounts and invitations too.

## Publish promotions

In **Business**, choose **Design a slide** for a 16 × 9 template, or **Upload artwork** for a JPEG, PNG or WebP image up to 10 MiB. Put all public text in the artwork. The management title is private. Choose **Review & publish** to preview the slide, pause it or set a schedule.

- Pick the venue’s time zone and at least one weekday. Start and end dates are inclusive and independently optional. Leave both times empty for an all-day slide. Otherwise the start time is included and the end time is excluded.
- Overnight hours belong to the starting day. A Friday slide from 22:00 to 02:00 can finish on Saturday morning, even if Friday is the last selected date. The selected time zone’s clock changes apply.
- **Pause** keeps the schedule. **Resume** still observes it. **Schedule** edits it. If another dashboard changed timing, refresh and check the latest rule before saving again. **Delete** permanently removes the slide.
- A frame holds up to 12 promotions. Set rotation after 1, 3, 5 or 10 photo slides. Remaining eligible promotions play at the end. If no guest photos are available, eligible promotions can play alone. TVs pick up changes when they refresh.

## Read service health

Open **Administrator → Service health**. Choose **Refresh health** for a new sample. The panel reads local storage and databases. It makes no provider inquiries. Times appear in the browser’s local time zone.

| Reading | Interpretation and action |
| --- | --- |
| Volume free and next snapshot estimate | The estimate uses the live SQLite file sizes plus a 64 MiB reserve, matching the local upgrade snapshot check. Space can change during a copy. Expand storage before uploads or a snapshot if space is low. |
| Latest local snapshot | The panel counts local `before-*` directories containing a completion marker, family database and original TV credential file. It uses the marker time and flags a missing registry. A marker alone cannot verify integrity. The oldest compatibility copy, `before-portal`, has no marker. |
| Media | Expand a frame for counts and stored image bytes, including both galleries, removed photos, pending reviews, promotions and the watermark. SQLite metadata, other tables and reusable pages explain differences from the database file size. |
| Downloads | Counts are per attachment. Retrying items are a subset of queued items. Completed guest downloads await review. Failed means the worker exhausted retries. History starts at the displayed time. Earlier outcomes and some older arrival times are unknown. Check storage and attachment errors before requesting a new JPEG. |
| TV activity | Pairings and older package authorization are separate. Recent activity counts authorized TV identities that requested a feed in the last two minutes. Several screens using one package can share an identity. Check-ins are best effort, recorded at most once a minute per identity. Verify the physical screen, pairing, playback mode and connection if a TV is missing. |
| Unavailable frame | A busy or unreadable gallery can leave other frames available. Refresh during a quiet period and check volume access if the problem persists. |

**Check databases** starts a read-only SQLite quick check and foreign-key check of the registry and live galleries. It skips files over 128 MiB or beyond a combined 256 MiB budget. A short time limit can also leave a database unchecked. Allow at least 30 seconds between checks. If any check fails, preserve the current volume and verify a separate backup before making changes.

Local snapshots share the service volume. The panel cannot confirm offsite copies, provider quotas or recovery readiness. Follow the [encrypted backup and recovery guide](backup-restore.md) for an independent export, verification and isolated restore rehearsal.
