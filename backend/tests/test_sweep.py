"""E3: the sweep that rescues reviews stuck in pending_scan (a lost or permanently failed scan job)."""
import datetime as dt

from sqlalchemy import update

from app.models import Review
from app.services import jobs
from tests.test_phase12 import crowd, review  # noqa: F401  (fixture)


def _make_stuck(app, rid):
    old = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - dt.timedelta(minutes=10)
    with app.state.db.session() as s:
        s.execute(update(Review).where(Review.id == rid).values(state="pending_scan", created_at=old))


def test_tc_e3_09_sweep_requeues_a_lost_scan(app, crowd):  # noqa: F811
    rid = review(app, crowd["a"], crowd["films"][1])
    _make_stuck(app, rid)                          # as if the worker died after the row was written
    assert jobs.sweep_stuck_reviews(app) == [rid]
    assert app.state.pool.wait_idle(10)
    with app.state.db.session() as s:
        assert s.get(Review, rid).state == "published"


def test_tc_e3_10_sweep_leaves_fresh_and_inflight_reviews_alone(app, crowd):  # noqa: F811
    rid = review(app, crowd["a"], crowd["films"][1])
    with app.state.db.session() as s:              # pending but written just now: not stuck yet
        s.execute(update(Review).where(Review.id == rid).values(state="pending_scan"))
    assert jobs.sweep_stuck_reviews(app) == []
    _make_stuck(app, rid)
    jobs._inflight(app).add(rid)                   # a scan job for it is still queued
    assert jobs.sweep_stuck_reviews(app) == []
    jobs._inflight(app).discard(rid)


def test_tc_e3_11_a_review_whose_scan_always_fails_is_requeued_at_most_3_times(app, crowd, monkeypatch):  # noqa: F811
    rid = review(app, crowd["a"], crowd["films"][1])
    _make_stuck(app, rid)

    def boom(*_a, **_k):
        raise RuntimeError("poison review")
    monkeypatch.setattr(jobs, "_scan_then_ai", boom)
    app.state.pool.backoff_base = 0.001
    for _ in range(5):
        jobs.sweep_stuck_reviews(app)
        assert app.state.pool.wait_idle(10)
    assert app.state.sweep_requeues[rid] == jobs.SWEEP_MAX_REQUEUES
    assert rid not in jobs._inflight(app)          # each failed job released its slot
    with app.state.db.session() as s:
        assert s.get(Review, rid).state == "pending_scan"   # left for a moderator, not looped forever
