"""NFR-08, scripted part: how many clicks does it take to log a film, on a phone (360 px) and on a laptop?

    python -m scripts.log_flow_check http://localhost:8000

The timed test with 10 real people is separate (docs/s9/USABILITY_TEST.md); this script checks the click budget
(<= 3) and that the flow works at 360 px. It counts only real mouse / touch clicks; typing the title and pressing Enter
are keyboard actions. Flow: Home > "Start typing a film title... Log it" bar (click 1) > type "Incep" + Enter >
4 stars (click 2) > "Post to diary" (click 3) > the diary has the entry.
Needs the demo data (seed_demo) and Playwright with Chromium (CHROME_PATH may point at an installed Chrome).
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
import uuid

import httpx
from playwright.async_api import async_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"


async def run(browser, width, height, mobile):
    email = f"flow{uuid.uuid4().hex[:8]}@cinelog.dev"
    c = httpx.Client(base_url=BASE + "/api", timeout=15)
    c.post("/auth/register", json={"email": email, "password": "password123", "display_name": "Flow"}).raise_for_status()
    ctx = await browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile, has_touch=mobile)
    await ctx.add_cookies([{"name": k, "value": v, "url": BASE} for k, v in c.cookies.items()])
    page = await ctx.new_page()
    await page.goto(BASE + "/"); await page.wait_for_selector("text=Log it")
    clicks = 0
    t0 = time.perf_counter()
    await page.locator(".field.lift", has_text="Log it").first.click(); clicks += 1
    box = page.locator(".modal input").first
    await box.wait_for(); await box.type("Incep", delay=40)
    await page.wait_for_selector(".ac-list li.on")
    await box.press("Enter")
    await page.wait_for_selector("text=I watched")
    title = (await page.locator(".modal .h2").first.inner_text()).strip()
    await page.locator(".modal .stars.live > span").nth(3).locator("i.r").click(); clicks += 1
    await page.locator(".modal button", has_text="Post to diary").click(); clicks += 1
    await page.wait_for_selector(".modal", state="detached")
    secs = time.perf_counter() - t0
    diary = c.get("/diary").json()
    entries = diary if isinstance(diary, list) else diary.get("entries", diary.get("items", []))
    ok = any((e.get("film") or {}).get("title", e.get("title")) == title for e in entries) if entries else False
    await ctx.close()
    return title, clicks, secs, ok


async def main() -> int:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("CHROME_PATH") or None, args=["--no-sandbox"])
        bad = 0
        for name, w, h, m in (("phone 360x740", 360, 740, True), ("laptop 1366x768", 1366, 768, False)):
            title, clicks, secs, ok = await run(browser, w, h, m)
            good = clicks <= 3 and ok
            bad += not good
            print(f"{name:16s} logged '{title}' in {clicks} clicks, {secs:.1f} s scripted, saved in diary: {ok} "
                  f"-> {'PASS' if good else 'FAIL'} (<= 3 clicks)")
        await browser.close()
    print("NFR-08 click budget: " + ("PASS" if not bad else "FAIL") + ". The 30-second median needs the 10-person test.")
    return bad


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
