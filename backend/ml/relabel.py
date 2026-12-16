"""S8 follow-up for E1: are the gold sentence labels right? Two people re-label 50 reviews; agreement is measured.

    python -m ml.relabel make  --out ..\\docs\\s9\\relabel          # writes relabel_A.csv and relabel_B.csv (same 50 reviews)
    (two team members each fill in ONE file on their own, without talking about it)
    python -m ml.relabel score --dir ..\\docs\\s9\\relabel         # agreement between A, B and the draft labels

The gold set (ml/gold_sentences.json, 268 IMDb reviews) has DRAFT labels written from each film's plot synopsis. Each CSV
row is one sentence of one review; write in the `label` column:  1 = gives away the plot,  0 = does not,  ? = unsure.
Read the film's plot first (the `plot_url` column opens its IMDb page). The 50 reviews are a fixed random sample
(seed 7): 40 the dataset flags as spoilers, 10 it does not.

`score` prints Cohen's kappa between A and B (how much they agree beyond chance; 0.6+ is good, 0.8+ very good), the
agreement of each with the draft labels, and how many of the dataset-flagged reviews really contain a spoiler sentence
according to both people. That last number answers S8 H4: how much of the 'missed spoilers' gap is label noise.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random

from app.spoiler.text import split_sentences

GOLD = os.path.join(os.path.dirname(__file__), "gold_sentences.json")


def sample(seed: int = 7):
    revs = [r for r in json.load(open(GOLD, encoding="utf-8"))["reviews"] if r.get("labelled")]
    rnd = random.Random(seed)
    sp = [r for r in revs if r["dataset_spoiler_flag"] == 1]
    cl = [r for r in revs if r["dataset_spoiler_flag"] == 0]
    pick = rnd.sample(sp, min(40, len(sp))) + rnd.sample(cl, min(10, len(cl)))
    rnd.shuffle(pick)
    return pick


def draft(r, sent):
    if sent in r.get("spoiler_sentences", []):
        return "1"
    if sent in r.get("unsure_sentences", []):
        return "?"
    return "0"


def make(out: str) -> None:
    os.makedirs(out, exist_ok=True)
    rows = []
    for k, r in enumerate(sample(), start=1):
        for i, (s, e) in enumerate(split_sentences(r["text"]), start=1):
            rows.append({"review": k, "sentence": i, "movie_id": r["movie_id"],
                         "plot_url": f"https://www.imdb.com/title/{r['movie_id']}/plotsummary/", "text": r["text"][s:e], "label": ""})
    for who in ("A", "B"):
        with open(os.path.join(out, f"relabel_{who}.csv"), "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader(); w.writerows(rows)
    print(f"wrote {len(rows)} sentences of 50 reviews to {out}/relabel_A.csv and relabel_B.csv")


def kappa(a, b):
    labels = sorted(set(a) | set(b))
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    pe = sum((a.count(l) / n) * (b.count(l) / n) for l in labels)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def score(d: str) -> None:
    def read(who):
        with open(os.path.join(d, f"relabel_{who}.csv"), encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))
    A, B = read("A"), read("B")
    revs = {k + 1: r for k, r in enumerate(sample())}
    keep = [(a, b) for a, b in zip(A, B) if a["label"].strip() in ("0", "1") and b["label"].strip() in ("0", "1")]
    if not keep:
        print("no sentence has a 0/1 label in both files yet"); return
    la, lb = [a["label"].strip() for a, _ in keep], [b["label"].strip() for _, b in keep]
    dr = [draft(revs[int(a["review"])], a["text"]) for a, _ in keep]
    both = [(x, y, z) for x, y, z in zip(la, lb, dr) if z in ("0", "1")]
    print(f"sentences labelled 0/1 by both: {len(keep)} of {len(A)}")
    print(f"Cohen's kappa A vs B: {kappa(la, lb):.2f}   (raw agreement {sum(x == y for x, y in zip(la, lb)) / len(la):.0%})")
    if both:
        print(f"kappa A vs draft: {kappa([x for x, _, _ in both], [z for _, _, z in both]):.2f}   "
              f"B vs draft: {kappa([y for _, y, _ in both], [z for _, _, z in both]):.2f}")
    flagged = {k for k, r in revs.items() if r["dataset_spoiler_flag"] == 1}
    real = {int(a["review"]) for a, b in keep if a["label"].strip() == "1" and b["label"].strip() == "1"}
    print(f"dataset-flagged reviews with a spoiler sentence by BOTH people: {len(real & flagged)} of {len(flagged)} "
          f"({len(real & flagged) / max(1, len(flagged)):.0%}); the rest are label noise in the IMDb flag (S8 H4)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["make", "score"])
    ap.add_argument("--out", default="../docs/s9/relabel")
    ap.add_argument("--dir", default="../docs/s9/relabel")
    a = ap.parse_args()
    make(a.out) if a.cmd == "make" else score(a.dir)
