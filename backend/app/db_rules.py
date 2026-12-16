"""Business rules enforced by the database itself (E2), so they hold even for code that bypasses the API.

1. audit_log is append-only: UPDATE, DELETE (and TRUNCATE on PostgreSQL) are refused by triggers.
   The ORM guard in models.py stays as a first line; this one also stops raw SQL and other clients.
2. Three distinct reports hide a published review (FR-10): an AFTER INSERT trigger on review_reports.
3. Three strikes in 30 days mute an account for 3 days (FR-20): an AFTER INSERT trigger on user_strikes.

Rules 2 and 3 also write their audit_log row inside the same transaction, so the rule and its record cannot drift apart.
On PostgreSQL the triggers lock the review / user row first, so two reports or strikes arriving at the same moment are
counted one after the other and the third one always fires the rule. The lock is FOR NO KEY UPDATE, not FOR UPDATE: the
foreign-key check of the INSERT already holds FOR KEY SHARE on that row, and FOR UPDATE conflicts with it, so six
simultaneous reports deadlocked (found by TC-E2-14). FOR NO KEY UPDATE does not conflict with KEY SHARE. SQLite already runs one
writer at a time (BEGIN IMMEDIATE in db.py).

Installed by migration 4 (app/migrations.py) and re-checked by Database.create_all on every start-up. Every statement is
idempotent, so running it again changes nothing.
"""
from __future__ import annotations

from typing import List

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

REPORTS_TO_HIDE = 3       # same value as Settings.report_threshold
STRIKES_TO_MUTE = 3       # same values as routers/moderation.py
STRIKE_WINDOW_DAYS = 30
AUTO_MUTE_DAYS = 3

APPEND_ONLY_MSG = "audit log is append-only"

_SQLITE_NOW = "strftime('%Y-%m-%d %H:%M:%S','now')"

SQLITE: List[str] = [
    f"""CREATE TRIGGER IF NOT EXISTS trg_audit_no_update BEFORE UPDATE ON audit_log
        BEGIN SELECT RAISE(ABORT, '{APPEND_ONLY_MSG}'); END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete BEFORE DELETE ON audit_log
        BEGIN SELECT RAISE(ABORT, '{APPEND_ONLY_MSG}'); END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_reports_auto_hide AFTER INSERT ON review_reports
        WHEN (SELECT COUNT(DISTINCT user_id) FROM review_reports WHERE review_id = NEW.review_id) >= {REPORTS_TO_HIDE}
         AND (SELECT state FROM reviews WHERE id = NEW.review_id) = 'published'
        BEGIN
          UPDATE reviews SET state = 'hidden' WHERE id = NEW.review_id AND state = 'published';
          INSERT INTO audit_log (at, actor_id, action, target, detail)
          VALUES ({_SQLITE_NOW}, NULL, 'review.auto_hide', 'review:' || NEW.review_id,
                  (SELECT COUNT(DISTINCT user_id) FROM review_reports WHERE review_id = NEW.review_id)
                  || ' distinct reports (database rule)');
        END""",
    f"""CREATE TRIGGER IF NOT EXISTS trg_strikes_auto_mute AFTER INSERT ON user_strikes
        WHEN (SELECT COUNT(*) FROM user_strikes WHERE user_id = NEW.user_id
              AND created_at >= strftime('%Y-%m-%d %H:%M:%S','now','-{STRIKE_WINDOW_DAYS} days')) >= {STRIKES_TO_MUTE}
        BEGIN
          UPDATE users SET muted_until = max(coalesce(muted_until, ''),
                                             strftime('%Y-%m-%d %H:%M:%S','now','+{AUTO_MUTE_DAYS} days'))
          WHERE id = NEW.user_id;
          INSERT INTO audit_log (at, actor_id, action, target, detail)
          VALUES ({_SQLITE_NOW}, NEW.issued_by, 'user.automute', 'user:' || NEW.user_id,
                  (SELECT COUNT(*) FROM user_strikes WHERE user_id = NEW.user_id
                   AND created_at >= strftime('%Y-%m-%d %H:%M:%S','now','-{STRIKE_WINDOW_DAYS} days'))
                  || ' strikes in {STRIKE_WINDOW_DAYS} days; muted until '
                  || (SELECT muted_until FROM users WHERE id = NEW.user_id) || ' (database rule)');
        END""",
]

_PG_NOW = "(now() AT TIME ZONE 'utc')"

