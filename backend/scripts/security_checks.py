"""NFR-06 security checks against a RUNNING site (SEC-01, part 1). Complements the OWASP ZAP scan (part 2, see
docs/s9/SECURITY_SCAN.md); this script checks the things ZAP cannot know about this app: roles, CSRF, rate limits.

    python -m scripts.security_checks http://localhost:8000

Needs the demo data (python -m scripts.seed_demo), the default sign-in limit (LOGIN_PER_MINUTE unset = 5) and
API_BURST=100000 API_RATE=100000: the route sweeps send 300+ requests in a few seconds and the normal API limit
(120 burst, 30/s per address, tested in pytest) would rightly answer 429 part-way through.
Every check prints PASS/FAIL; the exit code is the number of failures.

  1. security headers on the website and the API
  2. session cookie is HttpOnly + SameSite; the CSRF cookie is readable by the page (double-submit)
  3. every API route, called by a visitor who is not signed in, is refused or read-only public (never 2xx on a write,
     never 500)
  4. a plain viewer gets 403 on every admin and moderation route
  5. a write without the CSRF header is refused
  6. SQL-injection and script payloads in search, autocomplete and a review never cause a 500 and come back as JSON
  7. a forged / tampered session token is refused
  8. the 6th wrong password within a minute gets 429
  9. a request from another web origin gets no CORS permission
 10. odd path values (huge, negative, text) never cause a 500
"""
from __future__ import annotations

import base64
import json
import re
import sys
import uuid

import httpx

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"
API = BASE + "/api"
results = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if detail and not ok else ""))


def login(email: str, password: str = "cinelog123"):
    """Signs in once (the sign-in limit is 5 per minute, so the script signs in as few times as it can)."""
    import time
    c = httpx.Client(base_url=API, timeout=15)
    for _ in range(3):
        r = c.post("/auth/login", json={"email": email, "password": password})
        if r.status_code != 429:
            break
        print("(sign-in limit reached by an earlier run; waiting 60 s)")
        time.sleep(61)
    r.raise_for_status()
    c.headers["x-csrf-token"] = c.cookies.get("cl_csrf", "")
    return c, r


def fill(path: str, value: str = "1") -> str:
    return re.sub(r"\{[^}]+\}", value, path)


PUBLIC_READS = re.compile(r"^/(genres|films|films/autocomplete|films/search|films/\{film_id\}|films/\{film_id\}/reviews|"
                          r"users/\{uid\}|users/\{uid\}/badges|lists|lists/\{list_id\}|clubs|clubs/\{club_id\}|"
                          r"clubs/\{club_id\}/threads|threads/\{thread_id\}|clubs/\{club_id\}/watchalongs|"
                          r"clubs/\{club_id\}/polls|polls/\{poll_id\}|reviews/\{review_id\}|"
                          r"reviews/\{review_id\}/segments/\{idx\}|leaderboard/streaks|critics/picks|"
                          r"discover/film-of-the-day|films/\{film_id\}/friends|clubs/\{club_id\}/calendar|"
                          r"clubs/\{club_id\}/calendar.ics|auth/google/login|auth/google/callback|health)$")
OPEN_WRITES = {"/auth/register", "/auth/login", "/auth/logout", "/auth/forgot", "/auth/reset"}


