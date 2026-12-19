"""Browser test of the real site: book, read the code in the dev outbox, confirm, cancel.

Not part of the normal test run. Needs a running site with SMS_BACKEND=outbox, demo data
and a staff account (see README "End-to-end browser test"):

    E2E_BASE_URL=http://localhost:8000 E2E_STAFF_USER=... E2E_STAFF_PASSWORD=... \
      uv run --group e2e pytest tests/e2e -o addopts="" -p no:django --confcutdir=tests/e2e

Set E2E_BROWSER_CHANNEL=msedge or chrome to use an installed browser instead of running
``playwright install chromium``. E2E_INSECURE=1 accepts a self-signed certificate (the
production stack tried on localhost, docs/deployment.md section 11).
"""

import os
import re
from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.e2e

BASE_URL = os.environ.get("E2E_BASE_URL", "").rstrip("/")
if not BASE_URL:
    pytest.skip("E2E_BASE_URL is not set", allow_module_level=True)
sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        channel = os.environ.get("E2E_BROWSER_CHANNEL") or None
        browser = p.chromium.launch(channel=channel)
        yield Browser(browser, insecure=os.environ.get("E2E_INSECURE") == "1")
        browser.close()


class Browser:
    """Fresh, isolated pages and contexts, optionally accepting a self-signed certificate."""

    def __init__(self, browser, insecure: bool) -> None:
        self._browser = browser
        self._options = {"ignore_https_errors": insecure}

    def new_context(self, **kwargs):
        return self._browser.new_context(**self._options, **kwargs)

    def new_page(self, **kwargs):
        return self._browser.new_page(**self._options, **kwargs)


def latest_code(browser, phone_tail: str) -> str:
    """Log in as staff in a separate context and read the newest code for the phone."""
    context = browser.new_context()
    page = context.new_page()
    page.goto(f"{BASE_URL}/dev/outbox/")
    page.fill("input[name=username]", os.environ["E2E_STAFF_USER"])
    page.fill("input[name=password]", os.environ["E2E_STAFF_PASSWORD"])
    page.click("[type=submit]")
    page.wait_for_url(re.compile(r"/dev/outbox/"))
    row = page.locator("tr", has_text=phone_tail).filter(has_text=re.compile(r"\d{6}")).first
    code = re.search(r"(\d{6})", row.locator(".outbox__body").inner_text()).group(1)
    context.close()
    return code


def test_book_confirm_and_cancel(browser):
    page = browser.new_page()
    page.goto(f"{BASE_URL}/pl/")
    assert not page.context.cookies(), "the landing page must set no cookies"
    page.get_by_role("link", name="Zarezerwuj online").first.click()
    page.locator("a.choice").first.click()  # first service
    page.locator("a.choice--any").click()  # any barber
    page.locator("a.day").last.click()  # far enough ahead to cancel online
    page.locator("a.time").first.click()
    phone = "500" + str(os.getpid() % 1000000).zfill(6)
    page.fill("input[name=first_name]", "Test")
    page.fill("input[name=phone]", phone)
    page.check("input[name=consent]")
    page.get_by_role("button", name="Wyślij mi kod").click()
    page.wait_for_url(re.compile(r"/pl/rezerwacja/kod/"))

    page.fill("input[name=code]", latest_code(browser, phone[-3:]))
    page.get_by_role("button", name="Potwierdź rezerwację").click()
    page.wait_for_url(re.compile(r"/pl/rezerwacja/wizyta/"))
    assert page.get_by_text("Rezerwacja potwierdzona").is_visible()

    page.get_by_role("button", name="Odwołaj rezerwację").click()
    assert page.get_by_text("Rezerwacja została odwołana").is_visible()
    page.close()


def test_map_loads_only_after_click(browser):
    page = browser.new_page()
    requests = []
    page.on("request", lambda r: requests.append(r.url))
    page.goto(f"{BASE_URL}/pl/")
    button = page.locator("[data-map-embed]")
    if not button.count():
        pytest.skip("no interactive map configured")
    # Nothing is requested from the map provider before the click. (Other hosts are not
    # checked here: antivirus software may inject its own scripts into pages.)
    provider = urlparse(button.get_attribute("data-map-embed")).netloc
    assert not [url for url in requests if urlparse(url).netloc == provider]
    assert page.locator("iframe").count() == 0
    button.click()
    frame = page.locator("iframe.map__frame")
    frame.wait_for()
    assert frame.get_attribute("src").startswith("https://")
    page.close()
