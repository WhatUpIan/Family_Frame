# Monthly photo usage

Open **Administrator → Service health → Monthly photo usage**. Choose **Refresh health** to update the sample. The first column of numbers covers the current UTC calendar month through the sample time. The next column covers the previous UTC calendar month. Expand a frame under **Frame details** for its own counts and tracking start time.

## What counts

| Reading | When Framelee counts it |
| --- | --- |
| Personal messages | The first accepted photo attachment from a message enters the Personal inbox. |
| Guest messages | The first accepted photo attachment from a message enters the Business inbox. Guest submissions count before review. |
| Personal and guest attachments | Each new image part enters the corresponding inbox. A later download or conversion failure leaves this count unchanged. |
| Guest photos approved or rejected | An owner or staff reviewer completes the decision. A decision belongs to the month of review, even if the submission arrived earlier. Removing, expiring or restoring a photo has no effect on review totals. |

One message with three accepted photos adds one message and three attachments. Framelee uses its existing inbox record to ignore repeated deliveries and download retries. If only one photo initially fits in the queue, a later retry that adds the remaining two photos increases the attachment count by two. The message count stays unchanged. The new parts count in the month and mode in which they enter the inbox.

Text-only messages, filtered media, unapproved Personal senders, excluded guest group messages and submissions blocked by capacity add nothing. Direct browser uploads, logos and promotional artwork are outside this report. Use **Photo message downloads** in each frame’s details to inspect queued, completed and failed downloads separately.

## Read the coverage

- **Frames reporting** compares the number contributing to each month with the number of frames in the current dashboard. A missing or unreadable frame can make the totals partial.
- **Midmonth starts** counts reporting frames where tracking began after the start of that UTC month. Their totals cover only the tracked portion.
- **0** means no activity was recorded for the available period. **—** means no tracking history was available. Installation adds no counts for older messages or photos.

Tracking is best effort. The optional counters share the existing receipt and review transactions. If the counters are unavailable, photo handling can continue and the report may undercount. There is no reconstruction of missing activity. The report measures Framelee’s own processing. It cannot determine provider usage, prices or charges.

## Download totals

**Download totals CSV** saves two rows in `Framelee-monthly-totals.csv`. Each row includes the UTC month and sample time, current frame count, reporting frame count, midmonth starts and six usage totals. Empty usage cells mean unknown history. The download is unavailable when both months lack history.

The browser creates the file from the displayed service totals. It includes no per-frame rows, names, phone numbers, message IDs, captions, credentials or images. The per-gallery `usage_monthly` table stores one installation marker and at most one row of aggregate counters per month. It adds no identifier or content log. No provider request is made.
