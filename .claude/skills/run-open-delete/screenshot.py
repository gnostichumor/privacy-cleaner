#!/usr/bin/env python3
"""Screenshot the running privacy-cleaner dashboard (the web GUI surface).

The app has no off-the-shelf chromium-cli in this environment, so we drive
headless Chromium via Playwright (already a project dependency). Run against a
live container (see SKILL.md: `make run`).

Usage:
    .venv/bin/python .claude/skills/run-open-delete/screenshot.py [URL] [OUT.png]

Defaults: URL=http://127.0.0.1:8080  OUT=dashboard.png
If DASHBOARD_API_KEY is set on the server, pass it via the API_KEY env var so
the dashboard's fetches authenticate (the page reads it from localStorage).
"""

import os
import sys

from playwright.sync_api import sync_playwright

url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
out = sys.argv[2] if len(sys.argv) > 2 else "dashboard.png"
api_key = os.environ.get("API_KEY", "")

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    if api_key:
        # The dashboard reads its API key from localStorage (key: privacyCleanerApiKey).
        page.add_init_script(f"localStorage.setItem('privacyCleanerApiKey', {api_key!r})")
    page.goto(url, wait_until="networkidle")
    page.wait_for_timeout(1500)  # let the 4 panels finish their fetches
    page.screenshot(path=out, full_page=True)
    browser.close()
    print(f"wrote {out}")
