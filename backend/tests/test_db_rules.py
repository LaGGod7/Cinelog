"""E2: rules the database enforces by itself (app/db_rules.py). Raw SQL is used on purpose: it bypasses the API and the
ORM, so a pass here means the DATABASE refused or applied the rule, not the Python code.

Runs on SQLite by default; with CINELOG_TEST_PG set (see tests/conftest.py and the README) the same file runs on
PostgreSQL, where TC-E2-14 found a deadlock in the first version of the triggers (see db_rules.py)."""
import threading

import pytest
from sqlalchemy import text

from tests.test_phase12 import crowd, person, review  # noqa: F401  (fixture)



def test_tc_e2_08_rules_are_installed(app):
    assert app.state.db.rules_in_db is True


def test_tc_e2_09_raw_sql_cannot_edit_or_delete_the_audit_log(app):
    db = app.state.db
    with db.engine.begin() as c:
        c.execute(text("INSERT INTO audit_log (at, actor_id, action, target, detail) "
                       "VALUES (CURRENT_TIMESTAMP, 1, 'test.raw', 'x', 'original')"))
    with pytest.raises(Exception, match="append-only"):
        with db.engine.begin() as c:
            c.execute(text("UPDATE audit_log SET detail = 'tampered' WHERE action = 'test.raw'"))
    with pytest.raises(Exception, match="append-only"):
        with db.engine.begin() as c:
            c.execute(text("DELETE FROM audit_log WHERE action = 'test.raw'"))
    if db.engine.dialect.name == "postgresql":
        with pytest.raises(Exception, match="append-only"):
            with db.engine.begin() as c:
                c.execute(text("TRUNCATE audit_log"))
    with db.engine.connect() as c:
        assert c.execute(text("SELECT detail FROM audit_log WHERE action = 'test.raw'")).scalar() == "original"


def _published_review(app, crowd):  # noqa: F811
    return review(app, crowd["a"], crowd["films"][1])


def test_tc_e2_10_three_raw_reports_hide_the_review(app, crowd, new_client):  # noqa: F811
    rid = _published_review(app, crowd)
    reporters = [person(new_client, f"r{i}@x.io", f"R{i}")[1] for i in range(3)]
    db = app.state.db
    for i, uid in enumerate(reporters):
        with db.engine.begin() as c:
            c.execute(text("INSERT INTO review_reports (review_id, user_id, reason, comment, created_at) "
                           "VALUES (:r, :u, 'spoiler', '', CURRENT_TIMESTAMP)"), {"r": rid, "u": uid})
            state = c.execute(text("SELECT state FROM reviews WHERE id = :r"), {"r": rid}).scalar()
        assert state == ("hidden" if i == 2 else "published")
    with db.engine.connect() as c:
        rows = c.execute(text("SELECT detail FROM audit_log WHERE action = 'review.auto_hide' AND target = :t"),
                         {"t": f"review:{rid}"}).scalars().all()
    assert rows == ["3 distinct reports (database rule)"]


def test_tc_e2_11_report_api_uses_the_trigger_and_tells_the_author(app, crowd, new_client):  # noqa: F811
    rid = _published_review(app, crowd)
    out = []
    for i in range(3):
        c, _ = person(new_client, f"q{i}@x.io", f"Q{i}")
        out.append(c.post(f"/reviews/{rid}/report", {"reason": "spoiler"}).json())
    assert [o["hidden"] for o in out] == [False, False, True]
    texts = [n["text"] for n in (lambda r: r["items"] if isinstance(r, dict) else r)(crowd["a"].get("/notifications").json())]
    assert any("hidden after several reports" in t for t in texts)
    audit = [x for x in crowd["admin"].get("/admin/audit").json() if x["action"] == "review.auto_hide"]
    assert len(audit) == 1  # written once, by the database


