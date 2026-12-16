# Sprint 3: closing the open items (14 Dec 2026)

Everything here was run in the build environment (Linux, 2 cores, Python 3.13, PostgreSQL 16) unless it says
**to do on the laptop**. Full matrix with the new columns: [`traceability_s3.csv`](traceability_s3.csv).
Test suite: **224 passed on SQLite** (93% line coverage) and **223 passed on PostgreSQL 16**
(`evidence/test_run_sqlite.txt`, `evidence/test_run_postgres.txt`, JUnit XML next to them).

## Results against the targets

| Requirement | Target | Result | Evidence |
|---|---|---|---|
| NFR-03 load | p95 <= 300 ms, 100 users, 10 min | **Pass**: 39,644 requests, 0 failures, p95 170 ms | `backend/logs/load_test_stats.csv`, `load_test_run.txt` |
| NFR-05 soak | >= 50 jobs/min, 0 lost, 1 hour | **Pass**: 6,363 jobs, 105-107/min, 0 lost, 0 permanent failures, 211 retries all recovered, memory flat (448 -> 450 MB) | `backend/logs/soak_test.txt` |
| NFR-04 / FR-14 | 0 duplicate votes on PostgreSQL | **Pass** (whole suite on PostgreSQL) | `evidence/test_run_postgres.txt` |
| FR-03, FR-10, FR-20 | rules enforced by the database | **Done**: triggers on SQLite and PostgreSQL | TC-E2-08 ... 16 |
| FR-17 | vote visible in another browser <= 2 s | **Pass**: 10 votes, median 98 ms, max 116 ms | `backend/logs/live_poll_timing.txt` |
| NFR-01 over HTTP | p95 <= 100 ms, 10,000 titles | **Pass**: p95 7.6 ms | `backend/logs/search_http_benchmark.txt` |
| NFR-02 speed | <= 20 ms per review | **Pass**: 15.6 ms | `backend/logs/time_layers.txt` |
| NFR-02 accuracy | >= 85% caught, <= 10% wrong | **Still open** (52.7% / 11.2%) | see E1 below |
| NFR-06 security | 0 High / Medium | **Part 1 pass** (15/15), HTTPS checked; **ZAP to do on the laptop** | `backend/logs/security_checks.txt`, `https_check.txt`, `SECURITY_SCAN.md` |
| NFR-08 usability | <= 3 clicks, median <= 30 s, 360 px | **3 clicks** on phone and laptop (was 4), 360 px fits; **timed test with 10 people to do** | `backend/logs/log_flow_check.txt`, `mobile_360_check.txt`, `USABILITY_TEST.md` |

## Defects found by the new tests (all fixed, each with a test that failed before the fix)

| ID | Found by | Problem | Fix | Test |
|---|---|---|---|---|
| DEF-14 | full suite on PostgreSQL | read-only sessions (page views) could write on PostgreSQL; only SQLite refused | `SET TRANSACTION READ ONLY` for read sessions on PostgreSQL (`app/db.py`) | `test_read_sessions_cannot_write` |
| DEF-15 | 360 px check | the tab bars on Club, Moderation and Admin pushed Watchlist, Members, Desk stats, Audit log and Mailbox off a phone screen, unreachable | tab bars scroll sideways (`.seg`, `styles.css`) | `scripts/mobile_check.py` |
| DEF-16 | security checks | an id over 64 bits (`/films/99999999999999999999`) returned HTTP 500 | 400 "out of range" for SQLite's OverflowError and PostgreSQL's DataError (`app/main.py`) | TC-E4-10 |
| DEF-17 | 100-user load test | 8 of 100 sign-ups failed with "database is locked": bcrypt (~0.25 s) ran while holding the database write lock, so every write on the site queued behind every sign-in | bcrypt before the first query in register / reset / change password; sign-in uses a read-only session (`routers/auth.py`, `rbac.get_rdb`) | `test_password_hashing_never_holds_the_write_lock` |

