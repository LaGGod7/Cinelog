"""FR-16 / NFR-08: every page at 360 px (a small phone): does any content run off the screen?

    python -m scripts.mobile_check http://localhost:8000 logs/mobile_360

Signs in as the demo admin (seed_demo), opens each page at 360 x 740, saves a screenshot per page and lists elements
that stick out past the right edge without being inside a scrollable area. Needs Playwright + Chromium
(CHROME_PATH may point at an installed Chrome). The decorative poster fan on Home bleeds off the edge on purpose.
"""
import asyncio, json, os, sys
from playwright.async_api import async_playwright
BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"
OUT = sys.argv[2] if len(sys.argv) > 2 else "logs/mobile_360"
PAGES = ["/", "/discover", "/films/1", "/me", "/me/year", "/users/1", "/feed", "/lists", "/clubs", "/clubs/1", "/login", "/moderation", "/admin"]
JS = """() => {
  const W = document.documentElement.clientWidth, out = [];
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    if (r.width === 0 || cs.visibility === 'hidden' || cs.display === 'none') continue;
    if (r.right > W + 1) {
      let p = el.parentElement, clipped = false;
      while (p) { const s = getComputedStyle(p); if (!p.classList.contains('page') && /(auto|scroll|hidden|clip)/.test(s.overflowX)) { clipped = true; break } p = p.parentElement }
      if (!clipped) out.push({tag: el.tagName.toLowerCase(), cls: (el.className && el.className.baseVal === undefined ? el.className : '').toString().slice(0,60), right: Math.round(r.right), w: Math.round(r.width), text: (el.innerText||'').slice(0,40)})
    }
  }
  return {scrollW: document.documentElement.scrollWidth, W, over: out.slice(0, 12), nOver: out.length}
}"""
async def main():
    os.makedirs(OUT, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=os.getenv("CHROME_PATH") or None, args=["--no-sandbox"])
        ctx = await b.new_context(viewport={"width": 360, "height": 740}, device_scale_factor=1, is_mobile=True, has_touch=True)
        page = await ctx.new_page()
        await page.goto(BASE + "/login"); await page.wait_for_timeout(800)
        await page.fill("input[type=email]", "admin@cinelog.dev"); await page.fill("input[type=password]", "cinelog123")
        await page.click("form button.pill.ink"); await page.wait_for_timeout(1500)
        res = {}
        for path in PAGES:
            await page.goto(BASE + path); await page.wait_for_timeout(1500)
            r = await page.evaluate(JS); res[path] = r
            await page.screenshot(path=f"{OUT}/{path.strip('/').replace('/','_') or 'home'}.png", full_page=False)
            print(f"{path:14s} scrollWidth {r['scrollW']} / {r['W']}  overflowing elements {r['nOver']}")
            for o in r["over"][:6]: print("     ", o)
        json.dump(res, open(f"{OUT}/result.json","w"), indent=1)
        await b.close()
asyncio.run(main())
