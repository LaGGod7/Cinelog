"""Fast TMDB search: cache lightweight results, hydrate only the opened film."""
from __future__ import annotations

import logging
import threading
import time
from typing import Dict, List

from sqlalchemy import select

from ..dsa.lru import LRUCache
from ..models import Film
from . import jobs
from .catalog import upsert_tmdb_film

log = logging.getLogger("cinelog.online")
MEMO_SECONDS = 600
COOL_OFF_SECONDS = 45
_init_lock = threading.Lock()


def _init(st):
    with _init_lock:
        if not hasattr(st, "online_memo"):
            st.online_memo = LRUCache(256)
            st.tmdb_down_until = 0.0
        if not hasattr(st, "online_search_locks"):
            st.online_search_locks = [threading.Lock() for _ in range(64)]
            st.online_detail_locks = [threading.Lock() for _ in range(64)]


def find_online(app, q: str, limit: int = 5) -> List[int]:
    st = app.state
    tmdb = st.tmdb
    q = q.strip()
    if tmdb is None or len(q) < 2:
        return []
    _init(st)
    key = (q.casefold(), limit)
    # Search and autocomplete with the same query share a single in-flight request.
    with st.online_search_locks[hash(key) % 64]:
        memo = st.online_memo.get(key)
        if memo and time.monotonic() - memo[0] < MEMO_SECONDS:
            return list(memo[1])
        if time.monotonic() < st.tmdb_down_until:
            return []
        try:
            results = tmdb.search(q, attempts=1)
        except Exception as exc:
            st.tmdb_status = {"ok": False, "error": str(exc)[:200]}
            st.tmdb_down_until = time.monotonic() + COOL_OFF_SECONDS
            log.warning("TMDB search %r failed: %s", q, exc)
            return []
        st.tmdb_status = {"ok": True, "error": ""}
        cands = [r for r in results if r.get("release_date") and r.get("title")][:limit]
        if not cands:
            # True empty upstream results are safe to cache.
            st.online_memo.put(key, (time.monotonic(), []))
            return []
        tids = [c["id"] for c in cands]
        try:
            # Only SELECT on an already-known result set.
            with st.db.session(readonly=True) as s:
                have = dict(s.execute(select(Film.tmdb_id, Film.id).where(Film.tmdb_id.in_(tids))).all())
            if any(t not in have for t in tids):
                # Recheck after taking the write lock: another query may have imported it.
                with st.db.session() as s:
                    have = dict(s.execute(select(Film.tmdb_id, Film.id).where(Film.tmdb_id.in_(tids))).all())
                    for c in cands:
                        if c["id"] in have:
                            continue
                        f = Film(
                            tmdb_id=c["id"], title=c["title"],
                            year=int(c["release_date"][:4]),
                            overview=c.get("overview") or "",
                            poster_path=c.get("poster_path"),
                            popularity=float(c.get("popularity") or 0),
                            synced_at=None,
                        )
                        s.add(f)
                        s.flush()
                        have[c["id"]] = f.id
                        st.search.add_film(f)
        except Exception as exc:
            # Never cache a failed local import as a successful empty answer.
            log.warning("TMDB summary import %r failed: %s", q, exc)
            return []
        ids = [have[t] for t in tids if t in have]
        if len(ids) == len(tids):
            st.online_memo.put(key, (time.monotonic(), ids))
        return ids


def prepare_film(app, film_id: int) -> bool:
    """Hydrate one selected movie; queue its plot after committing. Return whether DB changed."""
    st = app.state
    _init(st)
    changed = False
    with st.online_detail_locks[film_id % 64]:
        with st.db.session(readonly=True) as s:
            f = s.get(Film, film_id)
            if f is None:
                return False
            tid = f.tmdb_id
            needs_details = tid is not None and f.synced_at is None
            needs_plot = not f.plot_checked
        if needs_details and st.tmdb is not None:
            try:
                # One network round trip, no open database transaction.
                detail = st.tmdb.details(tid, attempts=1)
                with st.db.session() as s:
                    f = s.get(Film, film_id)
                    if f is not None and f.synced_at is None:
                        upsert_tmdb_film(s, detail)
                        changed = True
                if changed:
                    with st.db.session(readonly=True) as s:
                        st.search.refresh_if_changed(s)
            except Exception as exc:
                # Summary stays usable; a later visit can retry the details.
                log.warning("TMDB details %s failed: %s", tid, exc)
        if needs_plot:
            jobs.submit_plot_fetch(app, film_id, priority=jobs.USER)
    return changed
