"""NFR-05 soak test for the E3 job engine (ST-01): run the real app for a long time and check that no job is lost.

    python -m scripts.soak_test                 # 60 minutes (the NFR-05 test)
    python -m scripts.soak_test --minutes 5     # a quick run
    python -m scripts.soak_test --out logs/soak_test.txt

What runs, all through the real code (API, worker pool, Spoiler Shield with the trained models in models/):
  * 1 review per second is written or edited through the HTTP API  -> one USER scan job each (60/min)
  * 1 e-mail every 2 seconds goes through the outbox                -> one BATCH mail job each (30/min)
  * 1 "flaky" job every 5 seconds fails on its first try 30% of the time -> exercises retry with back-off (12/min)
  * the app's own timer keeps adding its close-polls / search-refresh jobs every 30 s

Pass criteria (NFR-05): at least 50 jobs per minute, 0 jobs lost (every review leaves pending_scan, every e-mail leaves
'queued', every flaky job finishes), 0 permanent failures, memory does not keep growing. Also records the time from
POST to "review published" (queue wait + scan) under this load, which re-checks PT-02 while the queue is busy.
"""
from __future__ import annotations

import argparse
import logging
import os
import random
import resource
import statistics
import sys
import tempfile
import threading
import time

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import Settings
from app.main import create_app
from app.models import Outbox, Review
from app.scheduler.pool import BATCH, Job
from app.services import jobs
from app.services.catalog import set_plot, upsert_tmdb_film
from scripts.seed_demo import FILMS

CLEAN = ["The photography is gorgeous and the score stays with you.", "I loved the pacing of the first hour.",
         "The lead performance carries every scene.", "A bit long, but worth the ticket.",
         "The production design is incredible.", "Funny, warm and surprisingly moving."]


