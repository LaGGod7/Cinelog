"""AI second opinion job (Engine E3, BATCH priority). Does nothing unless app.state.ai_judge is set (AI_REVIEW_ENABLED=1).

Runs only for reviews the shield published as uncertain (already waiting for a moderator). The API call happens outside
any database transaction; the result is written back with a compare-and-swap on the review's segments, so if a moderator
(or an edit) changed the review in the meantime, the AI answer is simply dropped.
"""
from __future__ import annotations

import json
import logging
import math

from ..models import Film, Review
from .reviews import segments_of

log = logging.getLogger("cinelog.ai_review")
TAG = "AI second opinion"


def needs_ai(app, review_id: int) -> bool:
    if getattr(app.state, "ai_judge", None) is None:
        return False
    with app.state.db.session(readonly=True) as s:
        r = s.get(Review, review_id)
        return bool(r is not None and r.state == "published" and r.uncertain)


def ai_second_opinion(app, review_id: int) -> str:
    """Returns what happened (for logs/tests): skipped / blurred / noted."""
    judge = getattr(app.state, "ai_judge", None)
    if judge is None:
        return "skipped: off"
    with app.state.db.session(readonly=True) as s:
        r = s.get(Review, review_id)
        if r is None or r.state != "published" or not r.uncertain:
            return "skipped: no longer waiting for a moderator"
        segs = segments_of(r)
        if not segs or any(TAG in x for g in segs for x in g.get("reasons", [])):
            return "skipped: nothing to check or already checked"
        snapshot = r.segments_json
        film = s.get(Film, r.film_id)
        title, year = (film.title, film.year) if film else ("unknown film", None)
        sentences = [g["text"] for g in segs]

    verdict = judge.judge(title, year, sentences)   # may raise -> the worker pool retries with back-off

    with app.state.db.session() as s:
        r = s.get(Review, review_id)
        if r is None or r.state != "published" or not r.uncertain or r.segments_json != snapshot:
            return "skipped: changed while the AI was answering"
        segs = segments_of(r)
        note = (f"{TAG} ({verdict.model}): {'spoiler' if verdict.spoiler else 'no spoiler'}, "
                f"confidence {verdict.confidence:.2f}" + (f" - {verdict.reason}" if verdict.reason else ""))
        if verdict.spoiler and verdict.confidence >= judge.min_confidence:
            cap = max(1, math.ceil(0.3 * len(segs)))
            chosen = [i for i in verdict.sentences if i < len(segs)] or [max(range(len(segs)), key=lambda i: segs[i]["risk"])]
            chosen = sorted(chosen, key=lambda i: -segs[i]["risk"])[:cap]
            for i in chosen:
                segs[i]["blurred"] = True
                segs[i]["reasons"].append(note)
            r.warn = False
            outcome = "blurred"
            with judge._lock:
                judge.stats["applied"] += 1
        else:
            top = max(range(len(segs)), key=lambda i: segs[i]["risk"])
            segs[top]["reasons"].append(note)
            outcome = "noted"
        r.segments_json = json.dumps(segs)
        # r.uncertain stays True on purpose: a moderator still confirms or undoes what the AI suggested
    log.info("AI second opinion for review %s: %s", review_id, outcome)
    return outcome
