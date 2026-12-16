"""Spoiler Shield optimisation (Sprint 3 start): one-pass ML scoring, per-length thresholds, RNN switched off without proven gain."""
import json
import os
import shutil

import numpy as np
import pytest

from app.spoiler.ml import MLBundle
from app.spoiler.retrieval import make_passages
from app.spoiler.rnn import RNNScorer
from app.spoiler.text import split_sentences

MODELS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "models")
PLOT = ("Ellen moves to the lighthouse to look after her father. Over the winter strange lights appear on the rocks. "
        "In the end Ellen learns that her father drowned years ago and she has been talking to his ghost all along.")
REVIEWS = ["Lovely photography and a calm score. The lighthouse scenes are cold and beautiful.",
           "I loved it. Turns out her father drowned years ago and she was talking to a ghost the whole time! Great twist.",
           "Too slow for me. Nice acting though."]


@pytest.fixture(scope="module")
def bundle():
    b = MLBundle.load(MODELS)
    if b is None:
        pytest.skip("no trained model in models/")
    return b


def test_tc_e1_15_one_pass_scoring_gives_exactly_the_same_scores(bundle):
    ctx = bundle.space.film_ctx(make_passages(PLOT), [])
    for text in REVIEWS:
        sents = [text[s:e] for s, e in split_sentences(text)]
        p_old, s_old = bundle.predict_one(text, ctx), bundle.predict_sentences(sents, ctx)
        feats = bundle.space.sentence_features(sents, ctx)
        p_new, s_new = bundle.predict_review(text, sents, feats, ctx.plot is not None)
        assert p_new == pytest.approx(p_old, abs=1e-9)
        assert np.allclose(s_new, s_old, atol=1e-9)


def test_tc_e1_16_thresholds_follow_review_length(tmp_path, bundle):
    d = tmp_path / "m"
    shutil.copytree(MODELS, d)
    t = json.loads((d / "shield_thresholds.json").read_text())
    t["by_length"] = {"edges": [6, 17], "thr_low": [0.30, 0.50, 0.60], "thr_high": [0.45, 0.65, 0.75]}
    (d / "shield_thresholds.json").write_text(json.dumps(t))
    b = MLBundle.load(str(d))
    assert b.thresholds_for(3) == (0.30, 0.45)
    assert b.thresholds_for(10) == (0.50, 0.65)
    assert b.thresholds_for(40) == (0.60, 0.75)
    t.pop("by_length")
    (d / "shield_thresholds.json").write_text(json.dumps(t))
    b2 = MLBundle.load(str(d))
    assert b2.thresholds_for(3) == b2.thresholds_for(40) == (b2.thr_low, b2.thr_high)


def test_tc_e1_17_rnn_is_not_used_when_its_gain_could_be_zero(tmp_path):
    t = {"thr_low": 0.4, "thr_high": 0.6, "fused": {"rnn_weight": 0.2, "thr_low": 0.4, "thr_high": 0.6, "auc_gain_95ci": [-0.005, 0.004]}}
    (tmp_path / "shield_thresholds.json").write_text(json.dumps(t))
    r = RNNScorer({}, {}, {"fusion_weight": 0.5})
    assert r.apply_thresholds(str(tmp_path)) and r.weight == 0.0
    t["fused"]["auc_gain_95ci"] = [0.002, 0.02]
    (tmp_path / "shield_thresholds.json").write_text(json.dumps(t))
    r2 = RNNScorer({}, {}, {"fusion_weight": 0.5})
    assert r2.apply_thresholds(str(tmp_path)) and r2.weight == 0.2
