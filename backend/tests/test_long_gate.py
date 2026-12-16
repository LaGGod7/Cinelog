"""E1: the long-review sentence gate (S8 H3). Off unless shield_thresholds.json has long_sentence_gate."""
import json
import os
import shutil

import pytest

from app.spoiler.shield import LONG_REVIEW, FilmInfo, SpoilerShield
from app.spoiler.wordlist import terms_from_cast

MODELS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "models")
PLOT = ("Mara Quill steals a famous diamond from the palace vault. Her brother Tobin Quill betrays her to the king. "
        "In the final scene Mara dies in the burning tower while Tobin escapes with the diamond.")


@pytest.fixture(scope="module")
def shields(tmp_path_factory):
    if not os.path.isfile(os.path.join(MODELS, "spoiler_ml.joblib")):
        pytest.skip("trained model not present")
    d = tmp_path_factory.mktemp("models")
    for f in os.listdir(MODELS):
        src = os.path.join(MODELS, f)
        (shutil.copytree if os.path.isdir(src) else shutil.copy)(src, os.path.join(d, f))
    off = SpoilerShield(str(d))
    t = json.load(open(d / "shield_thresholds.json"))
    t["long_sentence_gate"] = 0.99   # so strict that no sentence passes: every model-only blur of a long review is gated
    json.dump(t, open(d / "shield_thresholds.json", "w"))
    on = SpoilerShield(str(d))
    return off, on


def test_tc_e1_18_gate_is_off_without_a_stored_value():
    t = json.load(open(os.path.join(MODELS, "shield_thresholds.json")))
    assert "long_sentence_gate" not in t


def test_tc_e1_19_gate_moves_model_only_long_blurs_to_moderators(shields):
    off, on = shields
    info = FilmInfo(1, 1, terms_from_cast(["Mara Quill", "Tobin Quill"]), PLOT.split(". "), [])
    filler = "The photography is lovely and the music is great, and I enjoyed every minute of the long running time."
    text = " ".join([filler] * (LONG_REVIEW - 1) + ["The last twenty minutes turn the whole story upside down and the ending "
                                                     "left me shocked, I never saw the betrayal coming from where it did."])
    a, b = off.scan(text, info), on.scan(text, info)
    if not any(s.blurred for s in a.segments) or a.hard >= 0.7:
        pytest.skip("this review is not a model-only blur with the current model")
    assert not any(s.blurred for s in b.segments) and b.uncertain       # gated: moderator queue, nothing hidden


def test_tc_e1_20_gate_never_touches_hard_evidence(shields):
    _, on = shields
    info = FilmInfo(1, 1, [], PLOT.split(". "), [])
    filler = "The photography is lovely and the music is great, and I enjoyed every minute of the long running time."
    text = " ".join([filler] * LONG_REVIEW + ["||Mara dies in the burning tower.||"])
    r = on.scan(text, info)
    assert any(s.blurred for s in r.segments)                          # a writer tag still blurs
