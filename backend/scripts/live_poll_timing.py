"""FR-17 check: a vote cast in one browser shows up in another browser within 2 seconds (WebSocket push).

    python -m scripts.live_poll_timing http://localhost:8000 [voters]

Start the site with LOGIN_PER_MINUTE=120 for this check: it signs in 2 + 2 x voters times within a minute, and the
normal limit (5 sign-ins per minute per address) would rightly refuse that.

Needs a running site with the demo data (seed_demo), Playwright and Chromium:
    pip install playwright && python -m playwright install chromium
Browser B (the watcher) keeps the club's Polls tab open. Each voter opens the same tab in their own browser and clicks
Vote; the time is measured from the click until B's page shows the new total, without B reloading anything.
"""
from __future__ import annotations

import asyncio
import os
import statistics
import sys
import time
import uuid

import httpx
from playwright.async_api import async_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"
VOTERS = int(sys.argv[2]) if len(sys.argv) > 2 else 5
CHROME = os.getenv("CHROME_PATH") or None


def api_client(email: str, password: str = "cinelog123", register_name: str = "") -> httpx.Client:
    c = httpx.Client(base_url=BASE + "/api", timeout=15)
    if register_name:
        r = c.post("/auth/register", json={"email": email, "password": password, "display_name": register_name})
    else:
        r = c.post("/auth/login", json={"email": email, "password": password})
    r.raise_for_status()
    c.headers["x-csrf-token"] = c.cookies.get("cl_csrf", "")
    return c


async def signed_in_page(browser, email, password="cinelog123"):
    ctx = await browser.new_context(viewport={"width": 1100, "height": 900})
    page = await ctx.new_page()
    await page.goto(BASE + "/login"); await page.wait_for_selector("input[type=email]")
    await page.fill("input[type=email]", email); await page.fill("input[type=password]", password)
    await page.click("form button.pill.ink"); await page.wait_for_timeout(1200)
    return page


async def open_polls(page, club_id, title):
    await page.goto(f"{BASE}/clubs/{club_id}")
    await page.locator(".seg > button", has_text="Polls").first.click()
    await page.wait_for_selector(f"text={title}")


async def main() -> int:
    conv = api_client("convener@cinelog.dev")
    club_id = conv.get("/clubs").json()[0]["id"]                      # the demo club the convener runs
    films = [f["id"] for f in conv.get("/films", params={"limit": 3}).json()["films"][:3]]
    title = f"Live timing check {uuid.uuid4().hex[:6]}"
    p = conv.post(f"/clubs/{club_id}/polls", json={"title": title, "film_ids": films[:3]}).json()
    conv.post(f"/polls/{p['id']}/open").raise_for_status()
    voters = []
    for i in range(VOTERS):
        email = f"live{uuid.uuid4().hex[:8]}@cinelog.dev"
        c = api_client(email, register_name=f"Live {i}")
        c.post(f"/clubs/{club_id}/join").raise_for_status()
        voters.append(email)

    times = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        watcher = await signed_in_page(browser, "convener@cinelog.dev")
        await open_polls(watcher, club_id, title)
        card = watcher.locator(".card", has_text=title).first
        for n, email in enumerate(voters, start=1):
            voter = await signed_in_page(browser, email, "cinelog123")
            await open_polls(voter, club_id, title)
            vcard = voter.locator(".card", has_text=title).first
            t0 = time.perf_counter()
            await vcard.locator("button", has_text="Vote").first.click()
            await card.locator(f"text={n} vote{'s' if n != 1 else ''}").first.wait_for(timeout=10_000)
            ms = (time.perf_counter() - t0) * 1000
            times.append(ms)
            print(f"vote {n}: watcher saw the new total after {ms:.0f} ms")
            await voter.context.close()
        await browser.close()
    print(f"\nFR-17 two-browser timing: {len(times)} votes, median {statistics.median(times):.0f} ms, "
          f"max {max(times):.0f} ms (target <= 2000 ms): {'PASS' if max(times) <= 2000 else 'FAIL'}")
    conv.post(f"/polls/{p['id']}/close")
    return 0 if max(times) <= 2000 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
