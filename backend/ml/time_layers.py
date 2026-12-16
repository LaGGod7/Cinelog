"""S8 hypothesis H5: how much of the spoiler scan time is the semantic plot model (MiniLM)?

    python -m ml.time_layers --models models

Uses the same 200 reviews of 2-12 sentences as PT-02 (scripts/sprint2_benchmarks.py) and times:
  * the full scan as the site runs it
  * the scan with the semantic layer switched off (use_sem=False)
  * the semantic layer's own work alone (encoding the review sentences + the similarity), called directly
Each variant runs 3 times in turn and the median of the 3 runs is reported, so a busy moment does not decide.
"""
from __future__ import annotations

import argparse
import os
import random
import statistics
import time

from app.spoiler.shield import FilmInfo, SpoilerShield
from app.spoiler.text import split_sentences
from app.spoiler.wordlist import terms_from_cast

PLOT = ("Child psychologist Malcolm Crowe tries to help Cole Sear, a frightened boy who tells him that he sees dead "
        "people. Malcolm slowly believes the boy and helps the ghosts finish their unfinished business. In the final "
        "scene Malcolm realises that he was shot by a former patient at the start of the story and has been a ghost "
        "himself all along. His wife never answered him because she could not see him.")
BASE = ["Bruce Willis is calm and the boy is brilliant.", "The score is quiet and the pacing is patient.",
        "In the end Malcolm was a ghost all along.", "I did not expect that twist at all, rewatch it.",
        "Cole tells Malcolm he sees dead people and it is chilling.", "Lovely cinematography and a moving story."]


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="models")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--rounds", type=int, default=3)
    a = ap.parse_args()
    passages = [PLOT[s:e] for s, e in split_sentences(PLOT)]
    sh = SpoilerShield(a.models)
    if not sh.space.fitted:
        sh.fit_space(passages * 5)
    info = FilmInfo(745, 1, terms_from_cast(["Malcolm Crowe", "Cole Sear", "Lynn Sear"]), passages, [])
    rnd = random.Random(7)
    reviews = [" ".join(rnd.choice(BASE) for _ in range(rnd.randint(2, 12))) for _ in range(a.n)]
    split = [[r[s:e] for s, e in split_sentences(r)] for r in reviews]
    sem = sh.sem
    plot_vec = sem.plot_matrix(passages) if sem is not None else None
    sh.scan(reviews[0], info); sh.scan(reviews[0], info, use_sem=False)   # warm-up

    def run(kind):
        out = []
        for r, sents in zip(reviews, split):
            t = time.perf_counter()
            if kind == "full":
                sh.scan(r, info)
            elif kind == "no_sem":
                sh.scan(r, info, use_sem=False)
            else:
                sem.scores(sents, plot_vec)
            out.append((time.perf_counter() - t) * 1000)
        return out

    kinds = ["full", "no_sem"] + (["sem_only"] if sem is not None else [])
    rounds = {k: [] for k in kinds}
    for _ in range(a.rounds):
        for k in kinds:
            rounds[k].append(run(k))
    label = {"full": "full scan (as the site runs it)", "no_sem": "scan without the semantic layer",
             "sem_only": "semantic layer alone (encode + match)"}
    print(f"H5 timing: {a.n} reviews of 2-12 sentences, median of {a.rounds} rounds; layers on the site: "
          f"{ {k: v for k, v in sh.status().items() if k in ('ml', 'rnn', 'semantic')} }, RNN weight {getattr(sh.rnn, 'weight', None)}")
    res = {}
    for k in kinds:
        means = [statistics.mean(r) for r in rounds[k]]
        best = rounds[k][means.index(statistics.median(means))]
        res[k] = statistics.mean(best)
        print(f"  {label[k]:40s} mean {res[k]:6.1f} ms   p50 {pct(best, 50):6.1f} ms   p95 {pct(best, 95):6.1f} ms")
    if "sem_only" in res:
        share = res["sem_only"] / res["full"] * 100
        print(f"  -> the semantic layer is {res['sem_only']:.1f} ms of {res['full']:.1f} ms ({share:.0f}% of a scan); "
              f"switching it off saves {res['full'] - res['no_sem']:.1f} ms")


if __name__ == "__main__":
    main()
