"""Scan validation + test reviews once with the deployed shield and save per-review signals, so blur thresholds can be
tuned per review length offline (no rescanning).

    python -m ml.length_analysis --reviews ..\\mltraining\\small_sample.json --movies ..\\mltraining\\IMDB_movie_details.json --models models --out logs/length_signals.npz
"""
from __future__ import annotations

import argparse
import time

import numpy as np

from app.spoiler.retrieval import make_passages
from app.spoiler.shield import FilmInfo, SpoilerShield
from app.spoiler.text import split_sentences, strip_tags
from ml.eval_real_reviews import names_from_plot
from ml.train_ml import load, split_by_movie


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--reviews", required=True)
    ap.add_argument("--movies", required=True)
    ap.add_argument("--models", default="models")
    ap.add_argument("--out", default="logs/length_signals.npz")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args(argv)
    reviews, plots = load(a.reviews, a.movies, None, a.seed)
    reviews = reviews.assign(split=split_by_movie(reviews, a.seed, plots.keys()))
    sub = reviews[reviews.split != "train"]
    sh = SpoilerShield(a.models)
    print("layers:", {k: v for k, v in sh.status().items() if k in ("ml", "rnn", "semantic")},
          "rnn weight:", getattr(sh.rnn, "weight", None))
    rows, times = [], []
    for k, (mid, g) in enumerate(sub.groupby("movie_id")):
        plot = plots.get(mid, "")
        info = FilmInfo(k + 1, 1, names_from_plot(plot), make_passages(plot), [])
        for text, y, sp in zip(g.review_text, g.is_spoiler, g.split):
            clean, _ = strip_tags(text)
            n = len(split_sentences(clean))
            if not n:
                continue
            t = time.perf_counter()
            r = sh.scan(text, info)
            times.append((time.perf_counter() - t) * 1000)
            rows.append((1 if sp == "test" else 0, int(y), n, float(r.p_ml or 0.0), float(r.hard),
                         int(any(s.blurred for s in r.segments)), int(r.uncertain), float(r.risk)))
        if k % 50 == 0:
            print(f"  {k} films, {len(rows)} reviews, mean scan {np.mean(times):.1f} ms", flush=True)
    R = np.array(rows)
    np.savez(a.out, R=R, times=np.array(times), thr=np.array([sh.ml.thr_low, sh.ml.thr_high]))
    print(f"saved {len(R)} reviews to {a.out}; scan time mean {np.mean(times):.1f} ms, p95 {np.percentile(times, 95):.1f} ms")


if __name__ == "__main__":
    main()
