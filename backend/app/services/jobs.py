"""Job functions run by the scheduler engine + helpers to submit them."""
from __future__ import annotations

import datetime as dt
import logging
import threading
from typing import Iterable, List

from sqlalchemy import select

from ..clients.tmdb import TMDBError
from ..models import Film, FilmPlot, Outbox, Poll, Review, User
from ..scheduler.pool import BATCH, USER, Job
from .catalog import set_plot, upsert_tmdb_film
from .ai_review import ai_second_opinion, needs_ai
from .reviews import scan_review

log = logging.getLogger("cinelog.jobs")


_inflight_lock = threading.Lock()
SWEEP_AFTER_SECONDS = 120   # a review still pending_scan this long after it was written, with no scan job queued, is stuck
SWEEP_MAX_REQUEUES = 3      # per review and per process: a review whose scan keeps failing is left for a moderator


def _inflight(app) -> set:
    st = app.state
    if not hasattr(st, "scans_inflight"):
        st.scans_inflight, st.sweep_requeues = set(), {}
    return st.scans_inflight


def submit_scan(app, review_id: int) -> None:
    with _inflight_lock:
        _inflight(app).add(review_id)

    def done(_res=None) -> None:
        with _inflight_lock:
            _inflight(app).discard(review_id)

    def run():
        try:
            return _scan_then_ai(app, review_id)
        except Exception:
            job = holder[0]
            if job.attempts >= job.max_retries:  # last try failed: the job is gone, let the sweep see the review
                done()
            raise

    job = Job(f"scan:{review_id}", run, USER, max_retries=3, on_done=done)
    holder = [job]
    try:
        app.state.pool.submit(job)
    except Exception:
        done()
        raise


def sweep_stuck_reviews(app, older_than: float = SWEEP_AFTER_SECONDS) -> List[int]:
    """E3: re-queue reviews left in pending_scan with no scan job alive (a lost or permanently failed job).
    Runs from the app's 30-second timer. Returns the ids it re-queued."""
    cutoff = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - dt.timedelta(seconds=older_than)
    with app.state.db.session(readonly=True) as s:
        ids = [i for (i,) in s.execute(select(Review.id).where(Review.state == "pending_scan", Review.created_at <= cutoff))]
    requeued = []
    with _inflight_lock:
        live, counts = set(_inflight(app)), app.state.sweep_requeues
    for rid in ids:
        if rid in live:
            continue
        if counts.get(rid, 0) >= SWEEP_MAX_REQUEUES:
            continue
        counts[rid] = counts.get(rid, 0) + 1
        log.warning("review %s was stuck in pending_scan; re-queued (%d/%d)", rid, counts[rid], SWEEP_MAX_REQUEUES)
        submit_scan(app, rid)
        requeued.append(rid)
    return requeued


def _scan_then_ai(app, review_id: int) -> None:
    scan_review(app, review_id)
    if getattr(app.state, "ai_judge", None) is None:   # the default: behaviour exactly as before
        return
    try:
        if needs_ai(app, review_id):
            submit_ai_check(app, review_id)
    except Exception as exc:  # noqa: BLE001 - an add-on: never fail (and so re-run) the scan job because of it
        log.warning("could not queue the AI second opinion for review %s: %s", review_id, exc)


def submit_ai_check(app, review_id: int) -> None:
    app.state.pool.submit(Job(f"ai:{review_id}", lambda: ai_second_opinion(app, review_id), BATCH, max_retries=3))


def queue_emails(db, users: Iterable[User], subject: str, body: str) -> List[int]:
    ids = []
    for u in users:
        if u.email_opt_out:
            continue
        o = Outbox(to_email=u.email, subject=subject, body=body)
        db.add(o); db.flush()
        ids.append(o.id)
    return ids


def dispatch_emails(app, ids: List[int]) -> None:
    for oid in ids:
        app.state.pool.submit(Job(f"mail:{oid}", lambda oid=oid: _send_email(app, oid), BATCH, max_retries=3))


def _send_email(app, outbox_id: int) -> None:
    with app.state.db.session() as s:
        o = s.get(Outbox, outbox_id)
        if o is None or o.status in ("sent", "logged"):
            return
        o.status = app.state.mailer.send(o.to_email, o.subject, o.body)


def fetch_plot_job(app, film_id: int) -> None:
    # Never hold SQLite's write lock while waiting for Wikipedia.
    with app.state.db.session(readonly=True) as s:
        f = s.get(Film, film_id)
        if f is None or f.plot_checked:
            return
        title, year = f.title, f.year
    if app.state.wiki is None:
        return
    text = app.state.wiki.plot_for(title, year)
    with app.state.db.session() as s:
        f = s.get(Film, film_id)
        if f is None or f.plot_checked:
            return
        if text:
            set_plot(s, f, text, "wikipedia")
        else:
            f.plot_checked = True


_plot_lock = threading.Lock()


