"""Blur / moderator thresholds per review length, picked from data.

One threshold for every length treats a 3-sentence review like a 30-sentence one, but long reviews get far higher model
scores (more words, more chances to touch the plot). This tool uses the signals saved by ml.length_analysis and, on the
VALIDATION films only, searches thresholds for three length groups (1-6, 7-17, 18+ sentences) that catch the most spoiler
reviews while the share of clean reviews wrongly blurred stays at or below --blur-fpr overall. It then reports the result
on the TEST films (never used for choosing) and writes the thresholds into models/shield_thresholds.json ("by_length").

    python -m ml.tune_length --signals logs/length_signals.npz --models models --blur-fpr 0.10 --ask-fpr 0.08
"""
from __future__ import annotations

import argparse
import itertools
import json
import os

import numpy as np

EDGES = (6, 17)              # groups: n <= 6, 7..17, >= 18
BLUR = 0.7


def group(n: np.ndarray) -> np.ndarray:
    return np.where(n <= EDGES[0], 0, np.where(n <= EDGES[1], 1, 2))


def decide(p, hard, g, hi, lo):
    """Same decision the shield makes: blur on model score >= hi or hard evidence; moderators between lo and hi."""
    hi_v, lo_v = np.asarray(hi)[g], np.asarray(lo)[g]
    blur = (p >= hi_v) | (hard >= BLUR)
    ask = ~blur & (p >= lo_v)
    return blur, ask


def report(y, p, hard, g, hi, lo):
    blur, ask = decide(p, hard, g, hi, lo)
    rows = {}
    for name, m in (("all reviews", np.ones_like(y, bool)), ("1-6 sentences", g == 0), ("7-17 sentences", g == 1), ("18+ sentences", g == 2)):
        sp, cl = m & (y == 1), m & (y == 0)
        rows[name] = {"n": int(m.sum()), "spoilers_blurred": float(blur[sp].mean()), "spoilers_to_moderators": float(ask[sp].mean()),
                      "clean_blurred": float(blur[cl].mean()), "clean_to_moderators": float(ask[cl].mean())}
    return rows


def show(title, rows):
    print(title)
    for k, o in rows.items():
        print(f"  {k:16s} n={o['n']:5d}  spoilers: blurred {o['spoilers_blurred']:6.1%}  moderators {o['spoilers_to_moderators']:6.1%}"
              f"   clean: blurred {o['clean_blurred']:6.1%}  moderators {o['clean_to_moderators']:6.1%}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--signals", default="logs/length_signals.npz")
    ap.add_argument("--models", default="models")
    ap.add_argument("--blur-fpr", type=float, default=0.10, help="max share of clean reviews blurred, overall")
    ap.add_argument("--ask-fpr", type=float, default=0.08, help="share of clean reviews sent to moderators, per group")
    ap.add_argument("--write", action="store_true", help="write the thresholds into shield_thresholds.json")
    a = ap.parse_args(argv)
    z = np.load(a.signals)
    R, (lo0, hi0) = z["R"], z["thr"]
    is_test, y, n, p, hard = R[:, 0] == 1, R[:, 1].astype(int), R[:, 2].astype(int), R[:, 3], R[:, 4]
    g = group(n)
    V, T = ~is_test, is_test

    # candidate blur cut-offs per group: quantiles of that group's clean validation scores
    cands = []
    for k in range(3):
        cl = p[V & (g == k) & (y == 0)]
        cands.append(sorted(set(np.quantile(cl, np.linspace(0.70, 0.995, 60)).round(4))))
    best, best_key = None, None
    yv, pv, hv, gv = y[V], p[V], hard[V], g[V]
    for his in itertools.product(*cands):
        blur = (pv >= np.asarray(his)[gv]) | (hv >= BLUR)
        fpr = blur[yv == 0].mean()
        if fpr > a.blur_fpr:
            continue
        key = (blur[yv == 1].mean(), -fpr)
        if best_key is None or key > best_key:
            best, best_key = his, key
    if best is None:
        raise SystemExit("no thresholds meet the blur budget; hard evidence alone exceeds it")
    his = [float(x) for x in best]
    los = []
    for k in range(3):   # moderator cut-off: the score above which a further --ask-fpr of the group's clean reviews would go to moderators
        cl = p[V & (g == k) & (y == 0)]
        los.append(float(min(np.quantile(cl, max(0.0, (cl < his[k]).mean() - a.ask_fpr)), his[k] - 0.02)))

    show(f"BEFORE (one threshold for all lengths: low {lo0:.3f}, high {hi0:.3f}), test films", report(y[T], p[T], hard[T], g[T], [hi0] * 3, [lo0] * 3))
    after = report(y[T], p[T], hard[T], g[T], his, los)
    show("AFTER (per length: high " + ", ".join(f"{h:.3f}" for h in his) + "; low " + ", ".join(f"{x:.3f}" for x in los) + "), test films", after)
    hard_only = {k: float(((hard >= BLUR) & T & (g == i) & (y == 0)).sum() / max(1, (T & (g == i) & (y == 0)).sum())) for i, k in enumerate(("1-6", "7-17", "18+"))}
    print("clean test reviews blurred by hard evidence alone (no model involved):", {k: f"{v:.1%}" for k, v in hard_only.items()})
    if a.write:
        path = os.path.join(a.models, "shield_thresholds.json")
        with open(path, encoding="utf-8") as fh:
            t = json.load(fh)
        t["by_length"] = {"edges": list(EDGES), "thr_high": his, "thr_low": los, "blur_fpr": a.blur_fpr, "ask_fpr": a.ask_fpr,
                          "test": after}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(t, fh, indent=2)
        print("written to", path)
    return his, los, after


if __name__ == "__main__":
    main()
