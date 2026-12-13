"""Open the public dashboard like a visitor so Streamlit Community Cloud doesn't put it
to sleep, and wake it if it already has. Run by .github/workflows/keep-awake.yml."""
import sys

from playwright.sync_api import sync_playwright

URL = "https://groww-app-review-analyst-agent.streamlit.app/"

with sync_playwright() as p:
    page = p.chromium.launch().new_page()
    page.goto(URL, wait_until="domcontentloaded", timeout=60_000)
    wake = page.get_by_role("button", name="Yes, get this app back up!")
    try:
        wake.wait_for(timeout=10_000)
        wake.click()
        print("App was asleep: wake-up requested.")
    except Exception:
        print("App is awake.")
    # The app renders inside the "streamlitApp" iframe (a status-page iframe sits beside it); wait for the home page heading to load
    try:
        page.frame_locator("iframe[title=\"streamlitApp\"]").get_by_role("heading", name="This week", exact=True, level=1).wait_for(timeout=180_000)
        print("Home page loaded.")
    except Exception as e:
        print(f"Home page did not load in time: {e}")
        sys.exit(1)
