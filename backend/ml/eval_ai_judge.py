"""Measure the AI second opinion BEFORE switching it on.

Runs the configured AI (same .env settings as the site: AI_REVIEW_PROVIDER, AI_REVIEW_API_KEY, AI_REVIEW_MODEL, ...)
on the hand-written stress sets and prints, per set, how many disguised spoilers it calls spoilers and how many
clean-but-spoiler-looking reviews it wrongly calls spoilers, at the confidence cut-off the site would use.
It also shows what the site would actually gain: spoilers the shield alone did NOT blur that the AI would.

    set AI_REVIEW_ENABLED=1 & set AI_REVIEW_API_KEY=... & python -m ml.eval_ai_judge --gold ml\\gold_adversarial_b.json

Free tiers are rate-limited, so it waits between calls (--per-minute) and can stop early (--limit).
"""
from __future__ import annotations

import argparse
import json
import time

from app.clients.ai_judge import AIJudge, AIJudgeError
from app.config import Settings
from app.spoiler.retrieval import make_passages
from app.spoiler.shield import FilmInfo, SpoilerShield
from app.spoiler.text import split_sentences
from app.spoiler.wordlist import terms_from_actors, terms_from_cast


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", default="ml/gold_adversarial.json")
    ap.add_argument("--models", default="models")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--per-minute", type=float, default=0, help="override AI_REVIEW_PER_MINUTE for this run")
    a = ap.parse_args(argv)
    s = Settings()
    s.ai_review_enabled = True
    judge = AIJudge.from_settings(s)
    if judge is None:
        raise SystemExit("set AI_REVIEW_API_KEY (and AI_REVIEW_PROVIDER / AI_REVIEW_MODEL) first")
    pace = 60.0 / (a.per_minute or judge.per_minute)
    from scripts.seed_demo import FILMS
    films = {t: (rd[:4] if rd else None, cast, plot) for (_id, t, rd, _g, cast, plot) in FILMS}
    infos = {t: FilmInfo(k, 1, terms_from_cast([c for _a, c in cast]) + terms_from_actors([x for x, _c in cast]),
                         make_passages(plot), []) for k, (t, (_y, cast, plot)) in enumerate(films.items(), 1)}
    sh = SpoilerShield(a.models)
    gold = json.load(open(a.gold, encoding="utf-8"))["reviews"]
    if a.limit:
        gold = gold[: a.limit]
    rows = []
    for k, g in enumerate(gold, 1):
        text = g["text"]
        sents = [text[x:y] for x, y in split_sentences(text)]
        shield_blur = any(seg.blurred for seg in sh.scan(text, infos[g["film"]]).segments)
        try:
            v = judge.judge(g["film"], int(films[g["film"]][0]) if films[g["film"]][0] else None, sents)
            ai = v.spoiler and v.confidence >= judge.min_confidence
            rows.append((g["kind"], shield_blur, ai, v.seconds))
            print(f"  {k:3d}/{len(gold)} {g['kind']:9s} shield={'blur' if shield_blur else '-':4s} ai={'SPOILER' if ai else '-':7s} "
                  f"conf={v.confidence:.2f} {v.seconds:.1f}s  {v.reason[:60]}", flush=True)
        except AIJudgeError as exc:
            print(f"  {k:3d}/{len(gold)} error: {exc}", flush=True)
        time.sleep(pace)
    dis = [r for r in rows if r[0] == "disguised"]
    cln = [r for r in rows if r[0] != "disguised"]
    out = {"answered": len(rows), "errors": len(gold) - len(rows),
           "disguised_ai_spoiler": sum(r[2] for r in dis), "disguised": len(dis),
           "disguised_missed_by_shield_caught_by_ai": sum((not r[1]) and r[2] for r in dis),
           "clean_ai_spoiler": sum(r[2] for r in cln), "clean": len(cln),
           "mean_seconds": round(sum(r[3] for r in rows) / max(1, len(rows)), 2)}
    print("\n" + json.dumps(out, indent=2))
    print("Note: on the site the AI only sees reviews the shield is unsure about, and a moderator still confirms.")
    return out


if __name__ == "__main__":
    main()