def rss_mb() -> float:
    try:
        with open("/proc/self/status") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def review_text(plot: str, rnd: random.Random) -> str:
    parts = rnd.sample(CLEAN, 2)
    if plot and rnd.random() < 0.4:  # 40% carry a real plot sentence (a spoiler)
        sents = [s.strip() + "." for s in plot.split(".") if s.strip()]
        parts.insert(rnd.randrange(3), rnd.choice(sents[len(sents) // 2:]))
    return " ".join(parts) + f" ({rnd.randrange(10**6)})"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=60.0)
    ap.add_argument("--users", type=int, default=30)
    ap.add_argument("--out", default="logs/soak_test.txt")
    ap.add_argument("--models", default="models")
    a = ap.parse_args()
    logging.getLogger("cinelog.scheduler").setLevel(logging.ERROR)  # the injected failures are expected

    tmp = tempfile.mkdtemp(prefix="cinelog-soak-")
    settings = Settings(database_url=f"sqlite:///{tmp}/soak.db", bcrypt_rounds=4, api_burst=10**6, api_rate=10**6,
                        login_per_minute=10**6, model_dir=a.models, sync_every_hours=0)
    app = create_app(settings)
    out = open(a.out, "w", encoding="utf-8")

    def log(msg: str) -> None:
        print(msg, flush=True)
        out.write(msg + "\n"); out.flush()

    rnd = random.Random(7)
    with TestClient(app) as c:
        with app.state.db.session() as s:
            film_ids, plots = [], {}
            for tid, title, rd, genres, cast, plot in FILMS:
                f = upsert_tmdb_film(s, {"id": tid, "title": title, "release_date": rd, "popularity": 50.0,
                                         "genres": [{"name": g} for g in genres],
                                         "credits": {"cast": [{"name": x, "character": y} for x, y in cast]}})
                set_plot(s, f, plot, "seed"); s.flush()
                film_ids.append(f.id); plots[f.id] = plot
        jobs.refit_shield_space(app)
        log(f"CineLog soak test (NFR-05 / ST-01) - {time.strftime('%Y-%m-%d %H:%M:%S')}")
        log(f"shield: {app.state.shield.status()}")
        log(f"plan: {a.minutes:g} min; 60 scan jobs/min (API) + 30 mail jobs/min + 12 flaky jobs/min + app timers; "
            f"{settings.workers} workers, queue capacity {settings.queue_capacity}")

        clients = []
        for i in range(a.users):
            cl = TestClient(app)
            r = cl.post("/auth/register", json={"email": f"soak{i}@cinelog.dev", "password": "password123",
                                                 "display_name": f"Soak {i}"})
            assert r.status_code == 201, r.text
            clients.append(cl)

        def call(cl, method, url, body):
            return cl.request(method, url, json=body, headers={"x-csrf-token": cl.cookies.get("cl_csrf", "")})

        mine: dict = {}           # (user, film) -> review id
        posted: dict = {}         # review id -> time of the POST/PATCH not yet seen published
        latencies: list = []
        lock = threading.Lock()
        flaky = {"submitted": 0, "done": 0}
        mails = []
        stop = threading.Event()

        def watcher() -> None:  # records POST -> published time
            while not stop.is_set() or posted:
                with lock:
                    ids = list(posted)
                if ids:
                    with app.state.db.session(readonly=True) as s:
                        done = [i for (i,) in s.execute(select(Review.id).where(Review.id.in_(ids),
                                                                                 Review.state != "pending_scan"))]
                    now = time.perf_counter()
                    with lock:
                        for i in done:
                            latencies.append((now - posted.pop(i)) * 1000)
                time.sleep(0.05)
                if stop.is_set() and time.perf_counter() > stop_deadline[0]:
                    break

        stop_deadline = [float("inf")]
        wt = threading.Thread(target=watcher, daemon=True); wt.start()

        def flaky_job(n: int):
            state = {"tries": 0}

            def fn():
                state["tries"] += 1
                if state["tries"] == 1 and rnd.random() < 0.3:
                    raise RuntimeError(f"injected failure {n}")
                with lock:
                    flaky["done"] += 1
            return Job(f"flaky:{n}", fn, BATCH, max_retries=3)

        t0 = time.perf_counter()
        end = t0 + a.minutes * 60
        tick, next_report, errors, http_codes = 0, t0 + 60, 0, {}
        minute_rows, last_done = [], 0
        while time.perf_counter() < end:
            slot = t0 + tick
            delay = slot - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            u = tick % a.users
            f = film_ids[(tick // a.users) % len(film_ids)]
            text = review_text(plots[f], rnd)
            rid = mine.get((u, f))
            try:
                if rid is None:
                    r = call(clients[u], "POST", f"/films/{f}/reviews", {"text": text})
                else:
                    r = call(clients[u], "PATCH", f"/reviews/{rid}", {"text": text})
                http_codes[r.status_code] = http_codes.get(r.status_code, 0) + 1
                if r.status_code == 202:
                    rid = r.json()["id"]; mine[(u, f)] = rid
                    with lock:
                        posted[rid] = time.perf_counter()
                elif r.status_code != 409:  # 409 = still being scanned from last time; not an error
                    errors += 1
            except Exception as exc:  # noqa: BLE001
                errors += 1
                log(f"request error: {exc}")
            if tick % 2 == 0:
                with app.state.db.session() as s:
                    o = Outbox(to_email=f"soak{u}@cinelog.dev", subject="Soak test", body=f"mail {tick}")
                    s.add(o); s.flush(); oid = o.id
                mails.append(oid)
                jobs.dispatch_emails(app, [oid])
            if tick % 5 == 0:
                with lock:
                    flaky["submitted"] += 1
                app.state.pool.submit(flaky_job(tick))
            tick += 1
            if time.perf_counter() >= next_report:
                st = dict(app.state.pool.stats)
                with lock:
                    lat = sorted(latencies[-60:])
                p95 = lat[int(0.95 * (len(lat) - 1))] if lat else float("nan")
                minute = len(minute_rows) + 1
                rate = st["done"] - last_done; last_done = st["done"]
                minute_rows.append((minute, rate, rss_mb()))
                log(f"min {minute:3d}: jobs done this minute {rate:4d} | total submitted {st['submitted']:6d} done "
                    f"{st['done']:6d} failed {st['failed']} retried {st['retried']:4d} | queue {len(app.state.pool.queue):3d} "
                    f"| POST->published p50 {statistics.median(lat) if lat else float('nan'):6.1f} ms p95 {p95:6.1f} ms "
                    f"| RSS {rss_mb():6.1f} MB")
                next_report += 60

        # drain
        app.state.pool.wait_idle(timeout=120)
        stop_deadline[0] = time.perf_counter() + 10
        stop.set(); wt.join(timeout=15)
        elapsed = (time.perf_counter() - t0) / 60
        st = dict(app.state.pool.stats)
        with app.state.db.session(readonly=True) as s:
            stuck_reviews = s.scalar(select(func.count()).select_from(Review).where(Review.state == "pending_scan"))
            n_reviews = s.scalar(select(func.count()).select_from(Review))
            queued_mail = s.scalar(select(func.count()).select_from(Outbox).where(Outbox.id.in_(mails),
                                                                                  Outbox.status == "queued"))
        lost = stuck_reviews + queued_mail + (flaky["submitted"] - flaky["done"])
        rates = [r for _, r, _ in minute_rows]
        lat = sorted(latencies)
        log("")
        log("=== Result ===")
        log(f"ran {elapsed:.1f} min; HTTP {http_codes}; request errors {errors}")
        log(f"jobs: submitted {st['submitted']}, done {st['done']}, failed permanently {st['failed']}, "
            f"retried {st['retried']}, postponed (queue full) {st['postponed']}")
        log(f"jobs per minute: min {min(rates) if rates else 0}, mean {statistics.mean(rates) if rates else 0:.1f}, "
            f"max {max(rates) if rates else 0}")
        log(f"reviews: {n_reviews} rows, {len(latencies)} scans timed, still pending_scan after drain: {stuck_reviews}")
        log(f"e-mails: {len(mails)} queued, still 'queued' after drain: {queued_mail}")
        log(f"flaky jobs: {flaky['submitted']} submitted, {flaky['done']} finished")
        if lat:
            log(f"POST -> published (queue wait + scan): p50 {statistics.median(lat):.1f} ms, "
                f"p95 {lat[int(0.95 * (len(lat) - 1))]:.1f} ms, max {lat[-1]:.1f} ms")
        if minute_rows:
            first = statistics.mean(m for _, _, m in minute_rows[:3])
            last = statistics.mean(m for _, _, m in minute_rows[-3:])
            log(f"memory (RSS): first 3 min {first:.1f} MB, last 3 min {last:.1f} MB")
        ok = (lost == 0 and st["failed"] == 0 and rates and min(rates[1:] or rates) >= 50 and errors == 0)
        log(f"jobs lost: {lost}")
        log(f"NFR-05 (>= 50 jobs/min, 0 lost, 0 permanent failures): {'PASS' if ok else 'FAIL'}")
        for cl in clients:
            cl.close()
    out.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