POSTGRES: List[str] = [
    f"""CREATE OR REPLACE FUNCTION cl_audit_append_only() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION '{APPEND_ONLY_MSG}'; END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS trg_audit_no_change ON audit_log",
    """CREATE TRIGGER trg_audit_no_change BEFORE UPDATE OR DELETE ON audit_log
        FOR EACH ROW EXECUTE FUNCTION cl_audit_append_only()""",
    "DROP TRIGGER IF EXISTS trg_audit_no_truncate ON audit_log",
    """CREATE TRIGGER trg_audit_no_truncate BEFORE TRUNCATE ON audit_log
        FOR EACH STATEMENT EXECUTE FUNCTION cl_audit_append_only()""",
    f"""CREATE OR REPLACE FUNCTION cl_reports_auto_hide() RETURNS trigger AS $$
        DECLARE n integer;
        BEGIN
          PERFORM 1 FROM reviews WHERE id = NEW.review_id FOR NO KEY UPDATE;  -- concurrent reports queue here
          SELECT COUNT(DISTINCT user_id) INTO n FROM review_reports WHERE review_id = NEW.review_id;
          IF n >= {REPORTS_TO_HIDE} THEN
            UPDATE reviews SET state = 'hidden' WHERE id = NEW.review_id AND state = 'published';
            IF FOUND THEN
              INSERT INTO audit_log (at, actor_id, action, target, detail)
              VALUES ({_PG_NOW}, NULL, 'review.auto_hide', 'review:' || NEW.review_id,
                      n || ' distinct reports (database rule)');
            END IF;
          END IF;
          RETURN NEW;
        END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS trg_reports_auto_hide ON review_reports",
    """CREATE TRIGGER trg_reports_auto_hide AFTER INSERT ON review_reports
        FOR EACH ROW EXECUTE FUNCTION cl_reports_auto_hide()""",
    f"""CREATE OR REPLACE FUNCTION cl_strikes_auto_mute() RETURNS trigger AS $$
        DECLARE n integer; until timestamp;
        BEGIN
          PERFORM 1 FROM users WHERE id = NEW.user_id FOR NO KEY UPDATE;     -- concurrent strikes queue here
          SELECT COUNT(*) INTO n FROM user_strikes
           WHERE user_id = NEW.user_id AND created_at >= {_PG_NOW} - interval '{STRIKE_WINDOW_DAYS} days';
          IF n >= {STRIKES_TO_MUTE} THEN
            UPDATE users SET muted_until = greatest(coalesce(muted_until, '-infinity'::timestamp),
                                                    {_PG_NOW} + interval '{AUTO_MUTE_DAYS} days')
             WHERE id = NEW.user_id RETURNING muted_until INTO until;
            INSERT INTO audit_log (at, actor_id, action, target, detail)
            VALUES ({_PG_NOW}, NEW.issued_by, 'user.automute', 'user:' || NEW.user_id,
                    n || ' strikes in {STRIKE_WINDOW_DAYS} days; muted until ' || until || ' (database rule)');
          END IF;
          RETURN NEW;
        END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS trg_strikes_auto_mute ON user_strikes",
    """CREATE TRIGGER trg_strikes_auto_mute AFTER INSERT ON user_strikes
        FOR EACH ROW EXECUTE FUNCTION cl_strikes_auto_mute()""",
]


def install(conn: Connection) -> bool:
    """Create (or re-create) the triggers for this database. Returns False for a database it does not know."""
    name = conn.dialect.name
    stmts = SQLITE if name == "sqlite" else POSTGRES if name == "postgresql" else None
    if stmts is None:
        return False
    if not {"audit_log", "review_reports", "reviews", "user_strikes", "users"} <= set(inspect(conn).get_table_names()):
        return False  # a partial (very old) database: create_all builds the tables and installs the rules afterwards
    for sql in stmts:
        conn.execute(text(sql))
    return True


def installed(conn: Connection) -> bool:
    """True when the report and strike triggers exist (the API then trusts them instead of applying the rules itself)."""
    if conn.dialect.name == "sqlite":
        q = "SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger' AND name IN ('trg_reports_auto_hide', 'trg_strikes_auto_mute')"
    elif conn.dialect.name == "postgresql":
        q = "SELECT COUNT(*) FROM pg_trigger WHERE tgname IN ('trg_reports_auto_hide', 'trg_strikes_auto_mute')"
    else:
        return False
    return conn.execute(text(q)).scalar() == 2