def test_tc_e2_12_three_raw_strikes_mute_the_account(app, crowd):  # noqa: F811
    db, aid, mid = app.state.db, crowd["aid"], crowd["mid"]
    for i in range(3):
        with db.engine.begin() as c:
            c.execute(text("INSERT INTO user_strikes (user_id, issued_by, review_id, reason, created_at) "
                           "VALUES (:u, :m, NULL, 'raw strike', CURRENT_TIMESTAMP)"), {"u": aid, "m": mid})
            muted = c.execute(text("SELECT muted_until FROM users WHERE id = :u"), {"u": aid}).scalar()
        assert (muted is not None) == (i == 2)
    assert crowd["a"].get("/auth/me").json()["muted_until"]  # the API sees the database's mute
    with db.engine.connect() as c:
        n = c.execute(text("SELECT COUNT(*) FROM audit_log WHERE action = 'user.automute' AND target = :t"),
                      {"t": f"user:{aid}"}).scalar()
    assert n == 1


def test_tc_e2_13_old_strikes_outside_30_days_do_not_count(app, crowd):  # noqa: F811
    db, aid, mid = app.state.db, crowd["aid"], crowd["mid"]
    with db.engine.begin() as c:
        for _ in range(2):
            c.execute(text("INSERT INTO user_strikes (user_id, issued_by, review_id, reason, created_at) "
                           "VALUES (:u, :m, NULL, 'old strike', '2020-01-01 00:00:00')"), {"u": aid, "m": mid})
        c.execute(text("INSERT INTO user_strikes (user_id, issued_by, review_id, reason, created_at) "
                       "VALUES (:u, :m, NULL, 'new strike', CURRENT_TIMESTAMP)"), {"u": aid, "m": mid})
        assert c.execute(text("SELECT muted_until FROM users WHERE id = :u"), {"u": aid}).scalar() is None


def test_tc_e2_14_simultaneous_reports_hide_exactly_once(app, crowd, new_client):  # noqa: F811
    """Six reports at the same moment: the review is hidden once and audited once (row lock in the trigger)."""
    rid = _published_review(app, crowd)
    reporters = [person(new_client, f"s{i}@x.io", f"S{i}")[1] for i in range(6)]
    db, start, errors = app.state.db, threading.Barrier(6), []

    def go(uid):
        try:
            start.wait()
            with db.engine.begin() as c:
                c.execute(text("INSERT INTO review_reports (review_id, user_id, reason, comment, created_at) "
                               "VALUES (:r, :u, 'spoiler', '', CURRENT_TIMESTAMP)"), {"r": rid, "u": uid})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    ts = [threading.Thread(target=go, args=(u,)) for u in reporters]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors
    with db.engine.connect() as c:
        assert c.execute(text("SELECT state FROM reviews WHERE id = :r"), {"r": rid}).scalar() == "hidden"
        assert c.execute(text("SELECT COUNT(*) FROM audit_log WHERE action = 'review.auto_hide' AND target = :t"),
                         {"t": f"review:{rid}"}).scalar() == 1


def test_tc_e2_15_migration_is_idempotent(app):
    from app.db_rules import install, installed
    with app.state.db.engine.begin() as c:
        assert install(c) is True
        assert install(c) is True   # second run changes nothing and does not fail
        assert installed(c) is True


def test_tc_e2_16_simultaneous_strikes_mute_once(app, crowd):  # noqa: F811
    """Five strikes at the same moment: one mute, and the automute audit row is written for every strike from the 3rd."""
    db, aid, mid, start, errors = app.state.db, crowd["aid"], crowd["mid"], threading.Barrier(5), []

    def go():
        try:
            start.wait()
            with db.engine.begin() as c:
                c.execute(text("INSERT INTO user_strikes (user_id, issued_by, review_id, reason, created_at) "
                               "VALUES (:u, :m, NULL, 'race', CURRENT_TIMESTAMP)"), {"u": aid, "m": mid})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    ts = [threading.Thread(target=go) for _ in range(5)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors
    with db.engine.connect() as c:
        assert c.execute(text("SELECT muted_until FROM users WHERE id = :u"), {"u": aid}).scalar() is not None
        assert c.execute(text("SELECT COUNT(*) FROM audit_log WHERE action = 'user.automute' AND target = :t"),
                         {"t": f"user:{aid}"}).scalar() == 3   # strikes 3, 4 and 5 each extend the mute