def main() -> int:
    anon = httpx.Client(base_url=API, timeout=15)
    spec = anon.get("/openapi.json").json()["paths"]

    # 1. headers
    for url in (BASE + "/", API + "/health"):
        h = httpx.get(url, timeout=15).headers
        need = {"x-content-type-options": "nosniff", "x-frame-options": "DENY", "referrer-policy": "same-origin"}
        miss = [k for k, v in need.items() if h.get(k) != v] + ([] if "default-src 'self'" in h.get("content-security-policy", "")
                                                               else ["content-security-policy"])
        check(f"security headers on {url}", not miss, f"missing/wrong: {miss}")

    # 2. cookies
    viewer, r = login("viewer@cinelog.dev")
    sc = [v for k, v in r.headers.multi_items() if k == "set-cookie"]
    sess = next((c for c in sc if c.startswith("cl_session=")), "")
    csrf = next((c for c in sc if c.startswith("cl_csrf=")), "")
    check("session cookie is HttpOnly and SameSite", "httponly" in sess.lower() and "samesite" in sess.lower(), sess[:120])
    check("CSRF cookie is readable by the page (not HttpOnly)", bool(csrf) and "httponly" not in csrf.lower(), csrf[:120])

    # 3. anonymous sweep
    bad = []
    for path, ops in spec.items():
        for method in ops:
            m = method.upper()
            if path in OPEN_WRITES or (m == "GET" and PUBLIC_READS.match(path)):
                continue
            resp = anon.request(m, fill(path), json={} if m in ("POST", "PUT", "PATCH") else None)
            if resp.status_code not in (401, 403, 404, 405, 400, 422):
                bad.append(f"{m} {path} -> {resp.status_code}")
    check(f"{sum(len(o) for o in spec.values())} route/method pairs: a visitor who is not signed in is refused", not bad,
          "; ".join(bad[:8]))

    # 4. viewer on admin / moderation routes
    bad = []
    for path, ops in spec.items():
        if not (path.startswith("/admin") or path.startswith("/moderation") or path.startswith("/critics/applications")):
            continue
        for method in ops:
            m = method.upper()
            resp = viewer.request(m, fill(path), json={"role": "admin", "action": "grant", "reason": "x" * 10, "days": 3,
                                                      "segments": [0], "note": "x"} if m != "GET" else None)
            if resp.status_code != 403:
                bad.append(f"{m} {path} -> {resp.status_code}")
    check("a viewer gets 403 on every admin / moderation / critic-review route", not bad, "; ".join(bad[:8]))

    # 5. CSRF
    no_csrf = httpx.Client(base_url=API, timeout=15, cookies=viewer.cookies)
    r = no_csrf.put("/watchlist/1")
    check("a signed-in write without the CSRF header is refused (403)", r.status_code == 403, f"got {r.status_code}")
    r = no_csrf.put("/watchlist/1", headers={"x-csrf-token": "wrong"})
    check("a signed-in write with a wrong CSRF token is refused (403)", r.status_code == 403, f"got {r.status_code}")

    # 6. injection payloads
    payloads = ["' OR 1=1 --", "\"; DROP TABLE users; --", "<script>alert(1)</script>", "%00", "../../etc/passwd",
                "1 UNION SELECT password_hash FROM users", "' || (SELECT sqlite_version()) || '", "‮​" * 20]
    bad = []
    for p in payloads:
        for url, params in (("/films/search", {"q": p}), ("/films/autocomplete", {"q": p}), ("/films", {"q": p, "genre": p})):
            resp = anon.get(url, params=params)
            if resp.status_code >= 500 or "json" not in resp.headers.get("content-type", ""):
                bad.append(f"{url} {p!r} -> {resp.status_code}")
            if "password_hash" in resp.text or "$2b$" in resp.text:
                bad.append(f"{url} leaked a password hash")
    check("SQL-injection / script payloads in search never cause a 500 or leak data", not bad, "; ".join(bad[:6]))
    writer = httpx.Client(base_url=API, timeout=15)
    em = f"sec{uuid.uuid4().hex[:8]}@cinelog.dev"
    writer.post("/auth/register", json={"email": em, "password": "password123", "display_name": "<img src=x onerror=alert(1)>"})
    writer.headers["x-csrf-token"] = writer.cookies.get("cl_csrf", "")
    r = writer.post("/films/3/reviews", json={"text": "<script>alert('x')</script> a perfectly ordinary review text"})
    stored = writer.get(f"/reviews/{r.json().get('id', 0)}") if r.status_code == 202 else r
    check("a review with a <script> tag is stored as text and served as JSON, never as HTML",
          r.status_code == 202 and "application/json" in stored.headers.get("content-type", ""), f"{r.status_code}")

    # 7. forged tokens
    forged = httpx.Client(base_url=API, timeout=15)
    head = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps({"sub": "1", "roles": ["admin"]}).encode()).rstrip(b"=").decode()
    forged.cookies.set("cl_session", f"{head}.{body}.")
    r1 = forged.get("/admin/users")
    tampered = httpx.Client(base_url=API, timeout=15)
    tok = viewer.cookies.get("cl_session", "")
    tampered.cookies.set("cl_session", tok[:-4] + ("AAAA" if not tok.endswith("AAAA") else "BBBB"))
    r2 = tampered.get("/auth/me")
    check("an unsigned 'alg: none' admin token is refused", r1.status_code == 401, f"got {r1.status_code}")
    check("a tampered session token is refused", r2.status_code == 401, f"got {r2.status_code}")

    # 8. rate limit on wrong passwords
    codes = [httpx.post(API + "/auth/login", json={"email": "admin@cinelog.dev", "password": f"wrong{i}"}, timeout=15).status_code
             for i in range(7)]
    first = codes.index(429) if 429 in codes else None   # this script already used 2 of the 5 sign-ins
    check("wrong passwords: refused with 401, then 429 once 5 sign-ins in a minute are used up",
          first is not None and set(codes[:first]) <= {401} and set(codes[first:]) == {429}, f"codes {codes}")

    # 9. CORS
    r = httpx.get(API + "/health", headers={"Origin": "https://evil.example"}, timeout=15)
    check("another web origin gets no CORS permission", "access-control-allow-origin" not in r.headers,
          r.headers.get("access-control-allow-origin", ""))

    # 10. odd path values
    bad = []
    for v in ("0", "-1", "99999999999999999999", "abc", "1.5", "%27"):
        for path in ("/films/{id}", "/users/{id}", "/clubs/{id}", "/polls/{id}", "/reviews/{id}", "/lists/{id}"):
            resp = viewer.get(path.replace("{id}", v))
            if resp.status_code >= 500:
                bad.append(f"{path.replace('{id}', v)} -> {resp.status_code}")
    check("odd path values (0, -1, huge, text) never cause a 500", not bad, "; ".join(bad[:6]))

    fails = sum(1 for _, ok in results if not ok)
    print(f"\n{len(results) - fails} of {len(results)} checks passed")
    return fails


if __name__ == "__main__":
    sys.exit(main())
