# Family Frame 2.0 · five-household pilot

This directory is a self-contained build. Use the pilot-v2 branch and the /pilot service root. Files at the repository root belong to the original service. Do not point the original service, messaging profile, domain or storage at this build.

## First household

1. In a **new Railway project**, select this repository and branch pilot-v2. Set Root Directory to /pilot so Railway uses the pilot Dockerfile. Mount a **new** persistent volume at /pilot-data. Keep one replica and one Uvicorn worker. Never clone the production volume or copy the old service variables. The program refuses known legacy variables and database paths.
2. In this new service only, set PILOT_ADMIN to a fresh random access code from a password manager (at least 32 ASCII characters, preferably 48 alphanumeric). Set PILOT_PUBLIC_KEY to the Telnyx account's base64 Ed25519 **public** key. No Telnyx API key is needed. PILOT_DIR defaults to /pilot-data in Docker. Keep all values, phone numbers, private ZIPs and family data out of GitHub.
3. Generate a public HTTPS domain in Railway for the app's listening port. Redeploy so RAILWAY_PUBLIC_DOMAIN is available. Check /health for {"ok":true,"edition":"pilot-v2"}. If the edition is missing, stop and check the branch and service root.
4. In Telnyx create a **separate** v2 messaging profile for the pilot, with the standard webhook https://YOUR-PILOT-DOMAIN/pilot/inbound. Use one new inbound MMS number per household. Leave the working number attached to its original profile. Buying numbers and running a second service can incur fees. Begin with one spare number.
5. Visit the pilot domain. Enter PILOT_ADMIN. Register the household and its actual dedicated number. Enrollment records the number locally and does not purchase it or change Telnyx. Give the household the one-time-displayed, reusable private code using a secure channel. Sign out. A reset replaces the household code and revokes TV access.
6. The household opens the same page, enters its code, adds its approved senders and texts a JPEG from one of them directly to the new number. Choose Refresh. Confirm sender and caption. No Roku is needed to test web delivery.
7. Download the household's TV ZIP. It contains a private read-only token. Keep it zipped. Use a **spare Roku** in developer mode for installation. A Roku has one sideload slot and installing this package replaces the developer app. Leave the original TV alone. Use the device's local installer with rokudev, upload and install. The TV should show the new dedicated number if the gallery is empty. Verify arrival within a refresh cycle after processing. Left and right browse, OK pauses, Down toggles captions. The app must be open.
8. Downloading another ZIP revokes the previous TV token. Revoke also stops future reads without changing sender or owner access. A connected TV clears its gallery when it receives a denial. Offline devices may retain previously loaded content. Deleting an image removes it from the gallery, not from carriers, backups or previously downloaded files.

## Ramp-up and rollback

- Confirm the first test image appears on both the web and spare TV. Add a second pilot household with another number. Authorize the same sender in both, send a different test image to each, and verify the other gallery stays unchanged. Check unapproved sender rejection, deletion, restart persistence and revocation before inviting the remaining three.
- A 204 means the signed event was handled. Unknown destinations, unauthorized senders, group messages with multiple destinations, and text-only messages are ignored. A 403 indicates signature or timestamp failure. Review pilot deployment logs for download or conversion failures. Five failed attempts discard the attachment URL. Send a new message after fixing delivery.
- To pause, disable only the pilot profile's inbound webhook and stop the pilot service. To resume, restore the pilot settings with the same volume. For backups, stop writes and snapshot the entire private volume. Test restores separately. The volume contains personal data.
- Budget and track actual usage before inviting more people. The server still serves images directly. Roku uses a small eight-photo temporary cache. Large repeating galleries can still incur substantial transfer fees.

## Scope and limits

Each household has its own SQLite gallery, bounded to its latest 100 photos. The registry stores names, destination and approved sender numbers and hashes of generated access codes. A single worker handles retries across all five inboxes. The same sender can belong to two families. Direct messages are routed by destination, then authorized by sender. HTTP requests carry credentials in Authorization headers. No public signup, email recovery, billing, QR pairing, automatic number provisioning, or automatic Roku updates. One active TV credential per household. No background screensaver.

This is an invite-only test. Operator access can reset household credentials. Sender number checks do not prove identity. MMS is not end-to-end encrypted. Use trusted participants and non-sensitive test photos. Get consent before adding real families. Establish retention, backup and account deletion procedures, abuse controls and platform approvals before a public launch.

## Local verification

From this directory use Python 3.12 and a fresh virtual environment.

    python -m pip install -r requirements.txt
    python -m unittest -v

The suite uses temporary storage, generated keys and simulated image downloads. It requires no accounts. To check the Roku source from the roku directory run BrighterScript 0.73.10 with `bsc --create-package false --copy-to-staging false`. The authenticated server inserts config.json at download time. Never commit that file or the personalized package.
