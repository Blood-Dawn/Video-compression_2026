"""
Which Deep search results are too weak to show by default.

The model always has a closest object, even when nothing in the footage fits.
Its raw similarity is not comparable between objects (some pictures score high
against any phrase), so a description has to fit an object clearly better than
a few phrases that describe nothing in particular.
"""
from __future__ import annotations

import re

import numpy as np

GENERIC_PHRASES = ("something", "an object", "a person", "a vehicle", "a blurry picture",
                   "the ground", "a wall")
# On 22 scanned clips, hand checked, this kept 95% of the right results and
# left 14 of 25 searches for absent things with nothing shown.
MIN_LEAD = 0.03

# "person" or "a parked car" name a kind of thing and nothing about it. They
# barely beat the generic phrases, so the detector's label decides instead.
# The wider groups cover its known mix-ups, such as a pickup labelled "car".
_CARS = ("car", "truck", "bus")
_TWO_WHEELS = ("bicycle", "motorcycle")
_KIND_WORDS = {
    **dict.fromkeys("person people man men woman women someone".split(), ("person",)),
    **dict.fromkeys("vehicle vehicles".split(), (*_CARS, "motorcycle")),
    **dict.fromkeys("car cars".split(), _CARS),
    **dict.fromkeys("truck trucks".split(), ("truck", "car")),
    **dict.fromkeys("bus buses".split(), ("bus", "truck")),
    **dict.fromkeys("motorcycle motorcycles bike bikes bicycle bicycles".split(), _TWO_WHEELS),
    **dict.fromkeys("animal animals dog dogs cat cats".split(), ("dog", "cat")),
}
_FILLER_WORDS = frozenset("a an the any some parked stationary stopped moving driving walking running".split())
_PEOPLE_AND_PETS = {"person": "person", "dog": "animal", "cat": "animal"}


def plain_kinds(text: str) -> set[str] | None:
    """The detector labels a description asks for when it only names a kind of
    thing, or None when it says anything more about it."""
    words = [w for w in re.findall(r"\w+", text.lower()) if w not in _FILLER_WORDS]
    if not words or any(word not in _KIND_WORDS for word in words):
        return None
    return {name for word in words for name in _KIND_WORDS[word]}


def leads(to_query: np.ndarray, to_generic: np.ndarray) -> np.ndarray:
    """Which objects fit a description. ``to_query`` is (..., pictures) similarity
    to it, ``to_generic`` (..., pictures, GENERIC_PHRASES) to each generic phrase."""
    return to_query.max(axis=-1) - to_generic.max(axis=-2).mean(axis=-1) >= MIN_LEAD


def fits_description(views: np.ndarray, query: np.ndarray, generic: np.ndarray) -> bool:
    """``views`` are one object's pictures, ``generic`` one vector per GENERIC_PHRASES."""
    return bool(leads(views @ query, views @ generic.T))


def same_group(name: str, other: str) -> bool:
    """For "find similar": a person is never a weak copy of a truck, or a dog of either.

    Picture-to-picture similarity overlaps too much between unrelated objects
    for a number to work, so only the group is checked.
    """
    return _PEOPLE_AND_PETS.get(name, "wheels") == _PEOPLE_AND_PETS.get(other, "wheels")
