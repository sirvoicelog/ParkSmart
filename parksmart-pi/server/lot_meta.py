"""lot_meta.py: what kind of car park a lot is, and how many levels it has.

The City CSV has no lot type, so this is a rule of thumb until real data is filled in:
lots with GARAGE_MIN_SPACES or more are treated as multi-level underground garages,
everything else as a single-level surface lot. Put known facts in OVERRIDES; those
are reported with "estimated": False.
"""
from __future__ import annotations

import math
from typing import Literal, TypedDict

GARAGE_MIN_SPACES = 300
SPACES_PER_LEVEL = 160
MAX_LEVELS = 6


class LotMeta(TypedDict):
    kind: Literal["surface", "underground"]
    levels: int
    estimated: bool


# park_num -> known facts, e.g. {1: {"kind": "underground", "levels": 4}}
OVERRIDES: dict[int, dict] = {}


def lot_meta(park_num: int, capacity: int | None) -> LotMeta:
    known = OVERRIDES.get(park_num)
    if known:
        return {"kind": known["kind"], "levels": int(known.get("levels", 1)), "estimated": False}
    if capacity and capacity >= GARAGE_MIN_SPACES:
        levels = min(max(math.ceil(capacity / SPACES_PER_LEVEL), 2), MAX_LEVELS)
        return {"kind": "underground", "levels": levels, "estimated": True}
    return {"kind": "surface", "levels": 1, "estimated": True}
