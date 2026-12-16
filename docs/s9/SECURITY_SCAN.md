# NFR-06 security testing (SEC-01)

Two parts. Part 1 was run in the build environment; part 2 (OWASP ZAP) must be run on the team laptop.

## Part 1 - app-specific checks (done)

`python -m scripts.security_checks http://localhost:8000` against the running site with the demo data
(start it with `API_BURST=100000 API_RATE=100000`; the sign-in limit stays at its real value, 5 per minute).
Result in `backend/logs/security_checks.txt`: **15 of 15 checks pass**. They cover headers, cookie flags, all
124 route/method pairs for a visitor who is not signed in, a viewer on every admin / moderation route, CSRF, SQL and
script injection, forged and tampered tokens, the sign-in rate limit, CORS and odd path values.

The first run found one real defect: an id too large for 64 bits (`/films/99999999999999999999`) crashed the
request with HTTP 500. Fixed in `app/main.py` (now 400 "a number in the request is out of range", on SQLite and
PostgreSQL) with test TC-E4-10.

HTTPS was checked with uvicorn's own TLS and `COOKIE_SECURE=true FORCE_HTTPS=true`
(`backend/logs/https_check.txt`): TLS 1.3, `Strict-Transport-Security` header, both cookies `Secure`.
On the laptop: `start_https.bat` (makes a self-signed certificate once). For a server:
`docker compose -f docker-compose.yml -f docker-compose.https.yml up --build` (Caddy, Let's Encrypt).

## Part 2 - OWASP ZAP baseline scan (to do on the laptop)

ZAP was not run in the build environment. On the laptop, with Docker Desktop running and the site on port 8000:

```powershell
cd <repo>
mkdir zap -Force
docker run --rm -v ${PWD}/zap:/zap/wrk -t ghcr.io/zaproxy/zaproxy:stable zap-baseline.py `
  -t http://host.docker.internal:8000 -r zap_baseline.html -J zap_baseline.json -I
```

Then the API, using the app's own OpenAPI description:

```powershell
docker run --rm -v ${PWD}/zap:/zap/wrk -t ghcr.io/zaproxy/zaproxy:stable zap-api-scan.py `
  -t http://host.docker.internal:8000/api/openapi.json -f openapi -r zap_api.html -I
```

Without Docker: install ZAP from zaproxy.org, then *Automated Scan* > URL `http://localhost:8000` > Attack, and
*Report > Generate Report*.

**What to record (S7 test register, SEC-01):** number of High / Medium / Low alerts. Target: 0 High, 0 Medium.
Expected Low / Informational alerts and why they are acceptable:

| Likely ZAP alert | Why |
|---|---|
| CSP: `style-src 'unsafe-inline'` | React inline style attributes; no inline scripts are allowed (`script-src` falls back to `'self'`) |
| Server header `uvicorn` | informational; hide with `--no-server-header` on uvicorn if wanted |
| Cookie without Secure flag | only over plain HTTP on localhost; `COOKIE_SECURE=true` under HTTPS (checked above) |
| Strict-Transport-Security missing | same: sent only when `COOKIE_SECURE=true` |

Put the two HTML reports in `docs/s9/evidence/` and the counts in the traceability matrix (NFR06 row).
