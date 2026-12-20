"""Fetch a film's plot section from Wikipedia (CC BY-SA) to use as RAG context for new films."""
from __future__ import annotations

import os
import re
import threading
import time
from typing import List, Optional

import httpx

API = "https://en.wikipedia.org/w/api.php"
HEAD = re.compile(r"^==\s*([^=].*?)\s*==\s*$", re.M)


def extract_plot(wikitext_extract: str) -> str:
    """Take the 'Plot'/'Synopsis' section out of an `exsectionformat=wiki` extract."""
    heads = list(HEAD.finditer(wikitext_extract))
    for i, h in enumerate(heads):
        if h.group(1).strip().lower() in ("plot", "synopsis", "premise", "story", "plot summary"):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(wikitext_extract)
            body = wikitext_extract[h.end():end]
            body = re.sub(r"^=+.*?=+\s*$", "", body, flags=re.M)  # drop sub-headings
            return " ".join(body.split())
    return ""


class WikipediaClient:
    def __init__(self, client: Optional[httpx.Client] = None) -> None:
        contact = os.getenv("WIKIPEDIA_CONTACT") or "https://github.com/LaGGod7/Cinelog"
        self.http = client or httpx.Client(
            timeout=20,
            headers={"User-Agent": f"CineLogBot/1.0 ({contact})", "Accept-Encoding": "gzip"},
        )
        self._lock = threading.Lock()
        self._last_request = 0.0
        self._retry_after = 0.0
        self._blocked = False

    def _extract(self, title: str) -> str:
        with self._lock:
            if self._blocked:
                raise RuntimeError("Wikipedia access rejected (403); check Wikimedia robot policy.")
            if time.monotonic() < self._retry_after:
                raise RuntimeError("Wikipedia temporarily rate-limited.")
            elapsed = time.monotonic() - self._last_request
            if elapsed < 2:
                time.sleep(2 - elapsed)
            self._last_request = time.monotonic()
            r = self.http.get(API, params={"action": "query", "prop": "extracts", "explaintext": 1,
                                           "exsectionformat": "wiki", "redirects": 1, "titles": title, "format": "json"})
            if r.status_code == 403:
                self._blocked = True
                raise RuntimeError("Wikipedia rejected the request (403); stop and check Wikimedia robot policy.")
            if r.status_code in (429, 503):
                try:
                    wait = float(r.headers.get("Retry-After", "60"))
                except ValueError:
                    wait = 300
                self._retry_after = time.monotonic() + max(60, wait)
                raise RuntimeError("Wikipedia temporarily unavailable.")
            r.raise_for_status()
            data = r.json()
            if "error" in data:
                raise RuntimeError(f"Wikipedia API error: {data['error']}")
            pages = data.get("query", {}).get("pages", {})
            for p in pages.values():
                if "missing" not in p:
                    return p.get("extract", "") or ""
            return ""

    def plot_for(self, title: str, year: Optional[int]) -> str:
        cands: List[str] = []
        if year:
            cands.append(f"{title} ({year} film)")
        cands += [f"{title} (film)", title]
        for c in cands:
            plot = extract_plot(self._extract(c))
            if len(plot) > 200:
                return plot
        return ""
