# Optional web smoke test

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
```

To use Playwright's bundled Chromium, install the browser once, then run the test without a flag.

```sh
python -m playwright install chromium
python -B qa/web_smoke.py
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

Success prints `PASS`. A failed check exits with a nonzero status. Run with Python assertions enabled.

Package and browser installation can require internet access. The test itself starts a temporary server on a random loopback port and blocks off-site page requests. It accepts no target URL. The app runs with cleared deployment settings, generated credentials, fictional numbers and a disposable gallery. A locally signed webhook and a sample JPEG stand in for guest messaging. The browser profile and gallery are discarded at the end. No Railway account, Telnyx credentials or Roku hardware are needed.
