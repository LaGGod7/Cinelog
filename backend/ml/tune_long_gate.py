"""Choose the long-review sentence gate (S8 H3, LONG_REVIEW in app/spoiler/shield.py) from real data.

    python -m ml.tune_long_gate --reviews ..\\mltraining\\small_sample.json --movies ..\\mltraining\\IMDB_movie_details.json --models models
    python -m ml.tune_long_gate ... --write      # also store the chosen value in models/shield_thresholds.json

Scans the long reviews (18+ sentences) of the VALIDATION and TEST films once with the gate off and records, for each
review the model alone would blur, its best single-sentence score. On the validation films it then tries every cut-off and
keeps the one that brings wrongly-blurred long clean reviews down to --target (default 10%) while losing the fewest caught
spoilers; the test films (never used for choosing) report what that costs. With --write the value goes into
shield_thresholds.json as "long_sentence_gate" (the site uses it after a restart / Admin > Reload spoiler model);
--off removes it again. Nothing is written unless the test films also improve.
"""
from __future__ import annotations

import argparse
import json
import os

import numpy as np

from app.spoiler.retrieval import make_passages
from app.spoiler.shield import BLUR, LONG_REVIEW, FilmInfo, SpoilerShield
from app.spoiler.text import split_sentences, strip_tags
from ml.eval_real_reviews import names_from_plot
from ml.train_ml import load, split_by_movie


def collect(sh, reviews, plots, split):
    rows = []
    sub = reviews[reviews.split == split]
    for k, (mid, g) in enumerate(sub.groupby("movie_id")):
        plot = plots.get(mid, "")
        info = FilmInfo(k + 1, 1, names_from_plot(plot), make_passages(plot), [])
        for text, y in zip(g.review_text, g.is_spoiler):
            if len(split_sentences(strip_tags(text)[0])) < LONG_REVIEW:
                continue
            r = sh.scan(text, info)
            blurred = any(s.blurred for s in r.segments)
            model_only = blurred and r.hard < BLUR and r.risk >= BLUR
            rows.append((int(y), int(blurred), int(model_only), r.top_sentence))
        if k % 25 == 0:
            print(f"  {split}: {k} films, {len(rows)} long reviews", flush=True)
    return np.array(rows, dtype=float).reshape(-1, 4)


def rates(R, gate):
    y, blur, mo, top = R.T
    after = blur.copy()
    if gate is not None:
        after[(mo == 1) & (top < gate)] = 0
    return float(after[y == 1].mean()), float(after[y == 0].mean())


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--reviews", required=True)
    ap.add_argument("--movies", required=True)
    ap.add_argument("--models", default="models")
    ap.add_argument("--target", type=float, default=0.10, help="max share of long clean reviews blurred")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--off", action="store_true", help="remove the gate from shield_thresholds.json")
    a = ap.parse_args(argv)
    path = os.path.join(a.models, "shield_thresholds.json")
    t = json.load(open(path, encoding="utf-8"))
    if a.off:
        t.pop("long_sentence_gate", None); json.dump(t, open(path, "w", encoding="utf-8"), indent=1)
        print("long-review gate removed"); return
    reviews, plots = load(a.reviews, a.movies, None, a.seed)
    reviews = reviews.assign(split=split_by_movie(reviews, a.seed, plots.keys()))
    sh = SpoilerShield(a.models)
    sh.long_gate = None                       # measure without the gate
    val, test = collect(sh, reviews, plots, "val"), collect(sh, reviews, plots, "test")
    base_v, base_t = rates(val, None), rates(test, None)
    best = None
    for g in np.unique(np.round(val[:, 3], 3)):
        sp, cl = rates(val, float(g))
        if cl <= a.target and (best is None or sp > best[1]):
            best = (float(g), sp, cl)
    print(f"\nlong reviews ({LONG_REVIEW}+ sentences): validation {len(val)}, test {len(test)}")
    print(f"  gate off   val: spoilers blurred {base_v[0]:.1%}, clean blurred {base_v[1]:.1%} | "
          f"test: spoilers blurred {base_t[0]:.1%}, clean blurred {base_t[1]:.1%}")
    if best is None:
        print(f"  no cut-off reaches {a.target:.0%} on validation; nothing changed"); return
    tt = rates(test, best[0])
    print(f"  gate {best[0]:.3f} val: spoilers blurred {best[1]:.1%}, clean blurred {best[2]:.1%} | "
          f"test: spoilers blurred {tt[0]:.1%}, clean blurred {tt[1]:.1%}  (the rest go to moderators)")
    if a.write:
        if tt[1] < base_t[1]:
            t["long_sentence_gate"] = round(best[0], 4)
            t["long_sentence_gate_test"] = {"clean_blurred": round(tt[1], 4), "spoilers_blurred": round(tt[0], 4),
                                            "before": {"clean_blurred": round(base_t[1], 4), "spoilers_blurred": round(base_t[0], 4)}}
            json.dump(t, open(path, "w", encoding="utf-8"), indent=1)
            print(f"  written to {path}; restart the site or use Admin > Reload spoiler model")
        else:
            print("  test films did not improve: not written")


if __name__ == "__main__":
    main()
