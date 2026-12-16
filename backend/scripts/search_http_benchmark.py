"""NFR-01 over HTTP (PT-01b): autocomplete p95 <= 100 ms with 10,000 titles in the catalogue, measured end to end.

    python -m scripts.search_http_benchmark                 # 10,000 titles, 1,000 queries
    python -m scripts.search_http_benchmark --titles 20000

PT-01 timed the Trie inside the process (0.004 ms). This one fills a fresh database with N films, starts the real
server (uvicorn) on a free port and times 1,000 autocomplete requests through HTTP, so routing, the database session,
JSON and the network stack are all included. Prefixes are 2-5 letters taken from the titles. No TMDB key is used
(prefixes that find nothing locally would otherwise ask TMDB). Results go to stdout.
"""
from __future__ import annotations

import argparse
import os
import random
import socket
import statistics
import string
import tempfile
import threading
import time

import httpx
import uvicorn

from app.config import Settings
from app.main import create_app
from app.models import Film

SYL = ["ka", "ri", "mo", "ta", "lo", "ne", "sa", "vi", "do", "ra", "mi", "ko", "lu", "be", "ze", "ar", "on", "el"]
WORDS = ["Night", "River", "Shadow", "Summer", "Last", "Iron", "Silent", "Golden", "Lost", "Red", "Glass", "Winter",
         "Empire", "Dream", "Storm", "City", "Heart", "Fire", "Echo", "Garden"]


def title(rnd):
    word = "".join(rnd.choice(SYL) for _ in range(rnd.randint(2, 4))).capitalize()
    return f"{rnd.choice(WORDS)} {word}" if rnd.random() < 0.6 else f"{word} {rnd.choice(WORDS)}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--titles", type=int, default=10_000)
    ap.add_argument("--queries", type=int, default=1_000)
    a = ap.parse_args()
    rnd = random.Random(7)
    tmp = tempfile.mkdtemp(prefix="cinelog-search-")
    s = Settings(database_url=f"sqlite:///{tmp}/search.db", tmdb_api_key="", api_burst=10**6, api_rate=10**6,
                 sync_every_hours=0, model_dir=os.path.join(tmp, "nomodels"))
    app = create_app(s)
    titles = [title(rnd) for _ in range(a.titles)]
    with app.state.db.session() as db:
        for i, t in enumerate(titles):
            db.add(Film(tmdb_id=10**6 + i, title=t, year=1950 + i % 75, popularity=rnd.random() * 100))
    with app.state.db.session() as db:
        app.state.search.rebuild(db)
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    prefixes = [rnd.choice(titles).lower()[: rnd.randint(2, 5)] for _ in range(a.queries)]
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as c:
        for p in prefixes[:20]:
            c.get("/films/autocomplete", params={"q": p})           # warm-up
        times, empty = [], 0
        for p in prefixes:
            t0 = time.perf_counter()
            r = c.get("/films/autocomplete", params={"q": p})
            times.append((time.perf_counter() - t0) * 1000)
            r.raise_for_status()
            empty += not r.json()
    server.should_exit = True
    times.sort()
    p95 = times[int(0.95 * (len(times) - 1))]
    print(f"NFR-01 over HTTP: {a.titles:,} titles indexed ({app.state.search.size:,}), {a.queries:,} autocomplete requests "
          f"through uvicorn, {empty} with no suggestions")
    print(f"  mean {statistics.mean(times):.2f} ms   p50 {times[len(times) // 2]:.2f} ms   p95 {p95:.2f} ms   "
          f"max {times[-1]:.2f} ms   target p95 <= 100 ms -> {'PASS' if p95 <= 100 else 'FAIL'}")


if __name__ == "__main__":
    main()
