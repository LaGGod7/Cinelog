"""NFR-03 load test (LT-01): 100 concurrent users for 10 minutes, p95 <= 300 ms.

1. Start the site with the demo data and with the per-address limits raised, because all 100 simulated users come from
   ONE address (this machine) and the real limits (5 sign-ins/min, 30 requests/s per address) would answer 429:
       python -m scripts.seed_demo
       (Windows)  $env:LOGIN_PER_MINUTE="100000"; $env:API_BURST="100000"; $env:API_RATE="100000"; $env:SERVE_FRONTEND="1"
       uvicorn app.main:create_app --factory --port 8000
2. Run (headless, writes CSV files next to the summary):
       locust -f scripts/locustfile.py --headless -u 100 -r 10 -t 10m --reset-stats --host http://localhost:8000 --csv logs/load_test
   (--reset-stats starts counting once all 100 users are in, so the one-off sign-ups during the ramp-up are not
   mixed into the steady-state numbers; they are still listed in the run output.)
3. Read the "Aggregated" row of logs/load_test_stats.csv: "95%" must be <= 300 (ms) and failures 0.

Each simulated user registers its own account, then waits 1-3 s between actions (a person clicking around), mixing what
people do most: browsing and searching (about 75%), logging / rating / watchlist (about 20%), writing a review and voting
in the open club poll (the rest). Writes go through the same transactions, queue and Spoiler Shield as on the real site.
"""
from __future__ import annotations

import random
import uuid

from locust import HttpUser, between, task

PREFIXES = ["th", "in", "pa", "fi", "ti", "go", "da", "si", "pu", "wh", "the d", "inc"]
WORDS = ["Godfather", "Inception", "Parasite", "Titanic", "dark", "fight", "sense", "knight", "pulp", "club"]
REVIEWS = ["A beautiful film with a patient pace and a score that stays with you for days.",
           "Great performances all round, the lead carries every single scene with ease.",
           "A bit long in the middle, but the photography alone is worth the ticket price.",
           "I loved the production design and the way the story builds slowly to the end."]


class Viewer(HttpUser):
    wait_time = between(1, 3)

    def on_start(self):
        self.client.base_url = self.host.rstrip("/")
        email = f"load{uuid.uuid4().hex[:10]}@cinelog.dev"
        r = self.client.post("/api/auth/register", json={"email": email, "password": "password123", "display_name": "Load user"},
                             name="/api/auth/register")
        self.csrf = {"x-csrf-token": self.client.cookies.get("cl_csrf", "")}
        films = self.client.get("/api/films", params={"limit": 50}, name="/api/films").json()
        self.films = [f["id"] for f in films.get("films", [])] or [1]
        clubs = self.client.get("/api/clubs", name="/api/clubs").json()
        self.club = clubs[0]["id"] if clubs else None
        if self.club:
            self.client.post(f"/api/clubs/{self.club}/join", headers=self.csrf, name="/api/clubs/[id]/join")
        self.reviewed, self.voted = set(), False

    # ---- reading (most traffic)
    @task(6)
    def browse(self):
        self.client.get("/api/films", params={"limit": 24, "sort": random.choice(["popular", "top", "new"])}, name="/api/films")

    @task(6)
    def film_page(self):
        f = random.choice(self.films)
        self.client.get(f"/api/films/{f}", name="/api/films/[id]")
        self.client.get(f"/api/films/{f}/reviews", name="/api/films/[id]/reviews")

    @task(5)
    def autocomplete(self):
        self.client.get("/api/films/autocomplete", params={"q": random.choice(PREFIXES)}, name="/api/films/autocomplete")

    @task(3)
    def search(self):
        self.client.get("/api/films/search", params={"q": random.choice(WORDS)}, name="/api/films/search")

    @task(2)
    def home(self):
        self.client.get("/api/discover/film-of-the-day", name="/api/discover/film-of-the-day")
        self.client.get("/api/critics/picks", name="/api/critics/picks")

    @task(2)
    def me(self):
        self.client.get("/api/me/stats", name="/api/me/stats")
        self.client.get("/api/notifications", name="/api/notifications")
        self.client.get("/api/feed", name="/api/feed")

    @task(2)
    def club_page(self):
        if self.club:
            self.client.get(f"/api/clubs/{self.club}", name="/api/clubs/[id]")
            self.client.get(f"/api/clubs/{self.club}/polls", name="/api/clubs/[id]/polls")

    # ---- writing
    @task(3)
    def log_film(self):
        self.client.post("/api/diary", json={"film_id": random.choice(self.films), "stars": random.choice([3, 3.5, 4, 4.5, 5])},
                         headers=self.csrf, name="/api/diary")

    @task(2)
    def watchlist(self):
        f = random.choice(self.films)
        self.client.put(f"/api/watchlist/{f}", headers=self.csrf, name="/api/watchlist/[id]")

    @task(1)
    def rate_aspects(self):
        self.client.put(f"/api/films/{random.choice(self.films)}/aspects", json={"values": {"story": 4, "acting": 4.5}},
                        headers=self.csrf, name="/api/films/[id]/aspects")

    @task(1)
    def write_review(self):
        left = [f for f in self.films if f not in self.reviewed]
        if left:
            f = random.choice(left)
            self.reviewed.add(f)
            self.client.post(f"/api/films/{f}/reviews", json={"text": random.choice(REVIEWS)}, headers=self.csrf,
                             name="/api/films/[id]/reviews (write)")

    @task(1)
    def vote(self):
        if self.voted or not self.club:
            return
        polls = self.client.get(f"/api/clubs/{self.club}/polls", name="/api/clubs/[id]/polls").json()
        open_polls = [p for p in (polls if isinstance(polls, list) else polls.get("polls", [])) if p.get("state") == "open"]
        if open_polls:
            p = open_polls[0]
            with self.client.post(f"/api/polls/{p['id']}/vote", json={"option_id": random.choice(p["options"])["id"]},
                                  headers=self.csrf, name="/api/polls/[id]/vote", catch_response=True) as r:
                if r.status_code in (200, 409):   # 409 = already voted: the one-vote rule working, not a failure
                    r.success()
            self.voted = True
