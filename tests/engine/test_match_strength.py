"""The cut between a Deep search match and an object that merely came closest."""
import numpy as np
import pytest

from surveillance.engine.search import match_strength


@pytest.mark.parametrize("lead,fits", [(0.04, True), (0.02, False)])
def test_a_description_must_lead_the_generic_phrases(lead, fits):
    views = np.array([[1.0, 0.0]], dtype=np.float32)
    query = np.array([0.08 + lead, 0.0], dtype=np.float32)
    generic = np.array([[0.08, 0.0]] * len(match_strength.GENERIC_PHRASES), dtype=np.float32)
    assert match_strength.fits_description(views, query, generic) is fits


def test_a_plain_word_goes_by_the_detector_label():
    assert match_strength.plain_kinds("A Person") == {"person"}
    assert "car" in match_strength.plain_kinds("parked trucks")     # pickups are labelled car
    assert match_strength.plain_kinds("dog") == {"dog", "cat"}
    assert match_strength.plain_kinds("red car") is None
    assert match_strength.plain_kinds("man with a backpack") is None
    assert match_strength.plain_kinds("moving") is None


def test_find_similar_groups():
    assert match_strength.same_group("car", "truck")
    assert not match_strength.same_group("person", "car")
    assert not match_strength.same_group("dog", "person")
