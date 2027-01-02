# Framelee release checks

## Upgrade, rollback and restore

Run all three commands from the repository root with the app dependencies, Python assertions enabled and the baseline releases below available in local Git history.

```sh
python -B qa/rehearse_plans.py
python -B qa/rehearse_family.py
python -B qa/rehearse_admin.py
```

Each command extracts its baseline with `git archive` and opens the same synthetic volume with each service in a separate process. The checks use temporary directories, generated credentials and in-process HTTP requests. They accept no service URL. They compare every original record before exercising the upgrade, check the exact additional tables in each database, roll back the application code and verify an encrypted export restored to a fresh directory.

- **Administrator dashboard and messaging** exercises both 4.1 (`3c1ef5fc61e336c9575bec2a0af3ecce3c24cd58`) and the earlier sharing release (`1061c4692041a47984c24739bc37db4d8070a089`). It verifies the exact three new SMS tables over 4.1, administrator data, existing sessions, gallery contents, TV permissions, locked sending, disabled billing, code rollback and encrypted restore.
- **Plans** starts at 3.1 (`f01b1c40900ab40e78ba554acc8d860ae0a1a7a9`). It verifies complimentary plan coverage, overage protection, earlier logins, existing TV credentials, pending TV approval and queued MMS delivery. Expect two `PASS` lines.
- **Family TV sharing** starts at 4.0 (`cea70ca7a3cc1c8b3292e119a57d2bd187d65452`). It checks the original TV credential, JPEG and device records byte for byte, earlier Amazon permissions, a sender opt-out, two preview clients and private playback. The old service edits and reverts a caption and restores removed photos. The upgraded and restored services must reject stale owner selections, member reviews and TV requests. Expect three `PASS` lines and exit status zero.

## Browser checks

Run `python -B qa/messaging_smoke.py --chrome` alongside the other browser checks. The loopback server uses fictional numbers and blocks outbound messages. This verifies the public notice, stale settings, paused controls, the stronger release lock, masked activity, phone layouts and role switching.

Run from the repository root with Python 3.12 or 3.13. Keep Playwright in a separate environment outside the production app.

```sh
python -m venv ../framelee-web-qa
```

Activate the environment in PowerShell with `..\framelee-web-qa\Scripts\Activate.ps1` or in Bash with `source ../framelee-web-qa/bin/activate`. Install the app dependencies and Playwright once.

```sh
python -m pip install -r requirements.txt playwright
```

If Google Chrome is installed, run the test with a fresh headless Chrome profile.

```sh
python -B qa/web_smoke.py --chrome
python -B qa/family_smoke.py --chrome
python -B qa/admin_smoke.py --chrome
```

To use Playwright's bundled Chromium, install the browser once, then run the test without a flag.

```sh
python -m playwright install chromium
python -B qa/web_smoke.py
python -B qa/family_smoke.py
python -B qa/admin_smoke.py
```

## What the test checks

- Open privacy and reporting guidance on a phone-sized page, switch topics without losing text, and confirm a fictional deletion request creates a local support ticket. The test household still signs in afterwards.
- Pair an isolated sample viewer and confirm that only three demo images are listed.
- Switch between the public Personal and Business demos and approve a sample.
- Preview a sample in the public slide designer and download the original 1080p slide while editing the next one.
- Sign in as a household owner, upload a local JPEG, edit its caption, download it and update a sender.
- Pair one simulated TV, open the mobile preview and check the TV feed.
- Connect a separate Appstore TV, accept the rules, check that the gallery starts empty, then verify a new opted-in upload appears.
- Switch to Business, confirm the Personal library and previous TV slide are inaccessible, then review and approve a guest submission.
- Switch back to Personal, confirm a second Business tab waits for explicit reopening, verify the family slideshow returns and sign out.
- Check the shared plan comparison at phone, tablet and desktop widths. Confirm usage updates after uploads and across modes.
- Verify that the promotion scheduler opens separately and that legacy connections are distinguished from pairings.
- Cancel a grant for the protected original family. Simulate a conflicting administrator change, recheck the updated plan, and confirm a no-charge change on a separate household.
- Switch between the administrator and My family, sign in as an owner with two paired TVs on Free, and confirm a failed usage read leaves the photo library available.
- In the family test, review saved photos, verify a contributor by matching the code on a separate phone screen, choose a subset and withdraw sharing. Exercise saved agreements, a named TV, stale forms and Personal and Business separation.

Success prints `PASS`. A failed check exits with a nonzero status. Run with Python assertions enabled.

Package and browser installation can require internet access. The test itself starts a temporary server on a random loopback port and blocks off-site page requests. It accepts no target URL. The app runs with cleared deployment settings, generated credentials, fictional numbers and a disposable gallery. A locally signed webhook and a sample JPEG stand in for guest messaging. The browser profile and gallery are discarded at the end. No Railway account, Telnyx credentials or Roku hardware are needed.