def submit_plot_fetch(app, film_id: int, priority: int = BATCH) -> None:
    # A film can be discovered by sync, autocomplete, and repeated page views.
    # Keep one pending job and boost it if a user actually opens the film.
    st = app.state
    with _plot_lock:
        if not hasattr(st, "plot_jobs"):
            st.plot_jobs = {}
        old = st.plot_jobs.get(film_id)
        if old is not None:
            if priority == USER:
                st.pool.queue.promote(old)
            return

        def done(_res=None):
            with _plot_lock:
                if st.plot_jobs.get(film_id) is job:
                    st.plot_jobs.pop(film_id, None)

        def run():
            try:
                return fetch_plot_job(app, film_id)
            except Exception:
                if job.attempts >= job.max_retries:
                    done()
                raise

        job = Job(f"plot:{film_id}", run, BATCH, max_retries=2, on_done=done)
        st.plot_jobs[film_id] = job
        # Submit as BATCH to keep a full queue from blocking the web request.
        st.pool.submit(job)
        if priority == USER:
            st.pool.queue.promote(job)


def sync_catalog(app, pages: int = 5) -> dict:
    """Batch job: pull popular films from TMDB (rate-limited, cached), upsert, queue plot fetches, rebuild index."""
    tmdb = app.state.tmdb
    if tmdb is None:
        raise TMDBError("TMDB_API_KEY not configured")
    status = app.state.sync_status
    status.update({"running": True, "synced": 0, "errors": 0})
    new_ids: List[int] = []
    # popular titles, plus what is in cinemas now and what is coming (so new releases are there without a search)
    feeds = [(tmdb.popular, p) for p in range(1, pages + 1)]
    feeds += [(tmdb.now_playing, p) for p in (1, 2)] + [(tmdb.upcoming, 1)]
    for feed, page in feeds:
        try:
            items = feed(page)
        except Exception as exc:  # noqa: BLE001  - one failing feed must not stop the others
            status["errors"] += 1
            log.warning("sync feed %s page %s failed: %s", getattr(feed, "__name__", feed), page, exc)
            continue
        for item in items:
            try:
                d = tmdb.details(item["id"])
                with app.state.db.session() as s:
                    f = upsert_tmdb_film(s, d)
                    s.flush()
                    if not f.plot_checked:
                        new_ids.append(f.id)
                status["synced"] += 1
            except Exception as exc:  # noqa: BLE001
                status["errors"] += 1
                log.warning("sync item %s failed: %s", item.get("id"), exc)
    with app.state.db.session() as s:
        app.state.search.rebuild(s)
    for fid in new_ids:
        submit_plot_fetch(app, fid)
    status["running"] = False
    status["last_finished"] = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    return dict(status)


def refresh_search(app) -> bool:
    """Rebuild the search index if films were added/changed outside this process (import scripts)."""
    with app.state.db.session() as s:
        return app.state.search.refresh_if_changed(s)


def submit_sync(app, pages: int = 5) -> None:
    app.state.pool.submit(Job("sync", lambda: sync_catalog(app, pages), BATCH, max_retries=2))


def maybe_auto_sync(app, now: float) -> bool:
    """Queue a catalogue sync when one is due (FR05). Called by the 30-second timer; returns True if a sync was queued.

    Due = TMDB is configured, SYNC_EVERY_HOURS > 0, no sync is running, and the next-sync time has passed.
    The first sync is due 2 minutes after start-up, so new releases arrive without anyone pressing Admin > Sync."""
    st = app.state
    hours = st.settings.sync_every_hours
    if st.tmdb is None or hours <= 0 or st.sync_status.get("running"):
        return False
    if not hasattr(st, "next_auto_sync"):
        st.next_auto_sync = now + 120.0
    if now < st.next_auto_sync:
        return False
    st.next_auto_sync = now + hours * 3600.0
    st.sync_status["auto"] = True
    submit_sync(app, st.settings.sync_pages)
    return True


def refit_shield_space(app) -> None:
    """(Re)fit the hashed idf table on our own plot corpus when no trained bundle provides one."""
    if app.state.shield.ml is not None:
        return
    with app.state.db.session() as s:
        texts = [t for (t,) in s.execute(select(FilmPlot.text).where(FilmPlot.kind == "plot"))]
    if texts:
        app.state.shield.fit_space(texts)


def close_due_polls(app) -> int:
    from .polls import finalize_poll
    n = 0
    with app.state.db.session() as s:
        for p in s.scalars(select(Poll).where(Poll.state == "open", Poll.deadline.is_not(None),
                                              Poll.deadline <= dt.datetime.now(dt.timezone.utc).replace(tzinfo=None))):
            try:
                finalize_poll(s, p)
                n += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("closing poll %s failed: %s", p.id, exc)
    return n


def recover_pending(app) -> int:
    """After a restart, re-queue reviews that were still waiting for their scan (no lost jobs)."""
    with app.state.db.session() as s:
        ids = [i for (i,) in s.execute(select(Review.id).where(Review.state == "pending_scan"))]
    for i in ids:
        submit_scan(app, i)
    return len(ids)