Also found and fixed before it was committed: the first version of the report trigger on PostgreSQL deadlocked when six
reports arrived at once (`SELECT ... FOR UPDATE` against the foreign-key check's lock); `FOR NO KEY UPDATE` fixed it
(TC-E2-14, run 5 times in a row).

## By owner

### E2 Storage and transactions (Manish)
* `app/db_rules.py`: triggers that make `audit_log` append-only (UPDATE, DELETE, TRUNCATE refused), hide a review at 3
  distinct reports, and mute for 3 days at 3 strikes in 30 days; each writes its own audit row in the same transaction.
  Installed by migration 4 and re-checked on every start. The API now reads the database's decision instead of applying
  the rule itself (`routers/reviews.py`, `routers/moderation.py`).
* DEF-14 and DEF-17 above.
* `CINELOG_TEST_PG=...` runs the whole suite on PostgreSQL, a fresh database per test (`tests/conftest.py`).
* NFR-03 load test: `scripts/locustfile.py`. Note: when 100 people sign up within 10 seconds, sign-up itself takes
  about 9 s (bcrypt at 12 rounds needs ~25 s of CPU on 2 cores); that is CPU, not locking, and it stays in the numbers.

### E3 Job scheduler (Ashutosh)
* `scripts/soak_test.py`: 1-hour soak through the real API, worker pool and Spoiler Shield, with injected failures.
* `jobs.sweep_stuck_reviews`: every 30 s, re-queues a review left in `pending_scan` for 2+ minutes with no scan job
  alive (lost or permanently failed job), at most 3 times per review (TC-E3-09 ... 11).
* **To do:** real TMDB key and one real sync, real SMTP delivery (`SETUP_KEYS.md`).

### E4 Web and security (Omkar)
* `scripts/security_checks.py` (15 checks), DEF-15, DEF-16.
* HTTPS: `start_https.bat` + `scripts/make_dev_cert.py` (laptop), `docker-compose.https.yml` + `deploy/Caddyfile`
  (server; not started here, no Docker daemon). `frontend/nginx.conf` now passes the visitor's address and the original
  scheme through, so rate limits stay per person and `FORCE_HTTPS` cannot loop behind Caddy.
* Film search: arrow keys and Enter pick a suggestion (also better for keyboard users); logging a film is now 3 clicks.
* `scripts/live_poll_timing.py` (FR-17), `scripts/log_flow_check.py` and `scripts/mobile_check.py` (NFR-08).
* **To do:** Google OAuth with real keys, OWASP ZAP (`SECURITY_SCAN.md`), timed test with 10 people (`USABILITY_TEST.md`).

### E1 Search and Spoiler Shield (Goureesh)
* H5 answered (`ml/time_layers.py`): the semantic layer is 9.4 ms of a 15.6 ms scan (60%); without it a scan takes 4.3 ms.
  It stays on, because the speed target is met and it is the only layer that catches reworded spoilers.
* Long reviews (H3): `LONG_REVIEW` gate in `app/spoiler/shield.py`. A long review that only the review-level score would
  blur, with no single convincing sentence, goes to a moderator instead. It is **off** until tuned, because the IMDb data
  is not in the repository and the effect cannot be measured here.
  **To do:** `python -m ml.tune_long_gate --reviews ... --movies ... --models models --write` on the laptop that has
  `mltraining/`; it only writes the setting if the test films improve.
* Label check (H4): `python -m ml.relabel make` already produced `docs/s9/relabel/relabel_A.csv` and `relabel_B.csv`
  (50 reviews, 358 sentences). **To do:** two people fill one file each, then `python -m ml.relabel score`.
* NFR-01 over HTTP: `scripts/search_http_benchmark.py`.

## Still open after Sprint 3

| Item | Owner | How |
|---|---|---|
| NFR-02 accuracy | Goureesh | `ml.tune_long_gate`, `ml.relabel`, retrain with moderator labels (`/moderation/labels`) |
| TMDB key, real sync; SMTP delivery | Ashutosh | `SETUP_KEYS.md` §1, §3 |
| Google OAuth keys; ZAP scan; 10-person usability test | Omkar | `SETUP_KEYS.md` §2, `SECURITY_SCAN.md`, `USABILITY_TEST.md` |
| NFR-09 container memory / TMDB rate in Docker | Ashutosh | `docker stats` during the TMDB sync |
| Push the `gate3-sprint2` tag | team | `git tag gate3-sprint2 3008928 && git push origin gate3-sprint2` |
